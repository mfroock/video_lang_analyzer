"""Локальный HTTP-сервер для видео с поддержкой HTTP Range (нужно для перемотки)."""
import os
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from urllib.parse import unquote, urlsplit

CHUNK_SIZE = 1024 * 1024


def parse_range(range_header, file_size):
    """Разбирает заголовок 'bytes=start-end'.

    Возвращает (start, end) включительно, None если заголовка нет/он некорректен
    (тогда отдаём файл целиком), или "unsatisfiable" если диапазон за пределами файла.
    """
    if not range_header or not range_header.startswith("bytes="):
        return None
    spec = range_header[len("bytes="):].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            # суффиксный диапазон: последние N байт
            if end_s == "":
                return None
            length = int(end_s)
            if length <= 0:
                return "unsatisfiable"
            return max(file_size - length, 0), file_size - 1
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    except ValueError:
        return None
    if start >= file_size or start > end:
        return "unsatisfiable"
    return start, min(end, file_size - 1)


def resolve_path(video_dir, request_path):
    """Путь к файлу внутри video_dir или None, если запрос пытается выйти за её пределы."""
    rel = unquote(urlsplit(request_path).path).lstrip("/")
    base = os.path.realpath(video_dir)
    full = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, full]) != base:
        return None
    return full


def make_handler(video_dir):
    class RangeHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            filepath = resolve_path(video_dir, self.path)
            if filepath is None or not os.path.isfile(filepath):
                self.send_error(404, "File not found")
                return

            file_size = os.path.getsize(filepath)
            rng = parse_range(self.headers.get("Range"), file_size)

            if rng == "unsatisfiable":
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if rng is None:
                start, end = 0, file_size - 1
                self.send_response(200)
            else:
                start, end = rng
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")

            length = end - start + 1 if file_size else 0
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.end_headers()

            try:
                with open(filepath, "rb") as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(CHUNK_SIZE, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # браузер оборвал соединение при перемотке — это нормально

    return RangeHTTPHandler


def create_server(video_dir, host="", port=8555):
    ThreadingTCPServer.allow_reuse_address = True
    ThreadingTCPServer.daemon_threads = True
    return ThreadingTCPServer((host, port), make_handler(video_dir))


def serve_forever(video_dir, host="", port=8555):
    try:
        with create_server(video_dir, host, port) as httpd:
            httpd.serve_forever()
    except OSError:
        pass  # порт уже занят (сервер запущен предыдущим сеансом Streamlit)
