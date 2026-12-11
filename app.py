"""Streamlit UI. Вся логика и работа с БД — в пакете lang_analyser."""
import html
import sqlite3
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st
# test comment for git
from lang_analyser import bootstrap, config, db, repository
from lang_analyser.matching import annotate, known_word_stats
from lang_analyser.models import STATUSES
from lang_analyser.player import render_player
from lang_analyser.similarity import PhraseIndex
from lang_analyser.subtitles import parse_srt, parse_vocab_entries
from ui import lesson
from ui import study_plan as plan_tab
from ui import texts as texts_tab

st.set_page_config(page_title="Умные Субтитры", page_icon="🎬", layout="wide")


@st.cache_resource(show_spinner="Подготовка базы данных…")
def startup():
    """Один раз на процесс: схема БД, демо-данные, медиасервер."""
    seeded = bootstrap.init_storage()
    server = bootstrap.start_media_server()
    return {"seeded": seeded, "server_ok": server is not None}


state = startup()


def flash(message, kind="success"):
    st.session_state["_flash"] = (kind, message)


def show_flash():
    if "_flash" in st.session_state:
        kind, message = st.session_state.pop("_flash")
        getattr(st, kind)(message)


@st.cache_resource(show_spinner=False, max_entries=2)
def phrase_index(signature) -> PhraseIndex:
    """Индекс похожих фраз по всей библиотеке; пересобирается, когда меняются субтитры."""
    with db.session() as conn:
        return PhraseIndex(repository.all_phrases(conn))


def get_phrase_index() -> PhraseIndex:
    with db.session() as conn:
        return phrase_index(repository.subtitles_signature(conn))


def read_text(uploaded) -> str:
    return uploaded.getvalue().decode("utf-8-sig")


# ---------------- шапка и сайдбар ----------------

st.title("🎬 Испанские Субтитры с подсветкой слов")
st.caption(f"Данные хранятся в SQLite: `{repository.to_stored_path(config.DB_PATH)}`")
if not state["server_ok"]:
    st.caption(f"⚠️ Порт {config.MEDIA_PORT} уже занят — используется уже запущенный медиасервер.")

st.sidebar.header("⚙️ Настройки отображения")
highlight_color = st.sidebar.color_picker("Цвет знакомых слов:", "#2ECC71")
font_size = st.sidebar.slider("Размер шрифта субтитров (px):", 16, 40, 24)

show_flash()

TABS = ["▶️ Просмотр", "🎓 Урок", "🧭 План", "📄 Тексты", "📚 Библиотека", "📖 Словарь"]

# Переход «открыть фильм на этом моменте»: из урока (_goto) или по ссылке ?video=ID&t=SEC (из текстов)
qp_video, qp_time = st.query_params.get("video"), st.query_params.get("t")
if qp_video and qp_video.isdigit() and st.session_state.get("_qp_done") != (qp_video, qp_time):
    st.session_state["_qp_done"] = (qp_video, qp_time)
    st.session_state["_goto"] = {
        "tab": TABS[0], "video": int(qp_video),
        "t": float(qp_time) if qp_time and qp_time.replace(".", "", 1).isdigit() else None,
    }
goto = st.session_state.pop("_goto", None)
if goto:
    st.session_state["main_tab"] = goto["tab"]
    if goto.get("video") is not None:
        st.session_state["player_video"] = goto["video"]
    st.session_state["player_start"] = (goto.get("video"), goto.get("t"))

tab_player, tab_lesson, tab_plan, tab_texts, tab_library, tab_vocab = st.tabs(TABS, key="main_tab", on_change="rerun")

with tab_lesson:
    lesson.render(highlight_color)

with tab_plan:
    plan_tab.render(highlight_color)

with tab_texts:
    texts_tab.render(get_phrase_index(), highlight_color, font_size)


# ---------------- Просмотр ----------------

with tab_player:
    with db.session() as conn:
        videos = repository.list_videos(conn)

    if not videos:
        st.info("💡 Библиотека пуста — добавьте видео во вкладке «Библиотека».")
    else:
        by_id = {v.id: v for v in videos}
        if st.session_state.get("player_video") not in by_id:
            st.session_state.pop("player_video", None)
        video_id = st.selectbox(
            "Видео",
            list(by_id),
            format_func=lambda i: by_id[i].title + ("  · демо" if by_id[i].is_sample else ""),
            key="player_video",
        )
        video = by_id[video_id]
        video_path = repository.to_absolute_path(video.file_path)

        with db.session() as conn:
            subtitles = repository.get_subtitles(conn, video.id)
            vocab = repository.known_words(conn)

        if not video_path.exists():
            st.error(f"Файл видео не найден на диске: `{video_path}`")
        if not subtitles:
            st.warning("У этого видео нет субтитров — загрузите .srt во вкладке «Библиотека».")

        annotated = annotate(subtitles, vocab)
        index = get_phrase_index()
        similar = [index.similar(s.text, exclude_video=video.id) for s in subtitles]
        # стартовая секунда — только если перешли «на момент» именно в этот фильм
        start_video, start_time = st.session_state.get("player_start") or (None, None)
        st.iframe(
            render_player(bootstrap.video_url(video.id), annotated, highlight_color, font_size,
                          similar=similar, video_url_for=bootstrap.video_url,
                          start_time=start_time if start_video == video.id else None),
            height=700,  # видео слева, лента моментов справа; высота видео подстраивается под фрейм
        )

        stats = known_word_stats(annotated)
        c1, c2, c3 = st.columns(3)
        c1.metric("Фраз в субтитрах", len(annotated))
        c2.metric("Фраз со знакомыми словами", sum(1 for s in annotated if s.known_words))
        c3.metric("Знакомых слов из словаря", f"{len(stats)} / {len(vocab)}")
        st.caption(f"🔁 Фраз, похожих на фразы из других фильмов: {sum(1 for m in similar if m)}")

        with st.expander("🔎 Найти фразу во всех фильмах"):
            query = st.text_input("Фраза или слова", key="phrase_search",
                                  placeholder="например: ¿qué estamos haciendo aquí?")
            if query.strip():
                hits = index.similar(query, limit=15, min_score=0.25, min_shared=1)
                if not hits:
                    st.caption("Ничего похожего не нашлось.")
                for n, m in enumerate(hits):
                    p = m.phrase
                    text = "".join(
                        f"<b style='color:{highlight_color}'>{html.escape(t)}</b>" if shared else html.escape(t)
                        for t, shared in m.tokens
                    )
                    st.markdown(
                        f"«{text}»<br><span style='font-size:12px;opacity:.65'>🎬 {html.escape(p.video_title)}"
                        f" · {lesson.fmt_time(p.start)} · сходство {round(m.score * 100)}%</span>",
                        unsafe_allow_html=True,
                    )
                    lesson.clip_button(p.video_id, p.start, p.end, key=f"search_{n}_{p.video_id}_{p.start}")


# ---------------- Библиотека ----------------

with tab_library:
    with db.session() as conn:
        videos = repository.list_videos(conn)

    st.subheader("Видео в библиотеке")
    if videos:
        st.dataframe(
            pd.DataFrame([{
                "Название": v.title,
                "Фраз": v.subtitle_count,
                "Демо": v.is_sample,
                "Добавлено": v.created_at,
                "Файл": v.file_path,
            } for v in videos]),
            hide_index=True, width="stretch",
        )
    else:
        st.caption("Пока пусто.")

    st.subheader("➕ Добавить видео")
    with st.form("add_video", clear_on_submit=True):
        title = st.text_input("Название (необязательно — возьмём имя файла)")
        new_video = st.file_uploader("Видео", type=[e.lstrip(".") for e in config.VIDEO_EXTENSIONS])
        new_srt = st.file_uploader("Субтитры .srt (можно добавить позже)", type=["srt"])
        if st.form_submit_button("Сохранить в библиотеку", type="primary"):
            if new_video is None:
                st.error("Выберите файл видео.")
            else:
                subs = parse_srt(read_text(new_srt)) if new_srt else []
                if new_srt and not subs:
                    st.error("В .srt не найдено ни одной фразы — проверьте файл.")
                else:
                    ext = Path(new_video.name).suffix.lower()
                    dest = config.MEDIA_DIR / f"{uuid.uuid4().hex}{ext}"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(new_video.getbuffer())
                    with db.session() as conn:
                        vid = repository.add_video(conn, title.strip() or Path(new_video.name).stem, dest)
                        repository.replace_subtitles(conn, vid, subs)
                    flash(f"Видео добавлено ({len(subs)} фраз).")
                    st.rerun()

    if videos:
        by_id = {v.id: v for v in videos}

        st.subheader("📝 Заменить субтитры")
        with st.form("replace_subs", clear_on_submit=True):
            target = st.selectbox("Видео", list(by_id), format_func=lambda i: by_id[i].title, key="subs_target")
            srt = st.file_uploader("Новый .srt", type=["srt"], key="subs_file")
            if st.form_submit_button("Заменить"):
                subs = parse_srt(read_text(srt)) if srt else []
                if not subs:
                    st.error("Загрузите корректный .srt.")
                else:
                    with db.session() as conn:
                        repository.replace_subtitles(conn, target, subs)
                    flash(f"Субтитры обновлены: {len(subs)} фраз.")
                    st.rerun()

        st.subheader("🗑️ Удалить видео")
        with st.form("delete_video"):
            target = st.selectbox("Видео", list(by_id), format_func=lambda i: by_id[i].title, key="del_target")
            sure = st.checkbox("Да, удалить вместе с субтитрами")
            if st.form_submit_button("Удалить"):
                if not sure:
                    st.error("Поставьте галочку подтверждения.")
                else:
                    with db.session() as conn:
                        removed = repository.delete_video(conn, target)
                    # файлы демо-видео не трогаем; загруженные — удаляем из data/media
                    path = repository.to_absolute_path(removed.file_path)
                    if not removed.is_sample and path.resolve().parent == config.MEDIA_DIR.resolve():
                        path.unlink(missing_ok=True)
                    flash(f"Удалено: {removed.title}")
                    st.rerun()


# ---------------- Словарь ----------------

def _clean(value):
    return None if value is None or (isinstance(value, float) and pd.isna(value)) else value


with tab_vocab:
    with db.session() as conn:
        entries = repository.list_vocabulary(conn)

    c1, c2, c3 = st.columns(3)
    c1.metric("Всего слов", len(entries))
    c2.metric("Учу", sum(e.status == "learning" for e in entries))
    c3.metric("Выучено", sum(e.status == "mastered" for e in entries))

    st.caption("Редактируйте прямо в таблице: добавляйте строки внизу, удаляйте через чекбокс слева. "
               "Изменения применяются по кнопке «Сохранить».")

    df = pd.DataFrame(
        [{"id": e.id, "word": e.word, "translation": e.translation, "status": e.status,
          "box": e.box, "due_at": e.due_at, "added_at": e.added_at}
         for e in entries],
        columns=["id", "word", "translation", "status", "box", "due_at", "added_at"],
    )
    st.session_state.setdefault("vocab_editor_rev", 0)
    edited = st.data_editor(
        df,
        key=f"vocab_editor_{st.session_state.vocab_editor_rev}",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        column_config={
            "id": None,
            "word": st.column_config.TextColumn("Слово", required=True),
            "translation": st.column_config.TextColumn("Перевод"),
            "status": st.column_config.SelectboxColumn("Статус", options=list(STATUSES), default="learning",
                                                       required=True),
            "box": st.column_config.ProgressColumn("Уровень", min_value=0, max_value=5, format="%d / 5"),
            "due_at": st.column_config.TextColumn("Повторить (UTC)", disabled=True),
            "added_at": st.column_config.TextColumn("Добавлено", disabled=True),
        },
    )

    if st.button("💾 Сохранить словарь", type="primary"):
        rows = [{k: _clean(v) for k, v in r.items()} for r in edited.to_dict("records")]
        try:
            with db.session() as conn:
                res = repository.sync_vocabulary(conn, rows)
        except (sqlite3.IntegrityError, ValueError) as e:
            st.error(f"Не удалось сохранить: {e}. Возможно, слово встречается дважды.")
        else:
            st.session_state.vocab_editor_rev += 1
            flash(f"Словарь сохранён: +{res['added']}, изменено {res['updated']}, удалено {res['deleted']}.")
            st.rerun()

    st.subheader("📥 Импорт из .txt")
    st.caption("Формат строк: `palabra - перевод`. Уже существующие слова не дублируются.")
    with st.form("import_vocab", clear_on_submit=True):
        vocab_file = st.file_uploader("Файл словаря", type=["txt"])
        if st.form_submit_button("Импортировать") and vocab_file:
            with db.session() as conn:
                added = repository.import_words(conn, parse_vocab_entries(read_text(vocab_file)))
            st.session_state.vocab_editor_rev += 1
            flash(f"Импортировано новых слов: {added}.")
            st.rerun()
