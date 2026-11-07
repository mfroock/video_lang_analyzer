"""Вкладка «Урок»: карточки, квиз, создание карточек из фильма, наборы."""
import html
import math

import pandas as pd
import streamlit as st

from lang_analyser import bootstrap, db, lessons, repository
from lang_analyser.matching import tokenize

MODES = ["🃏 Карточки", "❓ Квиз", "🎬 Создать из фильма", "🗂️ Наборы"]


# ---------------- общие помощники ----------------

def _flash(message, kind="success"):
    st.session_state["_flash"] = (kind, message)


def fmt_time(sec: float) -> str:
    s = int(sec)
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def _highlight(text: str, word: str, color: str) -> str:
    """HTML фразы, где слово выделено. Всё экранируется — текст субтитров из БД."""
    out = []
    for part, is_word in tokenize(text):
        esc = html.escape(part)
        out.append(f'<b style="color:{color}">{esc}</b>' if is_word and part.lower() == word else esc)
    return "".join(out)


def _card_html(big: str, small: str = "") -> str:
    return (
        '<div style="text-align:center;padding:28px 12px 18px">'
        f'<div style="font-size:42px;font-weight:700;letter-spacing:.5px">{big}</div>'
        f'<div style="margin-top:10px;font-size:15px;opacity:.75">{small}</div></div>'
    )


def _example_block(ex, word, color):
    if not ex:
        return
    st.markdown(
        f'<div style="border-left:3px solid {color};padding:6px 12px;margin:6px 0;font-size:18px">'
        f'«{_highlight(ex.text, word, color)}»</div>'
        f'<div style="font-size:12px;opacity:.6;padding-left:15px">🎬 {html.escape(ex.video_title)} · {fmt_time(ex.start)}</div>',
        unsafe_allow_html=True,
    )


def clip_button(video_id, start, end, key):
    """Кнопка «послушать в фильме»: короткий фрагмент через локальный медиасервер."""
    flag = f"clip_{key}"
    if st.button("🎬 Послушать фразу в фильме", key=f"btn_{flag}"):
        st.session_state[flag] = not st.session_state.get(flag, False)
    if st.session_state.get(flag):
        st.video(
            bootstrap.video_url(video_id),
            start_time=max(int(start) - 1, 0),
            end_time=int(math.ceil(end)) + 1,
            autoplay=True,
        )


def _deck_select(key: str):
    with db.session() as conn:
        decks = repository.list_decks(conn)
        total = len(repository.list_vocabulary(conn))
        due = repository.due_count(conn)
    options = [None] + [d.id for d in decks]
    labels = {None: f"📚 Весь словарь — {total} слов, к повторению {due}"}
    labels.update({d.id: f"🗂️ {d.name} — {d.word_count} слов, к повторению {d.due_count}" for d in decks})
    return st.selectbox("Набор", options, format_func=labels.get, key=key)


# ---------------- карточки ----------------

def _flashcards(color):
    deck_id = _deck_select("fc_deck")
    due_only = st.toggle("Только те, что пора повторить", value=True, key="fc_due")

    c1, c2 = st.columns([1, 4])
    if c1.button("▶️ Начать", type="primary", key="fc_start"):
        with db.session() as conn:
            queue = [c.id for c in repository.deck_cards(conn, deck_id, due_only=due_only)]
        if not queue:
            st.info("Нечего повторять 🎉 Выключите «Только те, что пора повторить» или выберите другой набор.")
            st.session_state.pop("fc", None)
        else:
            st.session_state.fc = {"queue": queue, "pos": 0, "revealed": False,
                                   "stats": {g: 0 for g in lessons.GRADES}}

    fc = st.session_state.get("fc")
    if not fc:
        st.caption("Карточка: слово и фраза из фильма → вспомните перевод → откройте ответ и оцените себя. "
                   "«Помню» — слово вернётся через несколько дней, «Не помню» — ещё раз в этом же раунде.")
        return
    if c2.button("⏹ Закончить", key="fc_stop"):
        st.session_state.pop("fc")
        st.rerun()

    queue, pos = fc["queue"], fc["pos"]
    if pos >= len(queue):
        s = fc["stats"]
        st.success(f"Раунд окончен! ✅ {s['good']} · 🤔 {s['hard']} · ❌ {s['again']}")
        if st.button("🔁 Новый раунд", key="fc_again"):
            st.session_state.pop("fc")
            st.rerun()
        return

    with db.session() as conn:
        card = repository.get_word(conn, queue[pos])
        examples = repository.examples_for(conn, [card.id]).get(card.id, []) if card else []
    if card is None:          # слово удалили во время раунда
        fc["pos"] += 1
        st.rerun()

    st.progress(pos / len(queue), text=f"Карточка {pos + 1} из {len(queue)} · уровень {card.box}/{lessons.MAX_BOX}")
    ex = examples[0] if examples else None

    with st.container(border=True):
        st.markdown(_card_html(html.escape(card.word)), unsafe_allow_html=True)
        _example_block(ex, card.word, color)

        if not fc["revealed"]:
            if st.button("👀 Показать ответ", type="primary", width="stretch", key=f"fc_reveal_{pos}"):
                fc["revealed"] = True
                st.rerun()
            return

        st.divider()
        if card.translation:
            st.markdown(_card_html(html.escape(card.translation)), unsafe_allow_html=True)
        else:
            st.info("У слова нет перевода — можно добавить прямо здесь:")
            new_tr = st.text_input("Перевод", key=f"fc_tr_{card.id}")
            if st.button("Сохранить перевод", key=f"fc_tr_save_{card.id}") and new_tr.strip():
                with db.session() as conn:
                    repository.set_translation(conn, card.id, new_tr)
                st.rerun()

        for other in examples[1:]:
            _example_block(other, card.word, color)
        if ex:
            clip_button(ex.video_id, ex.start, ex.end, key=f"fc_{card.id}_{pos}")

        cols = st.columns(3)
        for col, grade in zip(cols, lessons.GRADES):
            if col.button(lessons.GRADE_LABELS[grade], width="stretch", key=f"fc_{grade}_{pos}"):
                with db.session() as conn:
                    repository.apply_review(conn, card.id, grade)
                fc["stats"][grade] += 1
                if grade == "again":
                    queue.append(card.id)      # ещё раз в конце раунда
                fc["pos"] += 1
                fc["revealed"] = False
                st.rerun()


# ---------------- квиз ----------------

def _quiz(color):
    deck_id = _deck_select("quiz_deck")
    n = st.slider("Вопросов", 5, 30, 10, key="quiz_n")

    if st.button("▶️ Новый квиз", type="primary", key="quiz_start"):
        with db.session() as conn:
            cards = repository.deck_cards(conn, deck_id)
            examples = repository.examples_for(conn, [c.id for c in cards])
            pool = repository.list_vocabulary(conn)
        questions = lessons.build_quiz(cards, examples, pool, n=n)
        if not questions:
            st.warning("Не из чего собрать вопросы: нужны слова с переводом (и хотя бы 4 разных перевода "
                       "в словаре) или карточки с фразами из фильма.")
            st.session_state.pop("quiz", None)
        else:
            st.session_state.quiz = {"questions": questions, "pos": 0, "score": 0, "answered": None, "mistakes": []}

    quiz = st.session_state.get("quiz")
    if not quiz:
        st.caption("Два типа вопросов: перевод слова и пропущенное слово во фразе из фильма. "
                   "Ответы тоже двигают интервалы повторения.")
        return

    qs, pos = quiz["questions"], quiz["pos"]
    if pos >= len(qs):
        st.success(f"Результат: **{quiz['score']} из {len(qs)}**")
        if quiz["mistakes"]:
            st.markdown("**Стоит повторить:**")
            for q in quiz["mistakes"]:
                st.markdown(f"- **{html.escape(q.word)}** — {html.escape(q.answer)}")
        return

    q = qs[pos]
    st.progress(pos / len(qs), text=f"Вопрос {pos + 1} из {len(qs)} · верно {quiz['score']}")
    with st.container(border=True):
        st.markdown(f"#### {html.escape(q.prompt)}")
        if q.context:
            ctx = html.escape(q.context).replace(lessons.BLANK, f'<b style="color:{color}">{lessons.BLANK}</b>')
            st.markdown(f'<div style="font-size:20px;padding:6px 0 10px">«{ctx}»</div>', unsafe_allow_html=True)

        choice = st.radio("Ответ", q.options, index=None, key=f"quiz_choice_{id(qs)}_{pos}",
                          disabled=quiz["answered"] is not None, label_visibility="collapsed")

        if quiz["answered"] is None:
            if st.button("Проверить", type="primary", disabled=choice is None, key=f"quiz_check_{pos}"):
                correct = choice == q.answer
                quiz["answered"] = choice
                quiz["score"] += int(correct)
                if not correct:
                    quiz["mistakes"].append(q)
                with db.session() as conn:
                    repository.apply_review(conn, q.word_id, "good" if correct else "again")
                st.rerun()
            return

        if quiz["answered"] == q.answer:
            st.success("Верно! ✅")
        else:
            st.error(f"Неверно. Правильный ответ: **{q.answer}**")
        if q.example:
            st.markdown(f"«{_highlight(q.example['text'], q.word, color)}»", unsafe_allow_html=True)
            clip_button(q.example["video_id"], q.example["start"], q.example["end"], key=f"quiz_{pos}")
        if st.button("Дальше →", type="primary", key=f"quiz_next_{pos}"):
            quiz["pos"] += 1
            quiz["answered"] = None
            st.rerun()


# ---------------- создать из фильма ----------------

def _create_from_video():
    with db.session() as conn:
        videos = repository.list_videos(conn)
        decks = repository.list_decks(conn)
        vocab = {e.word: e.translation for e in repository.list_vocabulary(conn)}
    videos = [v for v in videos if v.subtitle_count]
    if not videos:
        st.info("Нужно видео с субтитрами — добавьте его во вкладке «Библиотека».")
        return

    by_id = {v.id: v for v in videos}
    video_id = st.selectbox("Фильм", list(by_id), format_func=lambda i: by_id[i].title, key="cv_video")
    c1, c2, c3 = st.columns([2, 1, 1])
    mode = c1.radio("Слова", ["new", "all", "known"], horizontal=True, key="cv_mode",
                    format_func={"new": "Новые для меня", "all": "Все", "known": "Из моего словаря"}.get)
    hide_stop = c2.toggle("Скрыть служебные", value=True, key="cv_stop")
    search = c3.text_input("Поиск", key="cv_search", placeholder="слово…").strip().lower()

    with db.session() as conn:
        subtitles = repository.get_subtitles(conn, video_id)
    cands = lessons.candidate_words(subtitles, vocab, mode=mode, hide_stopwords=hide_stop)
    if search:
        cands = [c for c in cands if search in c.word]
    if not cands:
        st.caption("Ничего не найдено.")
        return

    st.caption("Отметьте слова галочкой и при желании впишите перевод. Для каждого слова сохранятся "
               "до 3 фраз из фильма с таймкодами — они появятся на карточке.")

    # Переводы, вписанные в прошлых версиях таблицы (до смены фильтра / «выбрать все»), не теряем
    typed = st.session_state.setdefault("cv_typed", {})
    prev = st.session_state.get("cv_prev")
    if prev and prev["key"] in st.session_state:
        for idx, changes in st.session_state[prev["key"]].get("edited_rows", {}).items():
            if "translation" in changes and int(idx) < len(prev["words"]):
                typed[prev["words"][int(idx)]] = changes["translation"]

    if st.session_state.pop("cv_reset", False):     # после создания карточек — снять «выбрать все»
        st.session_state.cv_select_all = False
    select_all = st.checkbox(f"Выбрать все ({len(cands)})", key="cv_select_all")
    df = pd.DataFrame([{
        "take": select_all, "word": c.word, "count": c.count, "in_vocab": c.in_vocab,
        "translation": typed.get(c.word, c.translation or ""), "example": c.example or "",
    } for c in cands])
    st.session_state.setdefault("cv_rev", 0)
    editor_key = (f"cv_editor_{video_id}_{mode}_{hide_stop}_{search}_{select_all}"
                  f"_{st.session_state.cv_rev}")
    st.session_state.cv_prev = {"key": editor_key, "words": [c.word for c in cands]}
    edited = st.data_editor(
        df, hide_index=True, width="stretch", height=380,
        key=editor_key,
        column_config={
            "take": st.column_config.CheckboxColumn("Взять", width="small"),
            "word": st.column_config.TextColumn("Слово", disabled=True),
            "count": st.column_config.NumberColumn("Раз в фильме", disabled=True, width="small"),
            "in_vocab": st.column_config.CheckboxColumn("В словаре", disabled=True, width="small"),
            "translation": st.column_config.TextColumn("Перевод"),
            "example": st.column_config.TextColumn("Пример", disabled=True, width="large"),
        },
    )
    picked = edited[edited["take"]]

    deck_options = [None] + [d.id for d in decks]
    deck_labels = {None: "➕ Новый набор"} | {d.id: f"🗂️ {d.name} ({d.word_count})" for d in decks}
    c1, c2 = st.columns(2)
    target = c1.selectbox("Куда добавить", deck_options, format_func=deck_labels.get, key="cv_target")
    name = c2.text_input("Название нового набора", value=by_id[video_id].title, key=f"cv_name_{video_id}",
                         disabled=target is not None)

    if st.button(f"🃏 Создать карточки ({len(picked)})", type="primary", disabled=picked.empty, key="cv_create"):
        items = [(r.word, r.translation) for r in picked.itertuples()]
        with db.session() as conn:
            res = repository.create_cards_from_video(conn, video_id, items, deck_id=target, deck_name=name)
        st.session_state.cv_rev += 1
        st.session_state.cv_typed = {}
        st.session_state.cv_prev = None
        st.session_state.cv_reset = True
        _flash(f"Готово: {res['words']} слов, в набор добавлено {res['added_to_deck']}. "
               "Их можно учить в разделе «Карточки».")
        st.rerun()


# ---------------- наборы ----------------

def _decks():
    with db.session() as conn:
        decks = repository.list_decks(conn)
        videos = {v.id: v.title for v in repository.list_videos(conn)}
    if not decks:
        st.info("Наборов пока нет — создайте первый в разделе «Создать из фильма».")
        return
    st.dataframe(pd.DataFrame([{
        "Набор": d.name, "Фильм": videos.get(d.video_id, "—"), "Слов": d.word_count,
        "К повторению": d.due_count, "Создан": d.created_at,
    } for d in decks]), hide_index=True, width="stretch")

    with st.form("delete_deck"):
        by_id = {d.id: d for d in decks}
        target = st.selectbox("Удалить набор", list(by_id), format_func=lambda i: by_id[i].name)
        st.caption("Слова останутся в словаре — удаляется только сам набор.")
        if st.form_submit_button("🗑️ Удалить"):
            with db.session() as conn:
                repository.delete_deck(conn, target)
            _flash(f"Набор «{by_id[target].name}» удалён.")
            st.rerun()


# ---------------- вкладка ----------------

def render(highlight_color: str):
    with db.session() as conn:
        entries = repository.list_vocabulary(conn)
        due = repository.due_count(conn)
    c1, c2, c3 = st.columns(3)
    c1.metric("Слов в словаре", len(entries))
    c2.metric("К повторению сейчас", due)
    c3.metric("Выучено", sum(e.status == "mastered" for e in entries))

    mode = st.radio("Режим", MODES, horizontal=True, key="lesson_mode", label_visibility="collapsed")
    if mode == MODES[0]:
        _flashcards(highlight_color)
    elif mode == MODES[1]:
        _quiz(highlight_color)
    elif mode == MODES[2]:
        _create_from_video()
    else:
        _decks()
