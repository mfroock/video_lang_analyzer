
import pytest

from lang_analyser import db, repository
from lang_analyser.models import Subtitle
from lang_analyser.study_plan import (
    build_corpus, build_plan, clean_cues, fit_zipf_mandelbrot, item_weights, known_keys,
    model_types_for, positive_outliers, strip_noise, watch_order, words,
)


def subs(*lines):
    return [Subtitle(i, float(i), float(i) + 1, t) for i, t in enumerate(lines, start=1)]


def corpus_of(*videos, **kw):
    """videos: (id, [строки]); имена по умолчанию не исключаем, повторы не выкидываем."""
    kw.setdefault("exclude_names", False)
    kw.setdefault("drop_repeats", False)
    return build_corpus([(vid, f"v{vid}", subs(*lines)) for vid, lines in videos], **kw)


# ---------- шум ----------

@pytest.mark.parametrize("raw, expected", [
    ("<i>Hola</i> amigo", "Hola amigo"),
    ("{\\an8}Arriba", "Arriba"),
    ("[MÚSICA] Vamos", "Vamos"),
    ("(risas) ¡Qué bien!", "¡Qué bien!"),
    ("♪ la la la ♪ Basta", "Basta"),
    ("JINX: Vamos ya", "Vamos ya"),
    ("- VI: Corre. - JINX: Voy", "- Corre. - Voy"),
    ("Llegó a las 10:30 en punto", "Llegó a las en punto"),
    ("Vi: hola", "Vi: hola"),          # смешанный регистр — не метка
])
def test_strip_noise(raw, expected):
    assert strip_noise(raw) == expected


def test_words_skip_numbers_and_keep_apostrophes():
    assert words("Tengo 20 años y un R2D2 en 3D, pa'l cine") == ["Tengo", "años", "y", "un", "en", "pa'l", "cine"]


def test_clean_cues_drops_empty_and_consecutive_duplicates():
    cues = clean_cues(subs("[música]", "Hola", "<i>hola</i>", "adiós", "Hola"), drop_repeats=False)
    assert [c.text for c in cues] == ["Hola", "adiós", "Hola"]


def test_clean_cues_drops_whisper_repeats():
    lines = ["Suscríbete al canal", "uno", "Suscríbete al canal", "dos"] * 3
    assert [c.text for c in clean_cues(subs(*lines))] == ["uno", "dos"] * 3      # 6 повторов — мусор


# ---------- корпус ----------

def test_corpus_counts_per_video_and_total():
    c = corpus_of((1, ["la casa la casa", "perro"]), (2, ["la mesa"]))
    assert c.total_tokens == 7
    assert c.items["la"].total == 3 and c.items["la"].per_video == {1: 2, 2: 1}
    assert {v.video_id: v.tokens for v in c.videos} == {1: 5, 2: 2}


def test_corpus_skips_missing_and_empty():
    c = build_corpus([(1, "a", []), (2, "b", subs("[música]", "♪ ♪")), (3, "c", subs("hola"))])
    assert [v.video_id for v in c.videos] == [3]
    assert [(vid, why) for vid, _, why in c.skipped] == [(1, "нет субтитров"), (2, "в субтитрах нет слов")]


def test_names_excluded_by_default():
    lines = ["Hola, Jace.", "Mira a Jace ahora.", "hola"]
    excluded = build_corpus([(1, "v", subs(*lines))], drop_repeats=False)
    kept = build_corpus([(1, "v", subs(*lines))], exclude_names=False, drop_repeats=False)
    assert "jace" not in excluded.items and excluded.excluded_name_tokens == 2
    assert kept.items["jace"].is_name


def test_lemmatize_hook_keeps_surface_forms():
    lemma = {"sabía": "saber", "sabe": "saber"}.get
    c = corpus_of((1, ["sabía", "sabe algo"]), lemmatize=lambda w: lemma(w) or w)
    assert c.items["saber"].total == 2
    assert set(c.items["saber"].forms) == {"sabía", "sabe"}
    assert known_keys(["Sabe"], lambda w: lemma(w) or w) == {"sabe", "saber"}


# ---------- базовое покрытие и пороги ----------

def test_baseline_subtracts_known_words():
    c = corpus_of((1, ["a a a a b b c d e f"]))      # 10 токенов
    plan = build_plan(c, known={"a"}, targets=[50])
    assert plan.baseline == pytest.approx(0.4)
    assert all(i.key != "a" for i in plan.items)
    assert plan.items[0].key == "b"
    assert plan.tiers[0].new_words == 1 and plan.tiers[0].achieved == pytest.approx(60)


def test_tiers_counts_deltas_and_already_met():
    c = corpus_of((1, ["a a a a b b c d e f"]))
    plan = build_plan(c, known={"a"}, targets=[30, 80, 60, 100])
    by_t = {t.target: t for t in plan.tiers}
    assert [t.target for t in plan.tiers] == [30, 60, 80, 100]           # отсортированы
    assert (by_t[30].new_words, by_t[30].delta, by_t[30].achieved) == (0, 0, pytest.approx(40))
    assert (by_t[60].new_words, by_t[60].delta) == (1, 1)
    assert (by_t[80].new_words, by_t[80].delta) == (3, 2)
    assert (by_t[100].new_words, by_t[100].delta) == (5, 2)
    assert [i.tier for i in plan.items] == [60, 80, 80, 100, 100]


def test_unreachable_tier_with_min_count_and_budget():
    c = corpus_of((1, ["a a a a b b c d e f"]))
    plan = build_plan(c, known=set(), targets=[60, 95], min_count=2)   # однократные слова не берём
    assert plan.tiers[0].new_words == 2 and plan.tiers[0].reachable
    assert not plan.tiers[1].reachable and plan.tiers[1].new_words is None
    assert plan.max_coverage == pytest.approx(0.6)

    budget = build_plan(c, known=set(), targets=[90], max_words=3)
    assert not budget.tiers[0].reachable


def test_bad_targets_rejected():
    with pytest.raises(ValueError):
        build_plan(corpus_of((1, ["a"])), set(), targets=[120])


# ---------- корпусный vs сбалансированный режим ----------

def test_corpus_vs_balanced_weighting():
    long_film = (1, ["x " * 90 + "y " * 10])   # 100 токенов
    short_film = (2, ["z z z z z z z z w w"])   # 10 токенов
    c = corpus_of(long_film, short_film)

    wc = item_weights(c, "corpus")
    assert wc["x"] == pytest.approx(90 / 110) and wc["z"] == pytest.approx(8 / 110)
    wb = item_weights(c, "balanced")
    assert wb["x"] == pytest.approx(0.45) and wb["z"] == pytest.approx(0.4)
    assert sum(wb.values()) == pytest.approx(1.0)

    corpus_plan = build_plan(c, set(), targets=[85], mode="corpus")
    balanced_plan = build_plan(c, set(), targets=[85], mode="balanced")
    assert [i.key for i in corpus_plan.items[:2]] == ["x", "y"]
    assert [i.key for i in balanced_plan.items[:2]] == ["x", "z"]   # короткий фильм весит наравне
    assert corpus_plan.tiers[0].new_words == 2
    assert balanced_plan.tiers[0].new_words == 2
    assert balanced_plan.tiers[0].achieved == pytest.approx(85)


def test_spread_reported():
    c = corpus_of((1, ["hola uno"]), (2, ["hola dos"]), (3, ["tres"]))
    hola = next(i for i in build_plan(c, set()).items if i.key == "hola")
    assert (hola.count, hola.videos) == (2, 2)
    assert hola.examples and hola.examples[0][1] == "hola uno"


# ---------- порядок просмотра ----------

def test_watch_order_picks_fewest_new_words_and_carries_learning():
    c = corpus_of(
        (1, ["a b c d e f g h i j"]),       # всё новое: нужно 9 слов для 90%
        (2, ["k k k k k k k k k l"]),       # 1 слово
        (3, ["k k k k k m m m m n"]),       # после «k» нужно ещё 1 (m)
    )
    steps = watch_order(c, known=set(), target=90)
    assert [s.video_id for s in steps] == [2, 3, 1]
    assert [s.new_words for s in steps] == [1, 1, 9]
    assert steps[1].start_coverage == pytest.approx(0.5)     # «k» уже выучено во 2-м видео
    assert steps[-1].cumulative_new == 11
    assert all(s.coverage_after >= 0.9 for s in steps)


def test_watch_order_tie_breaks_by_start_coverage_and_handles_unreachable():
    c = corpus_of((1, ["a b"]), (2, ["c d"]), (3, ["a e"]))
    steps = watch_order(c, known={"a"}, target=100)
    # 1 и 3 требуют по одному слову при равном стартовом покрытии — берём исходный порядок; 2 требует двух
    assert [(s.video_id, s.new_words) for s in steps] == [(1, 1), (3, 1), (2, 2)]
    assert watch_order(c, known={"a", "b", "c", "d"}, target=100)[0].start_coverage == 1.0
    blocked = watch_order(c, known=set(), target=100, allowed={"a", "b", "c", "d"})
    assert blocked[-1].video_id == 3 and blocked[-1].new_words is None


# ---------- Зипф–Мандельброт ----------

@pytest.mark.parametrize("s, q", [(1.0, 0.0), (1.1, 2.7), (0.9, 10.0)])
def test_zipf_mandelbrot_recovers_synthetic_params(s, q):
    C = 50000.0
    freqs = [C / (r + q) ** s for r in range(1, 3001)]
    fit = fit_zipf_mandelbrot(freqs)
    assert fit.s == pytest.approx(s, rel=1e-3)
    assert fit.q == pytest.approx(q, abs=1e-2)
    assert fit.C == pytest.approx(C, rel=1e-2)
    assert fit.r2 == pytest.approx(1.0, abs=1e-6)
    assert fit.delta_r2 >= -1e-12
    if q > 1:
        assert fit.delta_r2 > 0.001                  # Мандельброт явно лучше чистого Зипфа


def test_zipf_fit_rejects_tiny_input_and_flags_outliers():
    assert fit_zipf_mandelbrot([5, 3]) is None
    ranked = [(f"w{r}", round(10000 / (r + 2) ** 1.05)) for r in range(1, 400)]
    ranked[0] = ("piltover", ranked[0][1] * 6)         # коронное слово сериала резко выше кривой
    fit = fit_zipf_mandelbrot([f for _, f in ranked])
    assert positive_outliers(ranked, fit, min_ratio=2)[0].key == "piltover"


def test_model_types_forecast_is_monotonic():
    fit = fit_zipf_mandelbrot([10000 / (r + 2) ** 1.1 for r in range(1, 2001)])
    n80, n95 = model_types_for(fit, 0.8), model_types_for(fit, 0.95)
    assert 0 < n80 < n95
    assert model_types_for(fit, 0) == 0


# ---------- словарь: отметить как известные ----------

def test_mark_known_persists_without_duplicates(tmp_path):
    path = tmp_path / "t.db"
    with db.session(path) as conn:
        db.init_db(conn)
        repository.add_word(conn, "casa", "дом")
        added = repository.mark_known(conn, ["Casa", "perro", "perro ", ""], status="mastered")
        entries = {e.word: e for e in repository.list_vocabulary(conn)}
    assert added == 1
    assert entries["perro"].status == "mastered"
    assert entries["casa"].status == "learning" and entries["casa"].translation == "дом"


# ---------- испанская нормализация в корпусе ----------

def test_spanish_lemmas_merge_forms_in_corpus_but_not_names():
    pytest.importorskip("simplemma")
    from lang_analyser.spanish import lemmatize
    c = build_corpus([(1, "v", subs("Yo no sabía nada.", "¿Sabes qué?", "Ya lo sé, Jace.",
                                     "Dámelo, Jace.", "Te lo doy."))],
                     exclude_names=False, drop_repeats=False, lemmatize=lemmatize)
    assert c.items["saber"].total == 3
    assert set(c.items["saber"].forms) == {"sabía", "sabes", "sé"}
    assert c.items["dar"].total == 2 and set(c.items["dar"].forms) == {"dámelo", "doy"}
    assert c.items["jace"].is_name and "jacer" not in c.items     # имя не лемматизируется
    assert {"lo", "te", "qué", "no"} <= set(c.items)                # служебные слова раздельно

    plan = build_plan(c, known_keys(["saber", "Dar"], lemmatize), targets=[100])
    assert "saber" not in {i.key for i in plan.items} and "dar" not in {i.key for i in plan.items}
    assert any(i.key == "jace" and i.is_name for i in plan.items)


def test_known_keys_keep_multiword_entries_whole():
    assert known_keys(["darse cuenta", "Casa"], str.upper) == {"darse cuenta", "casa", "CASA"}


def test_sidecar_parsed_once_until_file_changes(tmp_path, monkeypatch):
    from lang_analyser import study_plan, subtitles
    srt = tmp_path / "ep1.es.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHola amigo\n", encoding="utf-8")
    calls = []
    real = subtitles.parse_srt
    monkeypatch.setattr(subtitles, "parse_srt", lambda t: calls.append(1) or real(t))
    study_plan._SIDECAR_CACHE.clear()

    assert [s.text for s in study_plan.read_sidecar(srt)] == ["Hola amigo"]
    study_plan.read_sidecar(srt)
    assert len(calls) == 1                                          # из кэша

    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nAdiós, amigos míos\n", encoding="utf-8")
    assert [s.text for s in study_plan.read_sidecar(srt)] == ["Adiós, amigos míos"]
    assert len(calls) == 2                                          # размер/mtime изменились
    assert study_plan.read_sidecar(tmp_path / "missing.srt") == []


def test_marked_known_words_leave_the_plan():
    """«Знаю» сохраняет в словарь ключ плана — после пересчёта слово должно пропасть из списка,
    включая имена (они не лемматизируются)."""
    pytest.importorskip("simplemma")
    from lang_analyser.spanish import lemmatize
    c = build_corpus([(1, "v", subs("¿Te dejas ver, Lola?", "Las chicas hablan con Lola.", "Hola"))],
                     exclude_names=False, drop_repeats=False, lemmatize=lemmatize)
    first = build_plan(c, set(), targets=[100])
    saved = [i.key for i in first.items]                     # как будто отметили всё
    again = build_plan(c, known_keys(saved, lemmatize), targets=[100])
    assert again.items == [] and again.baseline == pytest.approx(1.0)


def test_name_flag_only_from_name_tokens():
    # «Sal» — имя; lemma «sal» у формы «sal» (глагол) не должна делать слово именем и наоборот
    c = corpus_of((1, ["Hola, Sal.", "Dime, Sal."]), (2, ["sale de aquí"]),
                  lemmatize=lambda w: {"sale": "salir"}.get(w, w))
    assert c.items["sal"].is_name and not c.items["salir"].is_name


def test_sidecar_cp1252_is_decoded(tmp_path):
    from lang_analyser import study_plan
    srt = tmp_path / "ep.srt"
    srt.write_bytes("1\n00:00:01,000 --> 00:00:02,000\n¿Qué pasó, mamá?\n".encode("cp1252"))
    assert [s.text for s in study_plan.read_sidecar(srt)] == ["¿Qué pasó, mamá?"]


# ---------- квиз по выбранным словам ----------

def test_find_examples_matches_forms_with_timings():
    from lang_analyser.study_plan import find_examples
    src = [(1, "A", subs("Yo no sé nada.", "Ella sabía todo.", "Otra cosa.")),
           (2, "B", subs("¿Sabía usted?"))]
    ex = find_examples(src, {"saber": ["sé", "sabía"], "cosa": ["cosa"]})
    assert {e.form for e in ex["saber"]} == {"sé", "sabía"}
    assert all(e.end > e.start for e in ex["saber"])
    assert ex["cosa"][0].text == "Otra cosa." and ex["cosa"][0].video_id == 1
    assert len(find_examples(src, {"saber": ["sé", "sabía"]}, per_key=1)["saber"]) == 1


def test_build_plan_quiz_blanks_the_form_and_uses_translations():
    from lang_analyser.lessons import BLANK
    from lang_analyser.study_plan import CueExample, build_plan_quiz
    examples = {
        "saber": [CueExample(1, 1.0, 2.0, "Yo no sé nada.", "sé")],
        "casa": [CueExample(1, 3.0, 4.0, "Mi casa es grande.", "casa")],
        "perro": [],
    }
    ids = {"saber": 1, "casa": 2, "perro": 3}
    qs = build_plan_quiz(["saber", "casa", "perro"], examples, {}, ids,
                         distractor_forms=["gato", "mesa", "rojo", "agua"], seed=1)
    assert {q.word for q in qs} == {"saber", "casa"}             # без фразы и перевода — без вопроса
    q = next(q for q in qs if q.word == "saber")
    assert q.kind == "cloze" and q.answer == "sé" and BLANK in q.context and "sé" in q.options
    assert len(set(q.options)) == 4 and q.word_id == 1

    tr = {"perro": "собака", "a": "1", "b": "2", "c": "3"}
    qs = build_plan_quiz(["perro"], examples, tr, ids, seed=1)
    assert qs[0].kind == "translate" and qs[0].answer == "собака"


def test_build_plan_quiz_cards_mode_asks_translation_with_film_line():
    from lang_analyser.study_plan import CueExample, build_plan_quiz
    examples = {"casa": [CueExample(7, 3.0, 4.0, "Mi casa es grande.", "casa")], "perro": []}
    tr = {"casa": "дом", "perro": "собака", "a": "1", "b": "2", "c": "3"}
    qs = build_plan_quiz(["casa", "perro", "gato"], examples, tr, {"casa": 1, "perro": 2, "gato": 3},
                         seed=1, cards=True)
    assert {q.word for q in qs} == {"casa", "perro"}             # без перевода — без карточки
    assert all(q.kind == "translate" for q in qs)
    casa = next(q for q in qs if q.word == "casa")
    assert casa.context == "Mi casa es grande." and casa.example["video_id"] == 7 and "дом" in casa.options
    assert next(q for q in qs if q.word == "perro").context is None


def test_plan_deck_name_is_stable_for_a_video_set():
    from lang_analyser.study_plan import plan_deck_name
    assert plan_deck_name(["B", "A"]) == plan_deck_name(["A", "B"]) == "🧭 План: A, B"
    assert plan_deck_name(list("ABCDE")).endswith("и ещё 2")


def test_set_deck_words_replaces_contents(tmp_path):
    with db.session(tmp_path / "t.db") as conn:
        db.init_db(conn)
        deck = repository.create_deck(conn, "d")
        a, b, c = (repository.ensure_word(conn, w) for w in ("a", "b", "c"))
        repository.set_deck_words(conn, deck, [a, b])
        repository.set_deck_words(conn, deck, [b, c])
        assert repository.deck_words(conn, deck) == ["b", "c"]
        assert len(repository.list_vocabulary(conn)) == 3       # слова из словаря не удаляются
