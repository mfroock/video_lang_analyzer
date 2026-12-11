"""Все SQL-запросы приложения. UI работает только через эти функции."""
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from . import config, lessons
from .models import STATUSES, Deck, Example, Subtitle, Text, Video, VocabEntry

# ---------- пути к файлам ----------

def to_stored_path(path) -> str:
    """Внутри проекта храним относительный путь — БД переживёт перенос папки."""
    p = Path(path).resolve()
    try:
        return p.relative_to(config.ROOT).as_posix()
    except ValueError:
        return str(p)


def to_absolute_path(stored: str) -> Path:
    p = Path(stored)
    return p if p.is_absolute() else config.ROOT / p


# ---------- meta ----------

def get_meta(conn, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


# ---------- videos ----------

_VIDEO_SELECT = """
    SELECT v.*, COUNT(s.id) AS subtitle_count
    FROM videos v LEFT JOIN subtitles s ON s.video_id = v.id
"""


def _video(row) -> Video:
    return Video(
        id=row["id"], title=row["title"], file_path=row["file_path"], language=row["language"],
        is_sample=bool(row["is_sample"]), created_at=row["created_at"],
        subtitle_count=row["subtitle_count"],
    )


def add_video(conn, title: str, file_path, language: str = "es", is_sample: bool = False) -> int:
    cur = conn.execute(
        "INSERT INTO videos(title, file_path, language, is_sample) VALUES (?, ?, ?, ?)",
        (title, to_stored_path(file_path), language, int(is_sample)),
    )
    return cur.lastrowid


def list_videos(conn) -> list[Video]:
    rows = conn.execute(_VIDEO_SELECT + " GROUP BY v.id ORDER BY v.is_sample DESC, v.id").fetchall()
    return [_video(r) for r in rows]


def get_video(conn, video_id: int) -> Optional[Video]:
    row = conn.execute(_VIDEO_SELECT + " WHERE v.id = ? GROUP BY v.id", (video_id,)).fetchone()
    return _video(row) if row else None


def delete_video(conn, video_id: int) -> Optional[Video]:
    video = get_video(conn, video_id)
    if video:
        conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
    return video


# ---------- subtitles ----------

def replace_subtitles(conn, video_id: int, subs: Iterable[dict]) -> int:
    conn.execute("DELETE FROM subtitles WHERE video_id = ?", (video_id,))
    rows = [(video_id, i, s["start"], s["end"], s["text"]) for i, s in enumerate(subs, start=1)]
    conn.executemany(
        "INSERT INTO subtitles(video_id, position, start_sec, end_sec, text) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    return len(rows)


def get_subtitles(conn, video_id: int) -> list[Subtitle]:
    rows = conn.execute(
        "SELECT position, start_sec, end_sec, text FROM subtitles "
        "WHERE video_id = ? ORDER BY start_sec, position",
        (video_id,),
    ).fetchall()
    return [Subtitle(r["position"], r["start_sec"], r["end_sec"], r["text"]) for r in rows]


def subtitle_durations(conn) -> dict[int, float]:
    """video_id -> конец последней фразы (сек): приблизительная длительность без чтения видео."""
    return {r[0]: r[1] for r in conn.execute("SELECT video_id, MAX(end_sec) FROM subtitles GROUP BY video_id")}


# ---------- vocabulary ----------

def _normalize_word(word: str) -> str:
    return (word or "").strip().lower()


def _clean_translation(translation: Optional[str]) -> Optional[str]:
    translation = (translation or "").strip()
    return translation or None


def _check_status(status: str) -> str:
    if status not in STATUSES:
        raise ValueError(f"Неизвестный статус: {status!r}")
    return status


def _entry(r) -> VocabEntry:
    return VocabEntry(
        r["id"], r["word"], r["translation"], r["status"], r["added_at"],
        r["box"], r["due_at"], r["correct_count"], r["wrong_count"],
    )


def list_vocabulary(conn) -> list[VocabEntry]:
    return [_entry(r) for r in conn.execute("SELECT * FROM vocabulary ORDER BY word")]


def get_word(conn, word_id: int) -> Optional[VocabEntry]:
    row = conn.execute("SELECT * FROM vocabulary WHERE id = ?", (word_id,)).fetchone()
    return _entry(row) if row else None


def ensure_word(conn, word: str, translation: Optional[str] = None) -> int:
    """id слова; если его нет — добавляет. Пустой перевод у существующего слова дописывает."""
    word = _normalize_word(word)
    if not word:
        raise ValueError("Пустое слово")
    translation = _clean_translation(translation)
    row = conn.execute("SELECT id, translation FROM vocabulary WHERE word = ?", (word,)).fetchone()
    if row:
        if translation and not row["translation"]:
            conn.execute("UPDATE vocabulary SET translation = ? WHERE id = ?", (translation, row["id"]))
        return row["id"]
    return add_word(conn, word, translation)


def set_translation(conn, word_id: int, translation: Optional[str]) -> None:
    conn.execute("UPDATE vocabulary SET translation = ? WHERE id = ?", (_clean_translation(translation), word_id))


def known_words(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT word FROM vocabulary")}


def add_word(conn, word: str, translation: Optional[str] = None, status: str = "learning") -> int:
    word = _normalize_word(word)
    if not word:
        raise ValueError("Пустое слово")
    cur = conn.execute(
        "INSERT INTO vocabulary(word, translation, status) VALUES (?, ?, ?)",
        (word, _clean_translation(translation), _check_status(status)),
    )
    return cur.lastrowid


def update_word(conn, word_id: int, word: str, translation: Optional[str], status: str) -> None:
    word = _normalize_word(word)
    if not word:
        raise ValueError("Пустое слово")
    conn.execute(
        "UPDATE vocabulary SET word = ?, translation = ?, status = ? WHERE id = ?",
        (word, _clean_translation(translation), _check_status(status), word_id),
    )


def delete_words(conn, word_ids: Iterable[int]) -> int:
    ids = [(int(i),) for i in word_ids]
    conn.executemany("DELETE FROM vocabulary WHERE id = ?", ids)
    return len(ids)


def sync_vocabulary(conn, rows: Iterable[dict]) -> dict:
    """Приводит таблицу к состоянию из редактора: rows = [{id|None, word, translation, status}].
    Строки без id добавляются, отсутствующие id удаляются, изменённые обновляются.
    Возвращает {"added", "updated", "deleted"}."""
    current = {e.id: e for e in list_vocabulary(conn)}
    existing, new = {}, []
    for row in rows:
        clean = (
            _normalize_word(row.get("word")),
            _clean_translation(row.get("translation")),
            row.get("status") or "learning",
        )
        row_id = row.get("id")
        if row_id is None:
            if clean[0]:
                new.append(clean)
        elif int(row_id) in current and clean[0]:   # стёртое слово = удаление строки
            existing[int(row_id)] = clean

    # порядок важен для UNIQUE(word): сначала удаляем, потом обновляем, потом добавляем
    deleted = delete_words(conn, [i for i in current if i not in existing])
    updated = 0
    for row_id, (word, translation, status) in existing.items():
        old = current[row_id]
        if (old.word, old.translation, old.status) != (word, translation, status):
            update_word(conn, row_id, word, translation, status)
            updated += 1
    for word, translation, status in new:
        add_word(conn, word, translation, status)
    return {"added": len(new), "updated": updated, "deleted": deleted}


def import_words(conn, entries: Iterable[tuple[str, Optional[str]]]) -> int:
    """Добавляет слова (word, translation); существующим дописывает перевод, если его не было.
    Возвращает число новых слов."""
    before = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
    for word, translation in entries:
        word = _normalize_word(word)
        if not word:
            continue
        conn.execute(
            "INSERT INTO vocabulary(word, translation) VALUES (?, ?) "
            "ON CONFLICT(word) DO UPDATE SET translation = COALESCE(vocabulary.translation, excluded.translation)",
            (word, _clean_translation(translation)),
        )
    after = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
    return after - before


def mark_known(conn, words: Iterable[str], status: str = "mastered") -> int:
    """Добавляет слова в словарь с указанным статусом; уже существующие не трогает.
    Возвращает число новых слов."""
    status = _check_status(status)
    before = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
    conn.executemany(
        "INSERT INTO vocabulary(word, status) VALUES (?, ?) ON CONFLICT(word) DO NOTHING",
        [(w, status) for w in {_normalize_word(w) for w in words} if w],
    )
    return conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0] - before


# ---------- примеры фраз из фильмов ----------

def add_example(conn, word_id: int, video_id: int, start: float, end: float, text: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO word_examples(word_id, video_id, start_sec, end_sec, text) VALUES (?, ?, ?, ?, ?)",
        (word_id, video_id, start, end, text),
    )


def examples_for(conn, word_ids: Iterable[int], per_word: int = 3) -> dict[int, list[Example]]:
    ids = [int(i) for i in word_ids]
    result: dict[int, list[Example]] = {i: [] for i in ids}
    if not ids:
        return result
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT e.*, v.title AS video_title FROM word_examples e JOIN videos v ON v.id = e.video_id "
        f"WHERE e.word_id IN ({marks}) ORDER BY e.word_id, length(e.text), e.start_sec",
        ids,
    ).fetchall()
    for r in rows:
        bucket = result[r["word_id"]]
        if len(bucket) < per_word:
            bucket.append(Example(r["word_id"], r["video_id"], r["video_title"], r["start_sec"], r["end_sec"], r["text"]))
    return result


# ---------- наборы карточек ----------

def create_deck(conn, name: str, video_id: Optional[int] = None) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Пустое название набора")
    return conn.execute("INSERT INTO decks(name, video_id) VALUES (?, ?)", (name, video_id)).lastrowid


def add_words_to_deck(conn, deck_id: int, word_ids: Iterable[int]) -> int:
    before = conn.execute("SELECT COUNT(*) FROM deck_words WHERE deck_id = ?", (deck_id,)).fetchone()[0]
    conn.executemany("INSERT OR IGNORE INTO deck_words(deck_id, word_id) VALUES (?, ?)",
                     [(deck_id, int(w)) for w in word_ids])
    after = conn.execute("SELECT COUNT(*) FROM deck_words WHERE deck_id = ?", (deck_id,)).fetchone()[0]
    return after - before


def set_deck_words(conn, deck_id: int, word_ids: Iterable[int]) -> None:
    """Заменяет состав набора (слова в словаре остаются)."""
    conn.execute("DELETE FROM deck_words WHERE deck_id = ?", (deck_id,))
    add_words_to_deck(conn, deck_id, word_ids)


def deck_words(conn, deck_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT w.word FROM deck_words dw JOIN vocabulary w ON w.id = dw.word_id WHERE dw.deck_id = ? "
        "ORDER BY w.word", (deck_id,))]


# Повторение: слово уже учили, и срок подошёл. Новое: ещё ни разу не повторяли
# (слова, отмеченные «знаю» — status mastered, — новыми не считаются и в очередь не попадают).
_REVIEW_DUE = "(w.last_reviewed_at IS NOT NULL AND (w.due_at IS NULL OR w.due_at <= datetime('now')))"
_NEW = "(w.last_reviewed_at IS NULL AND w.status = 'learning')"


def new_words_status(conn) -> lessons.NewWordsStatus:
    """Сколько новых слов можно начать сегодня с учётом долгов по повторению (день — по UTC)."""
    overdue, forgotten, started, new = conn.execute(f"""
        SELECT SUM(w.last_reviewed_at IS NOT NULL AND w.due_at <= datetime('now', ?)),
               SUM(w.last_reviewed_at IS NOT NULL AND w.box = 1 AND w.status = 'learning'),
               SUM(date(w.first_reviewed_at) = date('now')),
               SUM({_NEW})
        FROM vocabulary w""", (f"-{lessons.OVERDUE_GRACE_DAYS} days",)).fetchone()
    answers, correct = conn.execute(
        "SELECT COUNT(*), SUM(correct) FROM review_log WHERE reviewed_at >= datetime('now', ?)",
        (f"-{lessons.ACCURACY_DAYS} days",)).fetchone()
    accuracy = correct / answers if answers >= lessons.ACCURACY_MIN_ANSWERS else None
    limit, reason = lessons.new_words_allowance(overdue or 0, forgotten or 0, accuracy)
    left = max(limit - (started or 0), 0)
    return lessons.NewWordsStatus(limit, started or 0, left, max((new or 0) - left, 0), reason)


def new_left_today(conn) -> int:
    return new_words_status(conn).left


def count_new(conn, words: Iterable[str]) -> int:
    """Сколько из слов ещё ни разу не повторяли (или их нет в словаре)."""
    words = {_normalize_word(w) for w in words} - {""}
    if not words:
        return 0
    marks = ",".join("?" * len(words))
    started = conn.execute(f"SELECT COUNT(*) FROM vocabulary WHERE word IN ({marks}) AND last_reviewed_at IS NOT NULL",
                           list(words)).fetchone()[0]
    return len(words) - started


def list_decks(conn) -> list[Deck]:
    rows = conn.execute(f"""
        SELECT d.*, COUNT(w.id) AS word_count,
               COALESCE(SUM({_REVIEW_DUE}), 0) + MIN(COALESCE(SUM({_NEW}), 0), ?) AS due_count
        FROM decks d
        LEFT JOIN deck_words dw ON dw.deck_id = d.id
        LEFT JOIN vocabulary w ON w.id = dw.word_id
        GROUP BY d.id ORDER BY d.id
    """, (new_left_today(conn),)).fetchall()
    return [Deck(r["id"], r["name"], r["video_id"], r["created_at"], r["word_count"], r["due_count"]) for r in rows]


def delete_deck(conn, deck_id: int) -> None:
    conn.execute("DELETE FROM decks WHERE id = ?", (deck_id,))


def deck_cards(conn, deck_id: Optional[int] = None, due_only: bool = False) -> list[VocabEntry]:
    """Слова набора (deck_id=None — весь словарь). due_only — только те, что пора повторить:
    все подошедшие повторения + новые слова в пределах дневного лимита."""
    sql = "SELECT w.* FROM vocabulary w"
    params: list = []
    if deck_id is not None:
        sql += " JOIN deck_words dw ON dw.word_id = w.id AND dw.deck_id = ?"
        params.append(deck_id)
    order = " ORDER BY (w.due_at IS NOT NULL), w.due_at, w.box, w.word"
    if not due_only:
        return [_entry(r) for r in conn.execute(sql + order, params)]
    due = [_entry(r) for r in conn.execute(sql + f" WHERE {_REVIEW_DUE}" + order, params)]
    new = [_entry(r) for r in conn.execute(sql + f" WHERE {_NEW} ORDER BY w.added_at, w.id LIMIT ?",
                                           params + [new_left_today(conn)])]
    return due + new


def due_count(conn) -> int:
    """Сколько слов в очереди повторения сейчас (с учётом лимита новых слов в день)."""
    due, new = conn.execute(f"SELECT SUM({_REVIEW_DUE}), SUM({_NEW}) FROM vocabulary w").fetchone()
    return (due or 0) + min(new or 0, new_left_today(conn))


# ---------- повторения ----------

def apply_review(conn, word_id: int, grade: str, now=None):
    entry = get_word(conn, word_id)
    if entry is None:
        return None
    now = now or lessons.utcnow()
    if grade != "again" and entry.due_at and entry.due_at > lessons.to_db_time(now):
        # срок ещё не подошёл: верный ответ засчитываем, но коробку не двигаем —
        # иначе пять квизов за вечер делают слово «выученным» без интервалов
        conn.execute("UPDATE vocabulary SET correct_count = correct_count + 1, last_reviewed_at = ? WHERE id = ?",
                     (lessons.to_db_time(now), word_id))
        return lessons.ReviewResult(entry.box, datetime.strptime(entry.due_at, lessons.DB_TIME), entry.status, True)
    res = lessons.next_review(entry.box, grade, now)
    conn.execute(
        """UPDATE vocabulary SET box = ?, due_at = ?, status = ?, last_reviewed_at = ?,
               first_reviewed_at = COALESCE(first_reviewed_at, ?),
               correct_count = correct_count + ?, wrong_count = wrong_count + ?
           WHERE id = ?""",
        (res.box, lessons.to_db_time(res.due_at), res.status, lessons.to_db_time(now), lessons.to_db_time(now),
         int(res.correct), int(not res.correct), word_id),
    )
    # в журнал — только настоящие повторения (ранние ответы выше не говорят, помнишь ли через интервал)
    conn.execute("INSERT INTO review_log(word_id, reviewed_at, grade, correct) VALUES (?, ?, ?, ?)",
                 (word_id, lessons.to_db_time(now), grade, int(res.correct)))
    return res


# ---------- карточки из фильма ----------

def create_cards_from_video(conn, video_id: int, items: Iterable[tuple[str, Optional[str]]],
                            deck_id: Optional[int] = None, deck_name: Optional[str] = None,
                            examples_per_word: int = 3) -> dict:
    """items = [(слово, перевод)]: добавляет слова в словарь, примеры фраз из этого видео и в набор."""
    subtitles = get_subtitles(conn, video_id)
    if deck_id is None:
        deck_id = create_deck(conn, deck_name or f"Видео #{video_id}", video_id)
    word_ids = []
    for word, translation in items:
        word_id = ensure_word(conn, word, translation)
        word_ids.append(word_id)
        for sub in lessons.pick_examples(subtitles, _normalize_word(word), limit=examples_per_word):
            add_example(conn, word_id, video_id, sub.start, sub.end, sub.text)
    added = add_words_to_deck(conn, deck_id, word_ids)
    return {"deck_id": deck_id, "words": len(word_ids), "added_to_deck": added}


def subtitles_signature(conn) -> tuple:
    """Дешёвый «отпечаток» всех субтитров и названий — ключ кэша индекса похожих фраз."""
    subs = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(length(text)), 0) FROM subtitles"
    ).fetchone()
    titles = conn.execute("SELECT group_concat(id || ':' || title, '|') FROM videos").fetchone()[0]
    return tuple(subs) + (titles or "",)


def all_phrases(conn):
    """Все фразы библиотеки для индекса похожих фраз."""
    from .similarity import Phrase
    rows = conn.execute(
        "SELECT s.video_id, v.title, s.start_sec, s.end_sec, s.text "
        "FROM subtitles s JOIN videos v ON v.id = s.video_id ORDER BY s.video_id, s.start_sec"
    ).fetchall()
    return [Phrase(r[0], r[1], r[2], r[3], r[4]) for r in rows]



# ---------- тексты ----------

def _text(r) -> Text:
    return Text(r["id"], r["title"], r["body"], r["language"], bool(r["is_sample"]), r["created_at"])


def add_text(conn, title: str, body: str, is_sample: bool = False) -> int:
    title, body = (title or "").strip(), (body or "").strip()
    if not body:
        raise ValueError("Пустой текст")
    return conn.execute(
        "INSERT INTO texts(title, body, is_sample) VALUES (?, ?, ?)",
        (title or body.splitlines()[0][:60], body, int(is_sample)),
    ).lastrowid


def list_texts(conn) -> list[Text]:
    return [_text(r) for r in conn.execute("SELECT * FROM texts ORDER BY is_sample DESC, id")]


def get_text(conn, text_id: int) -> Optional[Text]:
    row = conn.execute("SELECT * FROM texts WHERE id = ?", (text_id,)).fetchone()
    return _text(row) if row else None


def delete_text(conn, text_id: int) -> None:
    conn.execute("DELETE FROM texts WHERE id = ?", (text_id,))
