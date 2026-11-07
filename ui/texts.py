"""Вкладка «Тексты»: испанские тексты с подсветкой слов и фраз, которые звучат в фильмах."""
from pathlib import Path

import streamlit as st

from lang_analyser import bootstrap, db, repository
from lang_analyser.player import render_text_reader
from lang_analyser.similarity import PhraseIndex
from lang_analyser.texts import analyze_text


def _flash(message, kind="success"):
    st.session_state["_flash"] = (kind, message)


def _app_url() -> str:
    """Адрес приложения для ссылок «открыть в плеере» (без query-параметров)."""
    try:
        url = st.context.url or ""
    except Exception:
        url = ""
    return (url.split("?", 1)[0] or "http://localhost:8501/").rstrip("/") + "/"


def render(index: PhraseIndex, highlight_color: str, font_size: int):
    with db.session() as conn:
        texts = repository.list_texts(conn)
        vocab = repository.known_words(conn)

    left, right = st.columns([3, 1])
    with right:
        with st.popover("➕ Добавить текст", width="stretch"):
            with st.form("add_text", clear_on_submit=True, border=False):
                title = st.text_input("Название", placeholder="необязательно")
                body = st.text_area("Текст на испанском", height=200)
                upload = st.file_uploader("…или файл .txt", type=["txt"])
                if st.form_submit_button("Сохранить", type="primary"):
                    if upload is not None:
                        body = upload.getvalue().decode("utf-8-sig")
                        title = title or Path(upload.name).stem
                    if not body.strip():
                        st.error("Пустой текст.")
                    else:
                        with db.session() as conn:
                            new_id = repository.add_text(conn, title, body)
                        st.session_state["text_select"] = new_id
                        _flash("Текст добавлен.")
                        st.rerun()

    if not texts:
        left.info("Текстов пока нет — добавьте первый кнопкой справа.")
        return

    by_id = {t.id: t for t in texts}
    if st.session_state.get("text_select") not in by_id:
        st.session_state.pop("text_select", None)
    with left:
        text_id = st.selectbox("Текст", list(by_id), key="text_select",
                               format_func=lambda i: by_id[i].title + ("  · демо" if by_id[i].is_sample else ""))
    text = by_id[text_id]

    c1, c2 = st.columns([3, 1])
    highlight_all = c1.toggle("Подсвечивать все слова, которые звучат в фильмах (не только из словаря)",
                              value=False, key="text_all")
    if c2.button("🗑️ Удалить текст", key=f"text_del_{text.id}", width="stretch"):
        with db.session() as conn:
            repository.delete_text(conn, text.id)
        _flash(f"Текст «{text.title}» удалён.")
        st.rerun()

    analysis = analyze_text(text.body, index, vocab, highlight_all=highlight_all)
    m1, m2, m3 = st.columns(3)
    m1.metric("Слов из словаря в тексте", analysis.known_in_text)
    m2.metric("Подсвеченных слов из фильмов", analysis.words_in_films)
    m3.metric("Предложений, похожих на фразы из фильмов", analysis.sentences_with_similar)

    st.iframe(
        render_text_reader(analysis, highlight_color, max(font_size - 4, 15), bootstrap.video_url, _app_url()),
        height=620,
    )
