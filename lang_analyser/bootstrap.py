"""Инициализация: схема БД, сиды, запуск медиасервера."""
import re
import threading

from . import config, db, repository, seed
from .media_server import create_server

_VIDEO_URL = re.compile(r"^/videos/(\d+)(?:[/?#].*)?$")


def init_storage(db_path=None) -> bool:
    """Создаёт схему и при первом запуске наполняет демо-данными. True — если был сидинг."""
    config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    with db.session(db_path) as conn:
        db.init_db(conn)
        seeded = seed.seed(conn)
        seed.seed_lessons(conn)
        seed.seed_texts(conn)
        return seeded


def video_resolver(db_path=None):
    """`/videos/<id>` -> путь к файлу из БД."""
    def resolve(request_path):
        m = _VIDEO_URL.match(request_path)
        if not m:
            return None
        with db.session(db_path) as conn:
            video = repository.get_video(conn, int(m.group(1)))
        return str(repository.to_absolute_path(video.file_path)) if video else None
    return resolve


def start_media_server(host=None, port=None, db_path=None):
    """Запускает сервер в фоновом потоке. Возвращает сервер или None, если порт занят."""
    try:
        server = create_server(video_resolver(db_path), host or config.MEDIA_HOST, port or config.MEDIA_PORT)
    except OSError:
        return None
    threading.Thread(target=server.serve_forever, daemon=True, name="media-server").start()
    return server


def video_url(video_id: int, host=None, port=None) -> str:
    host = host or config.MEDIA_HOST
    if host in ("", "0.0.0.0"):
        host = "127.0.0.1"
    return f"http://{host}:{port or config.MEDIA_PORT}/videos/{video_id}"
