import http.client
import os
import threading

import pytest

from lang_analyser.media_server import create_server, parse_range, resolve_path

# ---------- parse_range ----------

@pytest.mark.parametrize("header, expected", [
    (None, None),
    ("", None),
    ("items=0-10", None),
    ("bytes=abc-def", None),
    ("bytes=0-99", (0, 99)),
    ("bytes=10-", (10, 999)),
    ("bytes=900-5000", (900, 999)),      # конец обрезается по размеру файла
    ("bytes=-100", (900, 999)),          # суффиксный диапазон: последние 100 байт
    ("bytes=-5000", (0, 999)),
    ("bytes=0-0", (0, 0)),
    ("bytes=1000-", "unsatisfiable"),    # начало за концом файла
    ("bytes=50-10", "unsatisfiable"),
    ("bytes=0-9, 20-29", (0, 9)),        # из нескольких диапазонов берём первый
])
def test_parse_range(header, expected):
    assert parse_range(header, 1000) == expected


# ---------- resolve_path ----------

def test_resolve_path_inside_dir(tmp_path):
    assert resolve_path(str(tmp_path), "/movie.mp4") == os.path.realpath(tmp_path / "movie.mp4")


def test_resolve_path_strips_query_and_decodes(tmp_path):
    expected = os.path.realpath(tmp_path / "my movie.mp4")
    assert resolve_path(str(tmp_path), "/my%20movie.mp4?t=5") == expected


@pytest.mark.parametrize("path", ["/../secret.txt", "/..%2Fsecret.txt", "/sub/../../secret.txt"])
def test_resolve_path_blocks_traversal(tmp_path, path):
    assert resolve_path(str(tmp_path / "videos"), path) is None


# ---------- живой сервер на случайном порту ----------

VIDEO_BYTES = bytes(range(256)) * 40  # 10240 байт


@pytest.fixture
def server(tmp_path):
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    (video_dir / "movie.mp4").write_bytes(VIDEO_BYTES)
    (tmp_path / "secret.txt").write_text("top secret")

    httpd = create_server(str(video_dir), host="127.0.0.1", port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def request(port, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp, body


def test_full_file(server):
    resp, body = request(server, "/movie.mp4")
    assert resp.status == 200
    assert body == VIDEO_BYTES
    assert resp.getheader("Content-Length") == str(len(VIDEO_BYTES))
    assert resp.getheader("Accept-Ranges") == "bytes"
    assert resp.getheader("Content-Type") == "video/mp4"


def test_partial_range(server):
    resp, body = request(server, "/movie.mp4", {"Range": "bytes=100-199"})
    assert resp.status == 206
    assert body == VIDEO_BYTES[100:200]
    assert resp.getheader("Content-Range") == f"bytes 100-199/{len(VIDEO_BYTES)}"
    assert resp.getheader("Content-Length") == "100"


def test_open_ended_range(server):
    resp, body = request(server, "/movie.mp4", {"Range": "bytes=10000-"})
    assert resp.status == 206
    assert body == VIDEO_BYTES[10000:]


def test_range_beyond_end_is_416(server):
    resp, body = request(server, "/movie.mp4", {"Range": f"bytes={len(VIDEO_BYTES)}-"})
    assert resp.status == 416
    assert resp.getheader("Content-Range") == f"bytes */{len(VIDEO_BYTES)}"
    assert body == b""


def test_missing_file_is_404(server):
    resp, _ = request(server, "/nope.mp4")
    assert resp.status == 404


def test_directory_is_404(server):
    resp, _ = request(server, "/")
    assert resp.status == 404


def test_path_traversal_is_blocked(server):
    resp, body = request(server, "/../secret.txt")
    assert resp.status == 404
    assert b"top secret" not in body
