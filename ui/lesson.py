"""Вкладка «Урок»: карточки, квиз, создание карточек из фильма, наборы."""
import html
import math
import random

import pandas as pd
import streamlit as st

from lang_analyser import bootstrap, db, lessons, repository, spanish
from lang_analyser.matching import tokenize

MODES = ["🎬 Перед просмотром", "🃏 Карточки", "✍️ Написать слово", "❓ Квиз",
         "➕ Создать из фильма", "🗂️ Наборы"]
WATCH_TAB = "▶️ Просмотр"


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
            st.session_state.quiz = new_quiz_state(questions)

    quiz = st.session_state.get("quiz")
    if not quiz:
        st.caption("Два типа вопросов: перевод слова и пропущенное слово во фразе из фильма. "
                   "Ответы тоже двигают интервалы повторения.")
        return

    quiz_session("quiz", color)


def new_quiz_state(questions):
    return {"questions": questions, "pos": 0, "score": 0, "answered": None, "mistakes": []}


def new_words_note(s: lessons.NewWordsStatus):
    """Строка «новых сегодня N из M» с причиной, если новые слова придержаны."""
    if not (s.started or s.waiting or s.left):
        return
    text = f"🆕 Новых слов сегодня: **{s.started} из {s.limit}**"
    if s.limit < lessons.NEW_PER_DAY:
        text += f" (обычно {lessons.NEW_PER_DAY})"
    if s.reason:
        text += f" — {s.reason}"
    if s.waiting:
        text += f" · в очереди ждут: {s.waiting}"
    (st.warning if s.limit == 0 and s.waiting else st.caption)(text)


def _reading(text: str, tag: str = "div") -> str:
    """Чтение испанского текста русскими буквами — серым, в квадратных скобках."""
    return f'<{tag} style="color:#808495;font-size:0.85em">[{html.escape(spanish.to_cyrillic(text))}]</{tag}>'


def quiz_session(state_key: str, color: str) -> bool:
    """Рисует текущий вопрос квиза из session_state[state_key] или итог. True — квиз окончен."""
    quiz = st.session_state[state_key]
    qs, pos = quiz["questions"], quiz["pos"]
    if pos >= len(qs):
        st.success(f"Результат: **{quiz['score']} из {len(qs)}**")
        if quiz["mistakes"]:
            st.markdown("**Стоит повторить:**")
            for q in quiz["mistakes"]:
                st.markdown(f"- **{html.escape(q.word)}** — {html.escape(q.answer)}")
        return True

    q = qs[pos]
    st.progress(pos / len(qs), text=f"Вопрос {pos + 1} из {len(qs)} · верно {quiz['score']}")
    with st.container(border=True):
        w = html.escape(q.word)
        st.markdown("#### " + html.escape(q.prompt).replace(f"«{w}»", f"«{w}» {_reading(q.word, 'span')}"),
                    unsafe_allow_html=True)
        if q.context:
            ctx = html.escape(q.context).replace(lessons.BLANK, f'<b style="color:{color}">{lessons.BLANK}</b>')
            st.markdown(f'<div style="font-size:20px;padding:6px 0 10px">«{ctx}»</div>', unsafe_allow_html=True)
            if lessons.BLANK not in q.context:              # в фразе с пропуском чтение подсказало бы ответ
                st.markdown(_reading(q.context), unsafe_allow_html=True)

        choice = st.radio("Ответ", q.options, index=None, key=f"{state_key}_choice_{id(qs)}_{pos}",
                          disabled=quiz["answered"] is not None, label_visibility="collapsed")

        if quiz["answered"] is None:
            if st.button("Проверить", type="primary", disabled=choice is None, key=f"{state_key}_check_{pos}"):
                correct = choice == q.answer
                quiz["answered"] = choice
                quiz["score"] += int(correct)
                if not correct:
                    quiz["mistakes"].append(q)
                with db.session() as conn:
                    repository.apply_review(conn, q.word_id, "good" if correct else "again")
                st.rerun()
            return False

        if quiz["answered"] == q.answer:
            st.success("Верно! ✅")
        else:
            st.error(f"Неверно. Правильный ответ: **{q.answer}**")
        if q.kind == "cloze" and q.answer.lower() != q.word:
            st.caption(f"«{q.answer}» — форма слова **{q.word}**")
        if q.example:
            st.markdown(f"«{_highlight(q.example['text'], q.answer.lower() if q.kind == 'cloze' else q.word, color)}»", unsafe_allow_html=True)
            st.markdown(_reading(q.example["text"]), unsafe_allow_html=True)
            clip_button(q.example["video_id"], q.example["start"], q.example["end"], key=f"{state_key}_{pos}")
        if st.button("Дальше →", type="primary", key=f"{state_key}_next_{pos}"):
            quiz["pos"] += 1
            quiz["answered"] = None
            st.rerun()
    return False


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


# ---------------- написать слово (ввод с допуском опечаток) ----------------

VERDICT_GRADE = {"exact": "good", "accent": "good", "typo": "good", "wrong": "again"}


def _typing_queue(conn, deck_id=None, due_only=False, word_ids=None):
    """Карточки, по которым можно задать вопрос: есть перевод или фраза из фильма."""
    cards = ([repository.get_word(conn, i) for i in word_ids] if word_ids is not None
             else repository.deck_cards(conn, deck_id, due_only=due_only))
    cards = [c for c in cards if c]
    examples = repository.examples_for(conn, [c.id for c in cards])
    return [c.id for c in cards if c.translation or examples.get(c.id)]


def _new_typing_state(queue):
    return {"queue": queue, "pos": 0, "verdict": None, "given": "", "hints": 0,
            "stats": {"correct": 0, "wrong": 0}}


def _typing_session(state_key: str, color: str) -> bool:
    """Рисует текущую карточку. Возвращает True, когда раунд закончен."""
    ts = st.session_state[state_key]
    queue, pos = ts["queue"], ts["pos"]
    if pos >= len(queue):
        return True

    with db.session() as conn:
        card = repository.get_word(conn, queue[pos])
        examples = repository.examples_for(conn, [card.id]).get(card.id, []) if card else []
        other_words = repository.known_words(conn) - ({card.word} if card else set())
    if card is None:
        ts["pos"] += 1
        st.rerun()

    st.progress(pos / len(queue), text=f"Слово {pos + 1} из {len(queue)} · "
                                        f"верно {ts['stats']['correct']}, ошибок {ts['stats']['wrong']}")
    ex = examples[0] if examples else None
    cloze = lessons.make_cloze(ex.text, card.word) if ex else None

    with st.container(border=True):
        if card.translation:
            st.markdown(_card_html(html.escape(card.translation), "Напишите по-испански"), unsafe_allow_html=True)
        else:
            st.markdown(_card_html("_____", "Какое слово пропущено во фразе?"), unsafe_allow_html=True)
        if cloze:
            ctx = html.escape(cloze).replace(lessons.BLANK, f'<b style="color:{color}">{lessons.BLANK}</b>')
            st.markdown(
                f'<div style="text-align:center;font-size:18px">«{ctx}»</div>'
                f'<div style="text-align:center;font-size:12px;opacity:.6">🎬 {html.escape(ex.video_title)} · '
                f'{fmt_time(ex.start)}</div>', unsafe_allow_html=True)
        if ts["hints"]:
            st.markdown(f'<div style="text-align:center;font:20px monospace;letter-spacing:2px;padding-top:8px">'
                        f'{html.escape(lessons.hint(card.word, ts["hints"]))}</div>', unsafe_allow_html=True)

        if ts["verdict"] is None:
            with st.form(f"{state_key}_form_{pos}", border=False):
                given = st.text_input("Ваш ответ", key=f"{state_key}_in_{pos}", placeholder="слово по-испански…",
                                      label_visibility="collapsed")
                checked = st.form_submit_button("Проверить (Enter)", type="primary", width="stretch")
            c1, c2 = st.columns(2)
            if c1.button("💡 Подсказка: ещё буква", key=f"{state_key}_hint_{pos}", width="stretch"):
                ts["hints"] = min(ts["hints"] + 1, len(card.word))
                st.rerun()
            give_up = c2.button("🤷 Не знаю", key=f"{state_key}_skip_{pos}", width="stretch")
            if (checked and given.strip()) or give_up:
                verdict = "wrong" if give_up else lessons.check_answer(given, card.word, other_words)
                grade = VERDICT_GRADE[verdict]
                if grade == "good" and ts["hints"]:
                    grade = "hard"          # с подсказкой — засчитываем, но интервал короче
                with db.session() as conn:
                    repository.apply_review(conn, card.id, grade)
                ts["verdict"], ts["given"] = verdict, given.strip()
                ts["stats"]["correct" if lessons.is_correct(verdict) else "wrong"] += 1
                if verdict == "wrong":
                    queue.append(card.id)   # ещё раз в конце раунда
                st.rerun()
            return False

        word = html.escape(card.word)
        given = html.escape(ts["given"])
        verdict = ts["verdict"]
        if verdict == "exact":
            st.success("Верно! ✅")
        elif verdict == "accent":
            st.success(f"Верно ✅ — только обратите внимание на ударение: **{word}**")
        elif verdict == "typo":
            st.success(f"Засчитано ✅ — но с опечаткой. Правильно: **{word}** (вы написали «{given}»)")
        else:
            st.error(f"Правильный ответ: **{word}**" + (f" (вы написали «{given}»)" if given else ""))
        if card.translation:
            st.caption(f"{card.word} — {card.translation}")
        if ex:
            _example_block(ex, card.word, color)
            clip_button(ex.video_id, ex.start, ex.end, key=f"{state_key}_{card.id}_{pos}")
        if st.button("Дальше →", type="primary", key=f"{state_key}_next_{pos}"):
            ts.update(pos=pos + 1, verdict=None, given="", hints=0)
            st.rerun()
    return False


def _typing(color):
    deck_id = _deck_select("ty_deck")
    due_only = st.toggle("Только те, что пора повторить", value=False, key="ty_due")
    c1, c2 = st.columns([1, 4])
    if c1.button("▶️ Начать", type="primary", key="ty_start"):
        with db.session() as conn:
            queue = _typing_queue(conn, deck_id, due_only)
        if not queue:
            st.info("Нет подходящих слов: нужен перевод или фраза из фильма.")
            st.session_state.pop("ty", None)
        else:
            random.shuffle(queue)
            st.session_state.ty = _new_typing_state(queue)

    if "ty" not in st.session_state:
        st.caption("Видите перевод (и фразу из фильма с пропуском) — пишете слово по-испански. "
                   "Ошибки в ударениях и 1–2 опечатки засчитываются, но правильное написание покажем.")
        return
    if c2.button("⏹ Закончить", key="ty_stop"):
        st.session_state.pop("ty")
        st.rerun()
    if _typing_session("ty", color):
        s = st.session_state.ty["stats"]
        st.success(f"Раунд окончен! Верно: {s['correct']}, ошибок: {s['wrong']}")


# ---------------- перед просмотром ----------------

def _intro_deck_name(title: str) -> str:
    return f"🎬 Перед просмотром: {title}"


def _intro(color):
    intro = st.session_state.get("intro")
    if intro is None:
        _intro_setup()
        return

    with db.session() as conn:
        video = repository.get_video(conn, intro["video_id"])
    st.markdown(f"#### 🎬 Вводный урок · {html.escape(video.title if video else '')}")
    if st.button("✖ Выйти из урока", key="intro_exit"):
        st.session_state.pop("intro")
        st.session_state.pop("intro_ty", None)
        st.rerun()

    if intro["step"] == "meet":
        _intro_meet(intro, color)
    elif intro["step"] == "drill":
        if _typing_session("intro_ty", color):
            intro["step"] = "done"
            st.rerun()
    else:
        s = st.session_state.get("intro_ty", {}).get("stats", {"correct": 0, "wrong": 0})
        st.success(f"Готово! Слов: {len(intro['words'])}, в тренировке верно {s['correct']}, ошибок {s['wrong']}. "
                   "Во время просмотра эти слова будут подсвечены — ловите их на слух 👂")
        if st.button("▶️ Смотреть фильм", type="primary", key="intro_watch"):
            st.session_state["_goto"] = {"tab": WATCH_TAB, "video": intro["video_id"]}
            st.session_state.pop("intro")
            st.session_state.pop("intro_ty", None)
            st.rerun()


def _intro_setup():
    with db.session() as conn:
        videos = [v for v in repository.list_videos(conn) if v.subtitle_count]
        vocab = {e.word: e for e in repository.list_vocabulary(conn)}
    if not videos:
        st.info("Нужно видео с субтитрами — добавьте его во вкладке «Библиотека».")
        return
    st.caption("Перед просмотром выучите самые частые слова фильма, которых вы ещё не знаете, — "
               "тогда в фильме вы их уже услышите и узнаете.")
    by_id = {v.id: v for v in videos}
    video_id = st.selectbox("Фильм", list(by_id), format_func=lambda i: by_id[i].title, key="intro_video")
    c1, c2 = st.columns(2)
    n = c1.slider("Сколько слов", 5, 30, 12, key="intro_n")
    include_learning = c2.toggle("Включить слова, которые я уже учу", value=True, key="intro_learning")

    with db.session() as conn:
        subtitles = repository.get_subtitles(conn, video_id)
    words = lessons.intro_words(subtitles, vocab, limit=n, include_learning=include_learning)
    if not words:
        st.success("В этом фильме нет частых незнакомых слов — можно смотреть 🎉")
        return

    st.caption("Проверьте список: снимите галочку с лишних слов и впишите переводы новым словам "
               "(можно пропустить — на карточке будет фраза из фильма).")
    df = pd.DataFrame([{
        "take": True, "word": w.word, "count": w.count,
        "status": "🆕 новое" if w.status == "new" else "📘 учу", "translation": w.translation or "",
    } for w in words])
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key=f"intro_editor_{video_id}_{n}_{include_learning}",
        column_config={
            "take": st.column_config.CheckboxColumn("Учить", width="small"),
            "word": st.column_config.TextColumn("Слово", disabled=True),
            "count": st.column_config.NumberColumn("Раз в фильме", disabled=True, width="small"),
            "status": st.column_config.TextColumn("Статус", disabled=True, width="small"),
            "translation": st.column_config.TextColumn("Перевод"),
        },
    )
    picked = edited[edited["take"]]
    if st.button(f"🎓 Начать вводный урок ({len(picked)} слов)", type="primary", disabled=picked.empty,
                 key="intro_start"):
        title = by_id[video_id].title
        items = [(r.word, r.translation) for r in picked.itertuples()]
        with db.session() as conn:
            existing = [d for d in repository.list_decks(conn) if d.name == _intro_deck_name(title)]
            res = repository.create_cards_from_video(
                conn, video_id, items,
                deck_id=existing[0].id if existing else None, deck_name=_intro_deck_name(title),
            )
            word_ids = [repository.ensure_word(conn, w) for w, _ in items]
        st.session_state.intro = {"video_id": video_id, "deck_id": res["deck_id"], "words": word_ids,
                                  "step": "meet", "pos": 0}
        st.rerun()


def _intro_meet(intro, color):
    words, pos = intro["words"], intro["pos"]
    if pos >= len(words):
        st.info("Знакомство окончено. Теперь короткая тренировка: напишите каждое слово по-испански.")
        c1, c2 = st.columns(2)
        if c1.button("✍️ К тренировке", type="primary", key="intro_to_drill", width="stretch"):
            with db.session() as conn:
                queue = _typing_queue(conn, word_ids=words)
            st.session_state.intro_ty = _new_typing_state(queue)
            intro["step"] = "drill" if queue else "done"
            st.rerun()
        if c2.button("Пропустить и смотреть", key="intro_skip_drill", width="stretch"):
            intro["step"] = "done"
            st.rerun()
        return

    with db.session() as conn:
        card = repository.get_word(conn, words[pos])
        examples = [e for e in repository.examples_for(conn, [card.id], per_word=10).get(card.id, [])
                    if e.video_id == intro["video_id"]][:3]
    st.progress(pos / len(words), text=f"Знакомство: слово {pos + 1} из {len(words)}")
    with st.container(border=True):
        st.markdown(_card_html(html.escape(card.word),
                               html.escape(card.translation) if card.translation else "<i>перевод не указан</i>"),
                    unsafe_allow_html=True)
        if not card.translation:
            c1, c2 = st.columns([3, 1])
            tr = c1.text_input("Перевод", key=f"intro_tr_{card.id}", label_visibility="collapsed",
                               placeholder="впишите перевод…")
            if c2.button("Сохранить", key=f"intro_tr_save_{card.id}") and tr.strip():
                with db.session() as conn:
                    repository.set_translation(conn, card.id, tr)
                st.rerun()
        st.caption("Так это звучит в фильме:")
        for i, ex in enumerate(examples):
            _example_block(ex, card.word, color)
            clip_button(ex.video_id, ex.start, ex.end, key=f"intro_{card.id}_{i}")

        c1, c2 = st.columns(2)
        if c1.button("✅ Уже знаю", key=f"intro_know_{pos}", width="stretch"):
            with db.session() as conn:
                repository.apply_review(conn, card.id, "good")
            intro["words"] = words[:pos] + words[pos + 1:]   # в тренировку не берём
            st.rerun()
        if c2.button("Запомнил, дальше →", type="primary", key=f"intro_next_{pos}", width="stretch"):
            intro["pos"] += 1
            st.rerun()


# ---------------- вкладка ----------------

def render(highlight_color: str):
    with db.session() as conn:
        entries = repository.list_vocabulary(conn)
        due = repository.due_count(conn)
        new = repository.new_words_status(conn)
    c1, c2, c3 = st.columns(3)
    c1.metric("Слов в словаре", len(entries))
    c2.metric("К повторению сейчас", due)
    c3.metric("Выучено", sum(e.status == "mastered" for e in entries))
    new_words_note(new)

    mode = st.radio("Режим", MODES, horizontal=True, key="lesson_mode", label_visibility="collapsed")
    {
        MODES[0]: lambda: _intro(highlight_color),
        MODES[1]: lambda: _flashcards(highlight_color),
        MODES[2]: lambda: _typing(highlight_color),
        MODES[3]: lambda: _quiz(highlight_color),
        MODES[4]: _create_from_video,
        MODES[5]: _decks,
    }[mode]()
