"""Нормализация испанского для плана изучения (lang_analyser.spanish)."""
import pytest

from lang_analyser import spanish
from lang_analyser.spanish import lemmatize, split_enclitics

needs_simplemma = pytest.mark.skipif(spanish.simplemma is None, reason="simplemma не установлен")


@needs_simplemma
@pytest.mark.parametrize("word, lemma", [
    # спряжение и нерегулярные глаголы
    ("sabía", "saber"), ("sabe", "saber"), ("sé", "saber"), ("fue", "ser"), ("era", "ser"),
    ("voy", "ir"), ("iban", "ir"), ("tienes", "tener"), ("tuve", "tener"), ("hizo", "hacer"),
    ("está", "estar"), ("estás", "estar"),
    # род и число
    ("casas", "casa"), ("niños", "niño"), ("veces", "vez"), ("luces", "luz"), ("vieja", "viejo"),
    ("amigas", "amigo"), ("amiga", "amigo"),
    # апокопы
    ("buenas", "bueno"), ("buen", "bueno"), ("gran", "grande"),
    # регистр
    ("Sabía", "saber"),
])
def test_inflections_fold_to_lemma(word, lemma):
    assert lemmatize(word) == lemma


@needs_simplemma
@pytest.mark.parametrize("word", ["mes", "bus", "tos", "lunes", "crisis", "dios", "adiós",
                                  "pelo", "sala", "calle", "perla", "vela", "clase", "base", "frase",
                                  "charla"])
def test_short_and_lookalike_words_not_mangled(word):
    assert lemmatize(word) == word


@needs_simplemma
@pytest.mark.parametrize("word, lemma", [
    ("dámelo", "dar"), ("decírselo", "decir"), ("haciéndolo", "hacer"), ("dárselas", "dar"),
    ("mírame", "mirar"), ("escúchame", "escuchar"), ("dígame", "decir"),
    ("cuéntame", "contar"), ("vuélvete", "volver"), ("pídele", "pedir"),
    ("dime", "decir"), ("dale", "dar"), ("hazlo", "hacer"), ("ponte", "poner"), ("dinos", "decir"),
    ("hablarle", "hablar"), ("verte", "ver"),
])
def test_enclitics_split_off(word, lemma):
    assert lemmatize(word) == lemma


@needs_simplemma
@pytest.mark.parametrize("word, lemma", [
    ("cállate", "callar"), ("callarse", "callar"), ("irse", "ir"), ("vámonos", "ir"), ("vete", "ir"),
    ("quédate", "quedar"), ("levantarse", "levantar"), ("poniéndose", "poner"),
])
def test_reflexive_verbs_fold_to_base_infinitive(word, lemma):
    assert lemmatize(word) == lemma


@pytest.mark.parametrize("word", ["sí", "si", "él", "el", "tú", "tu", "qué", "que", "me", "lo", "la",
                                  "se", "les", "nos", "ellos", "esta", "al", "del", "mí", "mi"])
def test_function_words_stay_distinct(word):
    # simplemma свёл бы sí/lo/se/ellos -> él, me/nos -> yo
    assert lemmatize(word) == word


def test_colloquial_contractions_and_apostrophes():
    assert lemmatize("pa'l") == "para" and lemmatize("pa") == "para"
    assert lemmatize("it’s") == "it's"          # чужие слова с апострофом не режем на «s»
    assert lemmatize("") == ""


def test_split_enclitics_reports_clitics_and_rejects_nouns():
    assert split_enclitics("dámelo") == ("dar", ("me", "lo"))
    assert split_enclitics("decírselo") == ("decir", ("se", "lo"))
    for noun in ["pelo", "sala", "calle", "vela", "dios", "perla"]:
        assert split_enclitics(noun) is None


def test_fallback_without_simplemma(monkeypatch):
    """Без словаря: формы не сворачиваются, но надёжные энклитики (ударение) отделяются."""
    monkeypatch.setattr(spanish, "simplemma", None)
    spanish.lemmatize.cache_clear()
    try:
        assert lemmatize("sabía") == "sabía"
        assert lemmatize("Casas") == "casas"
        assert lemmatize("dámelo") == "dar"
        assert lemmatize("decírselo") == "decir"
        assert lemmatize("pelo") == "pelo" and lemmatize("vela") == "vela"
        assert lemmatize("sí") == "sí"
    finally:
        spanish.lemmatize.cache_clear()


FREQUENT = """sabía dejas hablas tomas casas chicas fuertes sale salgo ven di visto segura fáciles mala
viva vivas buenas amigas regálame óyeme oye cállate dámelo decírselo mírame cuéntame dejémoslo
levántate quédate siéntate pídele haciéndolo vámonos iban tuve hizo luces veces niños gente""".split()


@needs_simplemma
@pytest.mark.parametrize("word", FREQUENT)
def test_lemma_is_stable_under_second_pass(word):
    # ключ из плана сохраняется в словарь и нормализуется снова — он не должен «уехать»
    assert lemmatize(lemmatize(word)) == lemmatize(word)


@needs_simplemma
@pytest.mark.parametrize("word, lemma", [
    ("dejas", "dejar"), ("hablas", "hablar"), ("tomas", "tomar"), ("chicas", "chico"),
    ("fuertes", "fuerte"), ("fuerte", "fuerte"), ("sale", "salir"), ("salgo", "salir"),
    ("ven", "venir"), ("di", "decir"), ("visto", "ver"), ("segura", "seguro"), ("fáciles", "fácil"),
    ("mala", "malo"), ("viva", "vivo"),
    ("regálame", "regalar"), ("dejémoslo", "dejar"),
    ("oye", "oír"), ("óyeme", "oír"), ("oír", "oír"), ("reírse", "reír"),
])
def test_known_simplemma_misfires_fixed(word, lemma):
    assert lemmatize(word) == lemma


def test_to_cyrillic_reads_spanish_spelling():
    from lang_analyser.spanish import to_cyrillic
    assert to_cyrillic("¿Qué quieres?") == "¿Ке́ киерес?"            # qu, ue после немой u, ударение
    assert to_cyrillic("La calle está llena") == "Ла кае эста́ ена"
    assert to_cyrillic("Hoy hace buen tiempo") == "Ой асе буэн тиемпо"
    assert to_cyrillic("gente guerra jamás") == "хенте гера хама́с"
    assert to_cyrillic("niña España el perro") == "нинья Эспанья эль перо"
    assert to_cyrillic("Me llamo Juan, ¡vale!") == "Ме ямо Хуан, ¡бале!"
    assert to_cyrillic("") == ""
