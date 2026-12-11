"""Вкладка «План»: какие слова выучить перед просмотром нескольких видео и в каком порядке смотреть.

Вся математика — в lang_analyser.study_plan; здесь только выбор видео, кнопка и отрисовка.
Тяжёлая часть (разбор субтитров, корпус, подгонка Зипфа–Мандельброта) выполняется только по
кнопке «Построить план» и хранится в session_state; режим, пороги и фильтры пересчитываются
мгновенно из сохранённого корпуса.
"""
import math
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from lang_analyser import config, db, repository, translate
from lang_analyser import spanish
from lang_analyser import study_plan as sp
from lang_analyser.models import STATUSES
from ui import lesson

_word_picker = components.declare_component(
    "word_picker", path=str(Path(__file__).parent / "components" / "word_picker"))

KEY = "sp_result"
CHECK_MODES = {"quiz": "🎯 Квиз: пропуск во фразе / перевод", "cards": "🃏 Карточки: выбрать перевод"}
MODE_LABELS = {"corpus": "По всем токенам набора", "balanced": "Поровну на каждое видео"}
SOURCE_LABELS = {"db": "✅ субтитры в БД", "sidecar": "📄 файл .srt рядом с видео", "none": "⚠️ нет субтитров"}


def _flash(message, kind="success"):
    st.session_state["_flash"] = (kind, message)


def _fmt_duration(sec: float) -> str:
    if not sec:
        return "—"
    h, m = divmod(int(sec) // 60, 60)
    return f"{h} ч {m:02d} мин" if h else f"{m} мин"


def _pct(x) -> str:
    return "—" if x is None else f"{x:.1f}%"


# ---------------- выбор видео ----------------

def _select_all(ids):
    st.session_state["sp_videos"] = list(ids)


def _clear():
    st.session_state["sp_videos"] = []


def _selection(infos):
    usable = {i.video_id: i for i in infos if i.source != "none"}
    if st.session_state.get("sp_videos") is not None:   # видео могли удалить
        st.session_state["sp_videos"] = [v for v in st.session_state["sp_videos"] if v in usable]

    c1, c2, c3 = st.columns([6, 1, 1], vertical_alignment="bottom")
    chosen = c1.multiselect("Видео для плана", list(usable), key="sp_videos",
                            format_func=lambda i: usable[i].title, placeholder="Выберите серии / фильмы")
    c2.button("Все", on_click=_select_all, args=(list(usable),), width="stretch")
    c3.button("Очистить", on_click=_clear, width="stretch")

    with st.expander(f"Библиотека: {len(infos)} видео, с субтитрами — {len(usable)}"):
        st.dataframe(pd.DataFrame([{
            "Выбрано": i.video_id in chosen,
            "Видео": i.title,
            "Субтитры": SOURCE_LABELS[i.source],
            "Фраз": i.cues or None,
            "Длительность": _fmt_duration(i.duration),
            "Файл видео": "есть" if i.video_file_exists else "не найден (для плана не нужен)",
        } for i in infos]), hide_index=True, width="stretch")

    picked = [usable[i] for i in chosen]
    if picked:
        st.caption(f"Выбрано: {len(picked)} · фраз в БД: {sum(i.cues for i in picked)} · "
                   f"≈ {_fmt_duration(sum(i.duration for i in picked))} по субтитрам")
    return picked


# ---------------- построение ----------------

def _normalizer(use_lemmas):
    return spanish.lemmatize if use_lemmas else None


def _build(picked, exclude_names, use_lemmas):
    with st.spinner("Разбираю субтитры и считаю частоты…"):
        with db.session() as conn:
            sources = sp.load_sources(conn, picked)
        corpus = sp.build_corpus(sources, exclude_names=exclude_names, lemmatize=_normalizer(use_lemmas))
        ranked = corpus.frequencies()
        fit = sp.fit_zipf_mandelbrot([f for _, f in ranked])
    st.session_state[KEY] = {
        "ids": tuple(i.video_id for i in picked),
        "exclude_names": exclude_names,
        "use_lemmas": use_lemmas,
        "corpus": corpus,
        "ranked": ranked,
        "fit": fit,
    }


# ---------------- отрисовка ----------------

def _coverage_chart(plan, tiers):
    curve = pd.DataFrame(plan.curve, columns=["words", "coverage"])
    line = alt.Chart(curve).mark_line().encode(
        x=alt.X("words:Q", title="Новых слов выучено"),
        y=alt.Y("coverage:Q", title="Покрытие, %", scale=alt.Scale(domain=[max(0, curve.coverage.min() - 5), 100])),
        tooltip=[alt.Tooltip("words:Q", title="слов"), alt.Tooltip("coverage:Q", title="%", format=".1f")],
    )
    reached = pd.DataFrame([{"words": t.new_words, "coverage": t.achieved, "label": f"{t.target:g}%"}
                            for t in tiers if t.reachable])
    layers = [line]
    goals = pd.DataFrame([{"target": t.target} for t in tiers])
    layers.append(alt.Chart(goals).mark_rule(strokeDash=[4, 4], opacity=.4).encode(y="target:Q"))
    if not reached.empty:
        layers.append(alt.Chart(reached).mark_point(filled=True, size=70, color="#e4572e").encode(
            x="words:Q", y="coverage:Q", tooltip=["label", "words", alt.Tooltip("coverage:Q", format=".1f")]))
        layers.append(alt.Chart(reached).mark_text(dy=-12, color="#e4572e").encode(
            x="words:Q", y="coverage:Q", text="label"))
    return alt.layer(*layers).properties(height=320)


def _zipf_chart(ranked, fit, max_points=400):
    n = len(ranked)
    idx = sorted({min(n, max(1, round(math.exp(math.log(n) * i / (max_points - 1))))) for i in range(max_points)})
    rows = []
    for r in idx:
        key, f = ranked[r - 1]
        rows.append({"rank": r, "freq": f, "series": "Наблюдаемая частота", "word": key})
        rows.append({"rank": r, "freq": fit.predict(r), "series": f"Ципф–Мандельброт (s={fit.s:.2f}, q={fit.q:.2f})", "word": ""})
        rows.append({"rank": r, "freq": fit.predict_zipf(r), "series": f"Ципф, q=0 (s={fit.s_zipf:.2f})", "word": ""})
    df = pd.DataFrame(rows)
    log_x = alt.X("rank:Q", scale=alt.Scale(type="log"), title="Ранг (log)")
    log_y = alt.Y("freq:Q", scale=alt.Scale(type="log"), title="Частота (log)")
    pts = alt.Chart(df[df.series == "Наблюдаемая частота"]).mark_circle(size=18, opacity=.6).encode(
        x=log_x, y=log_y, color=alt.Color("series:N", title=None), tooltip=["rank", "word", "freq"])
    lines = alt.Chart(df[df.series != "Наблюдаемая частота"]).mark_line().encode(
        x=log_x, y=log_y, color=alt.Color("series:N", title=None),
        strokeDash=alt.StrokeDash("series:N", legend=None))
    return (pts + lines).properties(height=340).configure_legend(orient="bottom")


def _results(res, translations):
    corpus, ranked, fit = res["corpus"], res["ranked"], res["fit"]
    titles = {v.video_id: v.title for v in corpus.videos}

    for vid, title, why in corpus.skipped:
        st.warning(f"Пропущено «{title}»: {why}.")
    if not corpus.videos:
        st.error("Ни в одном выбранном видео не нашлось слов для анализа.")
        return

    if res.get("use_lemmas"):
        unit = ("Слово = лемма: формы сводятся к словарной (*sabía, sé* → *saber*; *dámelo* → *dar*; "
                "*cállate* → *callar*), в списке видны реальные формы.")
        if spanish.BACKEND == "none":
            unit = "⚠️ simplemma не установлен — формы не сворачиваются (*sabía* и *saber* — разные слова)."
    else:
        unit = "Слово = форма в нижнем регистре: *sabía* и *saber* — разные слова."
    st.info(
        "**Метрика — покрытие известными лексическими токенами**: доля слов в субтитрах, которые есть "
        "в вашем словаре. Это не «понимание фильма»: идиомы, скорость речи, многозначность, грамматику "
        f"и контекст она не учитывает. {unit} Устойчивые выражения (*darse cuenta, tener que*) "
        "не считаются отдельно: знание *dar* и *cuenta* не означает знания *darse cuenta*. Числа не считаются"
        + (", вероятные имена персонажей исключены." if res["exclude_names"] else
           "; вероятные имена помечены 👤."),
        icon="ℹ️",
    )

    c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
    raw_targets = c1.text_input("Пороги покрытия, %", "80, 85, 90, 95", key="sp_targets")
    mode = c2.radio("Как считать покрытие", sp.MODES, format_func=MODE_LABELS.get, key="sp_mode",
                    horizontal=True, help="«Поровну» — среднее покрытие по видео: длинный фильм не перевешивает короткие серии.")
    min_count = c3.number_input("Мин. вхождений", 1, 50, 1, key="sp_min_count",
                                help="Слова реже этого в план не берём — высокие пороги могут стать недостижимыми.")
    watch_target = c4.number_input("Цель для порядка, %", 50.0, 100.0, 90.0, 1.0, key="sp_watch_target")
    try:
        targets = sp.parse_targets(raw_targets)
    except ValueError as e:
        st.error(f"Пороги: {e}")
        return

    in_vocab = sp.known_keys(translations, _normalizer(res.get("use_lemmas")))
    from_zero = st.toggle("Полный список с нуля (не учитывать мой словарь)", value=True, key="sp_from_zero",
                          help="Пороги и список считаются так, будто вы не знаете ни одного слова: "
                               "видны все слова, нужные для 80%, 85%… Слова из словаря помечены ✓.")
    known = set() if from_zero else in_vocab
    plan = sp.build_plan(corpus, known, targets, mode=mode, min_count=min_count)

    # 1. базовое покрытие
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Покрытие сейчас", _pct(sp.coverage(sp.item_weights(corpus, mode), in_vocab) * 100),
              help="По вашему словарю — даже в режиме «с нуля».")
    m2.metric("Потолок (если выучить все кандидаты)", _pct(plan.max_coverage * 100))
    m3.metric("Токенов / разных слов", f"{plan.total_tokens:,} / {len(corpus.items):,}".replace(",", " "))
    m4.metric("Из них уже знакомых слов", sum(1 for k in corpus.items if k in in_vocab))
    if corpus.excluded_name_tokens:
        st.caption(f"Исключено токенов-имён: {corpus.excluded_name_tokens} "
                   f"({', '.join(sorted(corpus.names)[:12])}{'…' if len(corpus.names) > 12 else ''}).")

    # 2. пороги
    st.subheader("🎯 Сколько слов выучить")
    prev = None
    rows = []
    for t in plan.tiers:
        rows.append({
            "Цель": f"{t.target:g}%",
            "Новых слов": t.new_words if t.reachable else "недостижимо",
            "Прирост": (f"{prev:g}% → {t.target:g}%: +{t.delta}" if prev is not None else f"+{t.delta}")
                       if t.reachable else "—",
            "Достигнуто": _pct(t.achieved),
        })
        if t.reachable:
            prev = t.target
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if any(not t.reachable for t in plan.tiers):
        st.caption(f"«Недостижимо» — даже все {len(plan.items)} кандидатов (с учётом «мин. вхождений») "
                   f"дают только {_pct(plan.max_coverage * 100)}.")

    st.session_state["sp_pool"] = {
        "ids": res["ids"],
        "titles": [v.title for v in corpus.videos],
        "tiers": [t.target for t in plan.tiers if t.reachable],
        "items": [{"key": it.key, "count": it.count, "videos": it.videos, "tier": it.tier,
                   "tr": translations.get(it.key) or "", "forms": list(it.forms), "known": it.key in in_vocab,
                   "cat": st.session_state.get("sp_cats", {}).get(it.key, "")}
                  for it in plan.items],
    }
    if st.button("🎯 Выбрать слова и учить", type="primary", disabled=not plan.items, key="sp_learn_top",
                 help="Перетащите нужные слова в список — и сразу квиз по ним."):
        _picker_dialog()

    # 3. кривая
    st.altair_chart(_coverage_chart(plan, plan.tiers), width="stretch")

    # 4. Ципф–Мандельброт
    st.subheader("📉 Форма словаря: Ципф–Мандельброт")
    if fit is None:
        st.caption("Слишком мало разных слов для подгонки модели.")
    else:
        z1, z2, z3, z4 = st.columns(4)
        z1.metric("s (наклон)", f"{fit.s:.3f}")
        z2.metric("q (сдвиг)", f"{fit.q:.2f}")
        z3.metric("R² (log)", f"{fit.r2:.4f}", delta=f"{fit.delta_r2:+.4f} к Ципфу (q=0)", delta_color="off")
        z4.metric("C", f"{fit.C:,.0f}".replace(",", " "))
        st.altair_chart(_zipf_chart(ranked, fit), width="stretch")
        st.caption(
            "⚠️ Модель описывает **форму** кривой и «цену хвоста». Список слов ниже выбирает не она, "
            "а жадный алгоритм по реальным частотам. Прогноз модели — для корпусного покрытия и в "
            "предположении, что вы знаете самые частые слова; ваш словарь может быть устроен иначе."
        )
        corpus_base = sp.coverage(sp.item_weights(corpus, "corpus"), known)
        fc = []
        for t in targets:
            extra = sp.tail_forecast(fit, corpus_base, t / 100) if t / 100 > corpus_base else 0
            rank = sp.model_types_for(fit, t / 100)
            fc.append({"Цель": f"{t:g}%",
                       "Модель: ещё слов от текущего покрытия": "за пределами прогноза" if extra is None else extra,
                       "Слов на +1 п.п. в этой зоне": "—" if rank is None else f"{sp.words_per_point(fit, rank):,.0f}"})
        st.dataframe(pd.DataFrame(fc), hide_index=True, width="stretch")
        outliers = sp.positive_outliers(ranked, fit)
        if outliers:
            st.markdown("**Слова заметно частее, чем предсказывает модель** — обычно жаргон сериала, "
                        "коронные фразы, имена:")
            st.dataframe(pd.DataFrame([{
                "Слово": o.key, "Ранг": o.rank, "Встречается": o.observed,
                "По модели": round(o.predicted, 1), "Во сколько раз чаще": round(o.ratio, 1),
                "Знакомо": "✓" if o.key in in_vocab else "",
            } for o in outliers]), hide_index=True, width="stretch")

    # 5. порядок просмотра
    st.subheader("🎬 В каком порядке смотреть")
    allowed = {i.key for i in plan.items} | known
    order = sp.watch_order(corpus, known, target=watch_target, allowed=allowed)
    st.caption(f"Каждый шаг — видео, которому нужно меньше всего *новых* слов, чтобы покрытие дошло до "
               f"{watch_target:g}%; выученные слова переходят к следующим видео.")
    st.dataframe(pd.DataFrame([{
        "#": s.position, "Видео": s.title,
        "Покрытие на старте": _pct(s.start_coverage * 100),
        "Новых слов": s.new_words if s.new_words is not None else f"недостижимо (+{len(s.words)})",
        "Всего выучено": s.cumulative_new,
        "Покрытие после": _pct(s.coverage_after * 100),
        "Слова": ", ".join(s.words[:12]) + ("…" if len(s.words) > 12 else ""),
    } for s in order]), hide_index=True, width="stretch")

    # 6. список слов
    _study_list(plan, targets, titles, translations, in_vocab)


def _study_list(plan, targets, titles, translations, in_vocab=frozenset()):
    st.subheader("📝 Что учить")
    reachable = [t for t in plan.tiers if t.reachable and t.new_words]
    options = [t.target for t in reachable] + ["all"]
    if not plan.items:
        st.success("Все слова этих видео уже в словаре 🎉")
        return
    tier = st.selectbox("Показать слова до порога", options, key="sp_tier",
                        format_func=lambda t: "все кандидаты" if t == "all" else
                        f"{t:g}% ({next(x.new_words for x in reachable if x.target == t)} слов)")
    limit = len(plan.items) if tier == "all" else next(x.new_words for x in reachable if x.target == tier)
    items = plan.items[:limit]

    n_videos = plan.n_videos
    mark_all = st.checkbox(f"Отметить все ({len(items)})", key="sp_mark_all",
                           help="Отметить все слова списка — например, чтобы добавить их в словарь одной кнопкой.")
    df = pd.DataFrame([{
        "Знаю": mark_all,
        "#": it.rank,
        "Слово": it.key,
        "В словаре": "✓" if it.key in in_vocab else "",
        "Имя?": "👤" if it.is_name else "",
        "Порог": f"{it.tier:g}%" if it.tier is not None else "",
        "Раз": it.count,
        "Видео": f"{it.videos}/{n_videos}",
        "Покрытие после": round(it.coverage_after * 100, 2),
        "Формы": ", ".join(it.forms) if len(it.forms) > 1 else "",
        "Пример": " ⏐ ".join(f"{text} [{titles.get(vid, vid)}]" for vid, text in it.examples),
    } for it in items])
    if not any(it.is_name for it in items):
        df = df.drop(columns="Имя?")
    if not any(it.key in in_vocab for it in items):
        df = df.drop(columns="В словаре")
    edited = st.data_editor(
        df, key=f"sp_list_{st.session_state.get('sp_list_rev', 0)}_{tier}_{mark_all}", hide_index=True, width="stretch",
        disabled=[c for c in df.columns if c != "Знаю"],
        column_config={"Знаю": st.column_config.CheckboxColumn("✓", help="Отметить как уже известное"),
                       "Покрытие после": st.column_config.NumberColumn(format="%.2f%%"),
                       "Пример": st.column_config.TextColumn(width="large")},
    )

    a, b = st.columns([3, 1], vertical_alignment="bottom")
    status = b.selectbox("Статус", STATUSES, index=1, key="sp_status",
                         format_func={"learning": "учу", "mastered": "выучено"}.get)
    picked = edited.loc[edited["Знаю"], "Слово"].tolist()
    if a.button(f"✓ Добавить отмеченные в словарь ({len(picked)})", disabled=not picked, type="primary"):
        with db.session() as conn:
            added = repository.mark_known(conn, picked, status=status)
        st.session_state["sp_list_rev"] = st.session_state.get("sp_list_rev", 0) + 1
        st.session_state.pop("sp_mark_all", None)
        _flash(f"Добавлено в словарь: {added}. План пересчитан с учётом новых слов.")
        st.rerun()

    name = "study_plan" + ("" if tier == "all" else f"_{tier:g}")
    d1, d2, d3 = st.columns(3)
    d1.download_button("⬇️ Словарь .txt (для импорта)", sp.to_dictionary_txt(items, translations),
                       f"{name}.txt", "text/plain", width="stretch",
                       help="Формат вкладки «Словарь»: `palabra - перевод`")
    d2.download_button("⬇️ CSV", sp.to_delimited(items, titles, ","), f"{name}.csv", "text/csv", width="stretch")
    d3.download_button("⬇️ TSV", sp.to_delimited(items, titles, "\t"), f"{name}.tsv",
                       "text/tab-separated-values", width="stretch")


# ---------------- выбрать слова → квиз ----------------

def _plan_deck(conn, pool):
    name = sp.plan_deck_name(pool["titles"])
    existing = [d for d in repository.list_decks(conn) if d.name == name]
    if existing:
        return existing[0].id, name
    ids = pool["ids"]
    return repository.create_deck(conn, name, ids[0] if len(ids) == 1 else None), name


def _examples(conn, pool, keys):
    by_key = {it["key"]: it for it in pool["items"]}
    infos = [i for i in sp.discover(conn) if i.video_id in pool["ids"]]
    return sp.find_examples(sp.load_sources(conn, infos), {k: by_key[k]["forms"] for k in keys})


def _start_quiz(keys, save=True, mode="quiz") -> bool:
    """Слова -> в словарь (статус «учу») с фразами из фильмов, в отдельный набор плана; собирает квиз.
    mode: quiz — пропуск во фразе / перевод, cards — карточки «выбери перевод»."""
    pool = st.session_state["sp_pool"]
    by_key = {it["key"]: it for it in pool["items"]}
    keys = [k for k in dict.fromkeys(keys) if k in by_key]
    with db.session() as conn:
        examples = _examples(conn, pool, keys)
        word_ids = {k: repository.ensure_word(conn, k) for k in keys}
        for k in keys:
            for ex in examples[k]:
                repository.add_example(conn, word_ids[k], ex.video_id, ex.start, ex.end, ex.text)
        deck_name = st.session_state.get("sp_quiz_meta", {}).get("deck", "")
        if save:
            deck_id, deck_name = _plan_deck(conn, pool)
            repository.set_deck_words(conn, deck_id, word_ids.values())
        translations = {e.word: e.translation for e in repository.list_vocabulary(conn) if e.translation}
    if save:
        st.session_state.setdefault("sp_chosen", {})[pool["ids"]] = keys
    distractors = [it["forms"][0] for it in pool["items"][:400] if it["forms"]]
    questions = sp.build_plan_quiz(keys, examples, translations, word_ids, distractors, cards=mode == "cards")
    if not questions:
        _flash("Не из чего собрать вопросы: для выбранных слов нет " +
               ("переводов (нажмите «🤖 Перевести»)." if mode == "cards" else "фраз в субтитрах и переводов."),
               "warning")
        return False
    st.session_state["sp_quiz"] = lesson.new_quiz_state(questions)
    st.session_state["sp_quiz_meta"] = {"keys": keys, "deck": deck_name, "mode": mode,
                                        "skipped": [k for k in keys if k not in {q.word for q in questions}]}
    return True


def _auto_translate(keys):
    """Переводит выбранные слова без перевода через Qwen с контекстом из субтитров; свои переводы не трогает."""
    pool = st.session_state["sp_pool"]
    keys = [k for k in keys if k in {it["key"] for it in pool["items"]}]
    with db.session() as conn:
        have = {e.word for e in repository.list_vocabulary(conn) if e.translation}
        todo = [k for k in keys if k not in have]
        examples = _examples(conn, pool, todo) if todo else {}
    if not todo:
        st.session_state["sp_tr_msg"] = ("info", "У всех выбранных слов уже есть перевод.")
        return
    try:
        with st.spinner(f"{config.OLLAMA_MODEL} переводит {len(todo)} слов…"):
            got = translate.translate_words({k: [e.text for e in examples[k]] for k in todo})
    except translate.TranslateError as e:
        st.session_state["sp_tr_msg"] = ("error", str(e))
        return
    with db.session() as conn:
        for k, tr in got.items():
            repository.ensure_word(conn, k, tr)
    for it in pool["items"]:
        it["tr"] = got.get(it["key"], it["tr"])
    st.session_state.setdefault("sp_chosen", {})[pool["ids"]] = list(keys)
    st.session_state["sp_pick_rev"] = st.session_state.get("sp_pick_rev", 0) + 1   # перерисовать список с переводами
    missed = [k for k in todo if k not in got]
    st.session_state["sp_tr_msg"] = ("success", f"Переведено: {len(got)} из {len(todo)}." +
                                     (f" Без ответа модели: {', '.join(missed)}." if missed else ""))


CATEGORIZE_BATCH = 300


def _categorize(chosen):
    """Раскладывает слова по смысловым категориям через Qwen: выбранные + следующие по частоте без категории.
    shortcut: категории живут только в сессии, не в БД — сохранять, если понадобятся между запусками."""
    pool = st.session_state["sp_pool"]
    cats = st.session_state.setdefault("sp_cats", {})
    by_key = {it["key"]: it for it in pool["items"]}
    todo = [k for k in dict.fromkeys(list(chosen) + [it["key"] for it in pool["items"]])
            if k in by_key and k not in cats][:CATEGORIZE_BATCH]
    if not todo:
        st.session_state["sp_tr_msg"] = ("info", "Все слова плана уже разложены по категориям.")
        return
    try:
        with st.spinner(f"{config.OLLAMA_MODEL} группирует {len(todo)} слов по смыслу…"):
            got = translate.categorize_words({k: by_key[k]["tr"] for k in todo})
    except translate.TranslateError as e:
        st.session_state["sp_tr_msg"] = ("error", str(e))
        return
    cats.update(got)
    for it in pool["items"]:
        it["cat"] = cats.get(it["key"], "")
    st.session_state.setdefault("sp_chosen", {})[pool["ids"]] = list(chosen)
    st.session_state["sp_pick_rev"] = st.session_state.get("sp_pick_rev", 0) + 1
    left = sum(1 for it in pool["items"] if it["key"] not in cats)
    st.session_state["sp_tr_msg"] = ("success", f"Разложено по {len(set(got.values()))} категориям: {len(got)} слов." +
                                     (f" Ещё без категории: {left} — нажмите снова." if left else ""))


@st.dialog("🎯 Слова для изучения", width="large")
def _picker_dialog():
    pool = st.session_state["sp_pool"]
    keys = {it["key"] for it in pool["items"]}
    initial = st.session_state.get("sp_chosen", {}).get(pool["ids"])
    if initial is None:
        with db.session() as conn:
            name = sp.plan_deck_name(pool["titles"])
            deck = next((d for d in repository.list_decks(conn) if d.name == name), None)
            initial = repository.deck_words(conn, deck.id) if deck else []
    initial = [k for k in initial if k in keys]

    rev = st.session_state.setdefault("sp_pick_rev", 0)
    value = _word_picker(pool=pool["items"], chosen=initial, tiers=pool["tiers"], version=rev,
                         key=f"sp_picker_{rev}", default=None)
    chosen = initial if value is None else value
    if msg := st.session_state.pop("sp_tr_msg", None):
        getattr(st, msg[0])(msg[1])
    with db.session() as conn:
        status = repository.new_words_status(conn)
        fresh = repository.count_new(conn, chosen) if chosen else 0
    if fresh and status.left < fresh:
        why = status.reason or f"дневной лимит {status.limit} новых слов уже набран"
        st.warning(f"Среди выбранных {fresh} новых слов, а сегодня стоит начать не больше {status.left}: {why}. "
                   "Начать всё равно можно — но лучше сначала повторить то, что уже учите (вкладка «Урок»).")
    t1, t2, t3 = st.columns([3, 2, 2], vertical_alignment="center")
    mode = t1.radio("Как проверять", list(CHECK_MODES), format_func=CHECK_MODES.get, horizontal=True,
                    key="sp_check_mode")
    if t2.button(f"🤖 Перевести ({config.OLLAMA_MODEL})", disabled=not chosen, width="stretch",
                 help="Слова без перевода переведёт локальная модель Qwen (Ollama) по фразам из субтитров."):
        _auto_translate(chosen)
        st.rerun(scope="fragment")
    if t3.button("🗂 По смыслу", width="stretch",
                 help=f"Qwen разложит слова плана по темам (до {CATEGORIZE_BATCH} за раз: сначала выбранные, "
                      "потом самые частые). Слева слова сгруппируются, клик по заголовку — вся группа в «Учить»."):
        _categorize(chosen)
        st.rerun(scope="fragment")
    st.caption(f"Список сохраняется как набор «{sp.plan_deck_name(pool['titles'])}» — его же можно учить "
               "во вкладке «Урок» (карточки, «Написать слово»). Слова попадут в словарь со статусом «учу».")
    c1, c2 = st.columns(2)
    if c1.button(f"🚀 Начать ({len(chosen)})", type="primary", disabled=not chosen, width="stretch"):
        st.session_state["sp_pick_rev"] = rev + 1
        _start_quiz(chosen, mode=mode)
        st.rerun()
    if c2.button("💾 Только сохранить", disabled=not chosen, width="stretch"):
        st.session_state["sp_pick_rev"] = rev + 1
        _start_quiz(chosen)
        st.session_state.pop("sp_quiz", None)
        _flash(f"Список сохранён: {len(chosen)} слов.")
        st.rerun()


def _quiz_screen(color):
    meta = st.session_state["sp_quiz_meta"]
    mode = meta.get("mode", "quiz")
    st.markdown(f"#### {CHECK_MODES[mode].split(':')[0]} · {meta['deck']} · слов: {len(meta['keys'])}")
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("✏️ Изменить список", width="stretch", key="sp_q_edit"):
        _picker_dialog()
    if c2.button("⬅ К плану", width="stretch", key="sp_q_back"):
        st.session_state.pop("sp_quiz")
        st.rerun()
    if meta["skipped"]:
        why = "нет перевода" if mode == "cards" else "нет фразы и перевода"
        st.caption(f"Без вопроса ({why}): {', '.join(meta['skipped'])}")

    if lesson.quiz_session("sp_quiz", color):
        mistakes = sorted({q.word for q in st.session_state["sp_quiz"]["mistakes"]})
        b1, b2, _ = st.columns([1, 1, 3])
        if b1.button("🔁 Ещё раз", type="primary", width="stretch", key="sp_q_again"):
            _start_quiz(meta["keys"], save=False, mode=mode)
            st.rerun()
        if mistakes and b2.button(f"🎯 Только ошибки ({len(mistakes)})", width="stretch", key="sp_q_mist"):
            keys = meta["keys"]
            if _start_quiz(mistakes, save=False, mode=mode):
                st.session_state["sp_quiz_meta"]["keys"] = keys   # «Ещё раз» — снова по всему списку
            st.rerun()


# ---------------- вкладка ----------------

def render(color: str = "#ff4b4b"):
    if st.session_state.get("sp_quiz") is not None and st.session_state.get("sp_pool"):
        _quiz_screen(color)
        return
    st.caption("Выберите несколько видео (сезон, курс, список «посмотреть») — получите минимальный список "
               "слов для нужного покрытия и порядок просмотра.")
    with db.session() as conn:
        infos = sp.discover(conn)
        translations = {e.word: e.translation for e in repository.list_vocabulary(conn)}

    if not infos:
        st.info("Библиотека пуста — добавьте видео во вкладке «Библиотека».")
        return

    picked = _selection(infos)
    c1, c2 = st.columns([1, 3], vertical_alignment="center")
    exclude_names = c2.toggle("Исключить вероятные имена персонажей (иначе — пометить 👤)", value=True,
                              key="sp_exclude_names")
    use_lemmas = c2.toggle("Объединять формы слова (sabía, sé → saber)", value=True, key="sp_lemmas",
                           disabled=spanish.BACKEND == "none",
                           help="Лемматизация испанского через simplemma с поправками для субтитров.")
    use_lemmas = use_lemmas and spanish.BACKEND != "none"
    if c1.button("🧭 Построить план", type="primary", disabled=not picked, width="stretch"):
        _build(picked, exclude_names, use_lemmas)

    res = st.session_state.get(KEY)
    if res is None:
        st.caption("Выбор видео не запускает расчёт — нажмите «Построить план».")
        return
    if (res["ids"] != tuple(i.video_id for i in picked) or res["exclude_names"] != exclude_names
            or res.get("use_lemmas") != use_lemmas):
        st.caption("⚠️ Выбор или настройки изменились — показан план для прежнего набора. "
                   "Нажмите «Построить план», чтобы пересчитать.")
    _results(res, translations)
