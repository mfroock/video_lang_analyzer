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
