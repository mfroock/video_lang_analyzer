"""Подключение к SQLite и схема БД.

Медиафайлы лежат на диске (data/media, sample_videos), в БД — только пути к ним:
класть сотни мегабайт видео в SQLite как BLOB неудобно и медленно.
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    id         INTEGER PRIMARY KEY,
    title      TEXT    NOT NULL,
    file_path  TEXT    NOT NULL,
    language   TEXT    NOT NULL DEFAULT 'es',
    is_sample  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS subtitles (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL,
    start_sec REAL    NOT NULL,
    end_sec   REAL    NOT NULL,
    text      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subtitles_video ON subtitles(video_id, start_sec);

CREATE TABLE IF NOT EXISTS vocabulary (
    id          INTEGER PRIMARY KEY,
    word        TEXT NOT NULL UNIQUE,
    translation TEXT,
    status      TEXT NOT NULL DEFAULT 'learning' CHECK (status IN ('learning', 'mastered')),
    added_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# v2: уроки — интервальные повторения, примеры фраз из фильмов, наборы карточек
SCHEMA_V2 = """
ALTER TABLE vocabulary ADD COLUMN box INTEGER NOT NULL DEFAULT 1;   -- коробка Лейтнера 1..7 (lessons.MAX_BOX)
ALTER TABLE vocabulary ADD COLUMN due_at TEXT;                      -- когда повторить (NULL = сразу)
ALTER TABLE vocabulary ADD COLUMN correct_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vocabulary ADD COLUMN wrong_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vocabulary ADD COLUMN last_reviewed_at TEXT;

CREATE TABLE IF NOT EXISTS word_examples (
    id        INTEGER PRIMARY KEY,
    word_id   INTEGER NOT NULL REFERENCES vocabulary(id) ON DELETE CASCADE,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    start_sec REAL    NOT NULL,
    end_sec   REAL    NOT NULL,
    text      TEXT    NOT NULL,
    UNIQUE (word_id, video_id, start_sec)
);
CREATE INDEX IF NOT EXISTS idx_word_examples_word ON word_examples(word_id);

CREATE TABLE IF NOT EXISTS decks (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    video_id   INTEGER REFERENCES videos(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS deck_words (
    deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    word_id INTEGER NOT NULL REFERENCES vocabulary(id) ON DELETE CASCADE,
    PRIMARY KEY (deck_id, word_id)
);
"""

# v3: испанские тексты для чтения с привязкой к фильмам
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS texts (
    id         INTEGER PRIMARY KEY,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT 'es',
    is_sample  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# v4: дата первого повторения — для лимита новых слов в день
SCHEMA_V4 = """
ALTER TABLE vocabulary ADD COLUMN first_reviewed_at TEXT;
UPDATE vocabulary SET first_reviewed_at = last_reviewed_at;
"""

# v5: журнал ответов — точность за последние дни (для лимита новых слов)
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS review_log (
    id          INTEGER PRIMARY KEY,
    word_id     INTEGER NOT NULL REFERENCES vocabulary(id) ON DELETE CASCADE,
    reviewed_at TEXT    NOT NULL,
    grade       TEXT    NOT NULL,
    correct     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_log_at ON review_log(reviewed_at);
"""

# Миграции применяются по порядку; номер последней хранится в PRAGMA user_version.
MIGRATIONS = {1: SCHEMA_V1, 2: SCHEMA_V2, 3: SCHEMA_V3, 4: SCHEMA_V4, 5: SCHEMA_V5}
SCHEMA_VERSION = max(MIGRATIONS)


def connect(db_path=None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session(db_path=None):
    """Соединение + транзакция: commit при успехе, rollback при исключении."""
    conn = connect(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def init_db(conn: sqlite3.Connection) -> None:
    """Создаёт схему или доводит существующую БД до последней версии, не теряя данных."""
    current = schema_version(conn)
    for version in sorted(MIGRATIONS):
        if version > current:
            conn.executescript(MIGRATIONS[version])
            conn.execute(f"PRAGMA user_version = {version}")
            conn.commit()
