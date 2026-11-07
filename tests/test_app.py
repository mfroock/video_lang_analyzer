"""Smoke-тесты UI через streamlit.testing (без браузера)."""
import os

import pytest
from streamlit.testing.v1 import AppTest

import media_server

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app.py")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    # не поднимаем настоящий сервер на 8555 и не создаём media_temp в проекте
    monkeypatch.setattr(media_server, "serve_forever", lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)


def test_app_renders_without_uploads():
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception
    assert "Испанские Субтитры" in at.title[0].value
    assert any("загрузите видеофайл" in i.value for i in at.info)
    assert at.session_state.vocab_set == set()
    assert at.session_state.parsed_subs == []


def test_sidebar_defaults():
    at = AppTest.from_file(APP).run(timeout=30)
    assert at.sidebar.color_picker[0].value.upper() == "#2ECC71"
    assert at.sidebar.slider[0].value == 24
