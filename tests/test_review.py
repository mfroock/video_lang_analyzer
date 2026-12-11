"""Интервальные повторения: оценки, ранние повторения, лимит новых слов в день."""
from datetime import datetime, timedelta

import pytest

from lang_analyser import config, db, lessons, repository


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    with db.session() as c:
        db.init_db(c)
        yield c


def _add(conn, *words):
    return [repository.ensure_word(conn, w) for w in words]


def test_intervals_grow_to_64_days_and_mastered_from_box_5():
    now = datetime(2026, 1, 1)
    box, seen = 1, []
    for _ in range(8):
        r = lessons.next_review(box, "good", now)
        seen.append(((r.due_at - now).days, r.status))
        box = r.box
    assert [d for d, _ in seen] == [2, 4, 8, 16, 32, 64, 64, 64]
    assert [s for _, s in seen][:4] == ["learning", "learning", "learning", "mastered"]
    assert lessons.next_review(7, "again", now).box == 1


def test_correct_answer_before_due_does_not_promote(conn):
    (wid,) = _add(conn, "casa")
    repository.apply_review(conn, wid, "good")                 # новое слово — коробка 2
    first = repository.get_word(conn, wid)
    assert first.box == 2
    for _ in range(5):                                         # пять квизов подряд в тот же день
        repository.apply_review(conn, wid, "good")
    again = repository.get_word(conn, wid)
    assert (again.box, again.due_at) == (2, first.due_at) and again.correct_count == 6
    repository.apply_review(conn, wid, "again")                # ошибка сбрасывает всегда
    assert repository.get_word(conn, wid).box == 1

    later = lessons.utcnow() + timedelta(days=3)               # срок подошёл — снова растёт
    repository.apply_review(conn, wid, "good", now=later)
    repository.apply_review(conn, wid, "good", now=later + timedelta(days=3))
    assert repository.get_word(conn, wid).box == 3


def test_new_words_are_capped_per_day(conn, monkeypatch):
    monkeypatch.setattr(lessons, "NEW_PER_DAY", 3)
    ids = _add(conn, *[f"w{i}" for i in range(10)])
    repository.mark_known(conn, ["ya_sé"])                     # «знаю» — не новое и не в очереди
    assert repository.due_count(conn) == 3
    assert [e.word for e in repository.deck_cards(conn, due_only=True)] == ["w0", "w1", "w2"]

    repository.apply_review(conn, ids[0], "again")             # начато сегодня: лимит тратится,
    repository.apply_review(conn, ids[1], "good")              # «again» сразу снова в очереди
    queue = [e.word for e in repository.deck_cards(conn, due_only=True)]
    assert queue == ["w0", "w2"]
    assert repository.due_count(conn) == 2
    assert len(repository.deck_cards(conn)) == 11              # без due_only — всё, как раньше

    deck = repository.create_deck(conn, "d", None)
    repository.set_deck_words(conn, deck, ids)
    assert repository.list_decks(conn)[0].due_count == 2


def test_new_words_allowance_strictest_rule_wins():
    full = lessons.NEW_PER_DAY
    assert lessons.new_words_allowance(0, 0, None) == (full, "")            # нет данных — обычный лимит
    assert lessons.new_words_allowance(0, 0, 0.95) == (full, "")
    assert lessons.new_words_allowance(0, 0, 0.85)[0] == full // 2
    assert lessons.new_words_allowance(0, 0, 0.75)[0] == round(full / 4)
    n, why = lessons.new_words_allowance(0, 0, 0.5)
    assert n == 0 and "сначала повторение" in why
    n, why = lessons.new_words_allowance(lessons.OVERDUE_LIMIT + 1, 0, 0.99)
    assert n == 0 and "просроченные" in why
    assert lessons.new_words_allowance(lessons.OVERDUE_LIMIT, 0, None)[0] == full
    n, why = lessons.new_words_allowance(0, lessons.FORGOTTEN_LIMIT, 0.99)
    assert n == 0 and "забытые" in why


def test_overdue_backlog_holds_new_words_until_cleared(conn, monkeypatch):
    monkeypatch.setattr(lessons, "OVERDUE_LIMIT", 2)
    old = _add(conn, "a", "b", "c")
    new = _add(conn, "n1", "n2")
    past = lessons.utcnow() - timedelta(days=10)
    for wid in old:
        repository.apply_review(conn, wid, "good", now=past)                # повторены давно, срок прошёл
    s = repository.new_words_status(conn)
    assert (s.limit, s.left, s.waiting) == (0, 0, 2) and "просроченные" in s.reason
    assert [e.word for e in repository.deck_cards(conn, due_only=True)] == ["a", "b", "c"]   # только долги

    repository.apply_review(conn, old[0], "good")                           # разгребли до лимита
    s = repository.new_words_status(conn)
    assert s.limit == lessons.NEW_PER_DAY and s.waiting == 0
    assert {"n1", "n2"} <= {e.word for e in repository.deck_cards(conn, due_only=True)}  # новые не пропали
    assert new


def test_forgotten_words_and_low_accuracy_hold_new_words(conn, monkeypatch):
    monkeypatch.setattr(lessons, "FORGOTTEN_LIMIT", 2)
    monkeypatch.setattr(lessons, "ACCURACY_MIN_ANSWERS", 4)
    ids = _add(conn, "a", "b", "c", "d", "nuevo")
    repository.apply_review(conn, ids[0], "again")
    repository.apply_review(conn, ids[1], "again")
    s = repository.new_words_status(conn)
    assert s.limit == 0 and "забытые" in s.reason

    monkeypatch.setattr(lessons, "FORGOTTEN_LIMIT", 3)                      # дальше проверяем только точность
    repository.apply_review(conn, ids[0], "good")                           # вспомнили — из 1-й коробки
    repository.apply_review(conn, ids[1], "good")
    repository.apply_review(conn, ids[2], "again")
    repository.apply_review(conn, ids[3], "again")
    s = repository.new_words_status(conn)                                   # 2 из 6 — точность 33%
    assert s.limit == 0 and "точность" in s.reason


def test_only_real_reviews_go_to_the_log(conn):
    (wid,) = _add(conn, "casa")
    repository.apply_review(conn, wid, "good")
    repository.apply_review(conn, wid, "good")                              # до срока — не в журнал
    repository.apply_review(conn, wid, "again")
    rows = conn.execute("SELECT grade, correct FROM review_log ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("good", 1), ("again", 0)]
    assert repository.count_new(conn, ["casa", "perro", "Perro "]) == 1
