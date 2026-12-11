"""Пути и настройки. Всё переопределяется переменными окружения (удобно для тестов)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("VLA_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.environ.get("VLA_DB_PATH", DATA_DIR / "app.db"))
MEDIA_DIR = Path(os.environ.get("VLA_MEDIA_DIR", DATA_DIR / "media"))

SAMPLE_DIR = Path(os.environ.get("VLA_SAMPLE_DIR", ROOT / "sample_videos"))
SAMPLE_VOCAB = Path(os.environ.get("VLA_SAMPLE_VOCAB", ROOT / "sample_words.txt"))

MEDIA_HOST = os.environ.get("VLA_MEDIA_HOST", "127.0.0.1")
MEDIA_PORT = int(os.environ.get("VLA_MEDIA_PORT", "8555"))

VIDEO_EXTENSIONS = (".mp4", ".webm")

# Автоперевод слов локальной моделью через Ollama
OLLAMA_URL = os.environ.get("VLA_OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("VLA_OLLAMA_MODEL", "qwen3.8:27b")
