"""Smoke-тест вкладки «План» через streamlit.testing (без браузера) на изолированной БД."""
import shutil
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from lang_analyser import bootstrap, config  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "app.py")


@pytest.fixture
def app(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    for srt in sorted((ROOT / "sample_videos").glob("*.srt")):
        shutil.copy(srt, samples / srt.name)
        (samples / f"{srt.stem}.mp4").write_bytes(b"")          # файл-заглушка: план видео не читает
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(config, "SAMPLE_DIR", samples)
    monkeypatch.setattr(config, "SAMPLE_VOCAB", ROOT / "sample_words.txt")
    monkeypatch.setattr(bootstrap, "start_media_server", lambda *a, **k: None)
    st.cache_resource.clear()
    yield AppTest.from_file(APP, default_timeout=60)
    st.cache_resource.clear()


def _button(at, label):
    return next(b for b in at.button if label in b.label)


def test_plan_tab_builds_without_errors(app):
    at = app.run()
    assert not at.exception
    assert _button(at, "Построить план").disabled            # ничего не выбрано — кнопка неактивна
    assert at.session_state["sp_result"] is None if "sp_result" in at.session_state else True

    _button(at, "Все").click().run()
    assert len(at.multiselect(key="sp_videos").value) == 2
    assert "sp_result" not in at.session_state                # выбор сам по себе ничего не считает

    _button(at, "Построить план").click().run()
    assert not at.exception
    res = at.session_state["sp_result"]
    assert len(res["corpus"].videos) == 2 and res["fit"] is not None
    assert any("покрытие известными лексическими токенами" in i.value for i in at.info)

    at.radio(key="sp_mode").set_value("balanced").run()
    assert not at.exception
    at.text_input(key="sp_targets").set_value("50, 99.9").run()
    assert not at.exception


def test_plan_tab_lemma_toggle(app):
    pytest.importorskip("simplemma")
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    lemmas = at.session_state["sp_result"]
    assert lemmas["use_lemmas"] and not at.exception
    assert any("Слово = лемма" in i.value for i in at.info)

    at.toggle(key="sp_lemmas").set_value(False).run()
    assert any("изменились" in c.value for c in at.caption)       # старый план помечен устаревшим
    _button(at, "Построить план").click().run()
    surface = at.session_state["sp_result"]
    assert not surface["use_lemmas"] and not at.exception
    # формы сворачиваются: разных единиц с леммами меньше, токенов столько же
    assert len(lemmas["corpus"].items) < len(surface["corpus"].items)
    assert lemmas["corpus"].total_tokens == surface["corpus"].total_tokens


def test_plan_pick_words_then_quiz_and_back(app):
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    pool = at.session_state["sp_pool"]
    assert pool["items"] and pool["tiers"]
    keys = [it["key"] for it in pool["items"][:5]]
    at.session_state["sp_chosen"] = {pool["ids"]: keys}        # как будто перетащили в «Учить»

    _button(at, "Выбрать слова и учить").click().run()
    assert not at.exception
    _button(at, "🚀 Начать").click().run()
    assert not at.exception
    quiz = at.session_state["sp_quiz"]
    assert quiz["questions"] and at.session_state["sp_quiz_meta"]["keys"] == keys

    # ответить на всё, дойти до итога
    for _ in range(len(quiz["questions"])):
        r = next(r for r in at.radio if (r.key or "").startswith("sp_quiz_choice"))
        r.set_value(r.options[0]).run()
        _button(at, "Проверить").click().run()
        _button(at, "Дальше").click().run()
        assert not at.exception
    assert any("Результат" in s.value for s in at.success)
    _button(at, "Ещё раз").click().run()
    assert at.session_state["sp_quiz"]["pos"] == 0 and not at.exception

    # отдельный набор плана с выбранными словами
    from lang_analyser import db, repository
    with db.session() as conn:
        deck = next(d for d in repository.list_decks(conn) if d.name.startswith("🧭 План:"))
        assert sorted(repository.deck_words(conn, deck.id)) == sorted(keys)

    _button(at, "К плану").click().run()
    assert "sp_quiz" not in at.session_state and not at.exception


def test_plan_mark_all_checkbox(app):
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    at.checkbox(key="sp_mark_all").check().run()
    assert not at.exception
    assert any("Добавить отмеченные в словарь" in b.label and not b.disabled for b in at.button)


def test_plan_cards_mode_and_qwen_translate_button(app, monkeypatch):
    from lang_analyser import db, repository, translate
    asked = {}

    def fake(items, **kw):
        asked.update(items)
        return {k: f"перевод-{k}" for k in items}

    monkeypatch.setattr(translate, "translate_words", fake)
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    pool = at.session_state["sp_pool"]
    with db.session() as conn:
        have = {e.word for e in repository.list_vocabulary(conn) if e.translation}
    keys = [it["key"] for it in pool["items"] if it["key"] not in have][:4]
    at.session_state["sp_chosen"] = {pool["ids"]: keys}

    _button(at, "Выбрать слова и учить").click().run()
    _button(at, "Перевести").click().run()
    assert not at.exception
    assert set(asked) == set(keys) and any(asked.values())         # модель получила фразы из фильма
    with db.session() as conn:
        tr = {e.word: e.translation for e in repository.list_vocabulary(conn)}
    assert all(tr[k] == f"перевод-{k}" for k in keys)

    at.radio(key="sp_check_mode").set_value("cards").run()
    _button(at, "🚀 Начать").click().run()
    assert not at.exception
    assert at.session_state["sp_quiz_meta"]["mode"] == "cards"
    assert all(q.kind == "translate" for q in at.session_state["sp_quiz"]["questions"])
    md = " ".join(m.value for m in at.markdown)
    assert "[" in md and "#808495" in md                           # чтение кириллицей рядом со словом


def test_plan_group_words_by_meaning(app, monkeypatch):
    from lang_analyser import translate
    asked = {}

    def fake(items, **kw):
        asked.update(items)
        return {k: ("тема-a" if i % 2 else "тема-b") for i, k in enumerate(items)}

    monkeypatch.setattr(translate, "categorize_words", fake)
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    pool = at.session_state["sp_pool"]
    keys = [it["key"] for it in pool["items"]][-2:]
    at.session_state["sp_chosen"] = {pool["ids"]: keys}

    _button(at, "Выбрать слова и учить").click().run()
    _button(at, "По смыслу").click().run()
    assert not at.exception
    assert list(asked)[:2] == keys                                  # сначала выбранные слова
    items = at.session_state["sp_pool"]["items"]
    assert {it["cat"] for it in items if it["key"] in asked} == {"тема-a", "тема-b"}
    assert at.session_state["sp_chosen"][pool["ids"]] == keys       # выбор не потерян


def test_plan_popup_warns_but_allows_too_many_new_words(app, monkeypatch):
    from lang_analyser import lessons
    monkeypatch.setattr(lessons, "NEW_PER_DAY", 1)
    at = app.run()
    _button(at, "Все").click().run()
    _button(at, "Построить план").click().run()
    pool = at.session_state["sp_pool"]
    keys = [it["key"] for it in pool["items"] if not it["known"]][:3]
    at.session_state["sp_chosen"] = {pool["ids"]: keys}

    _button(at, "Выбрать слова и учить").click().run()
    assert any("стоит начать не больше 1" in w.value for w in at.warning)
    _button(at, "🚀 Начать").click().run()                                  # предупреждение не блокирует
    assert not at.exception and at.session_state["sp_quiz"]["questions"]
