"""Smoke-тесты UI через streamlit.testing (без браузера) на изолированной БД."""
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from lang_analyser import bootstrap, config, db, repository  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    # БД и медиа — во временной папке, без демо-видео и словаря; настоящий сервер на 8555 не поднимаем
    empty_samples = tmp_path / "samples"
    empty_samples.mkdir()
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(config, "SAMPLE_DIR", empty_samples)
    monkeypatch.setattr(config, "SAMPLE_VOCAB", tmp_path / "no_words.txt")
    monkeypatch.setattr(bootstrap, "start_media_server", lambda *a, **k: None)
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def test_app_renders_with_empty_library():
    at = AppTest.from_file(APP).run(timeout=60)
    assert not at.exception
    assert "Испанские Субтитры" in at.title[0].value
    assert any("Библиотека пуста" in i.value for i in at.info)
    with db.session() as conn:
        assert repository.list_videos(conn) == []
        assert not repository.known_words(conn)


def test_sidebar_defaults():
    at = AppTest.from_file(APP).run(timeout=60)
    assert at.sidebar.color_picker[0].value.upper() == "#2ECC71"
    assert at.sidebar.slider[0].value == 24
