"""Нормализация испанских слов для частотного анализа: словоформа -> единица словаря (лемма).

Основа — `simplemma` (словарный лемматизатор, без моделей и сети). Поверх него — правила для
того, на чём он ошибается в субтитрах:

* **Служебные слова не лемматизируются.** simplemma сводит *me, nos* -> *yo*, *lo, le, se,
  ellos* -> *él* и даже *sí* -> *él*; для ученика это разные слова, поэтому местоимения,
  артикли, предлоги, союзы и вопросительные слова остаются как есть (*si* ≠ *sí*, *el* ≠ *él*).
* **Энклитики** (*dámelo, decírselo, haciéndolo, mírame, dime*) отделяются, если остаток —
  явно глагол: инфинитив (известный словарю), герундий с ударением или императив с
  ударением (*mírame* -> *mira* -> *mirar*), либо короткий императив из таблицы (*di, da,
  haz, pon, ven, ten, sal*). Без этих условий окончание не трогаем: *pelo, sala, calle,
  perla, vela, Dios* — не глаголы. Сами клитики в подсчёт не добавляются: токен один.
* **Возвратные глаголы** сводятся к основному инфинитиву: *cállate, callarse* -> *callar*,
  *irse, vámonos* -> *ir*. Смысловую разницу (*ir/irse*, *quedar/quedarse*) это теряет.
* **Формы и род/число** сворачивает simplemma (*sabía, sé* -> *saber*; *casas* -> *casa*;
  *vieja* -> *viejo*), апокопы возвращаются к полной форме (*buen* -> *bueno*, *gran* ->
  *grande*), короткие слова не калечатся (*mes, bus, tos, lunes, crisis*).
* **Сокращения:** *al* и *del* — отдельные единицы (как учат в учебниках), разговорное
  *pa, pa'l* -> *para*. Апостроф внутри слова сохраняется.

Ограничения (честно): лемма считается по одному слову без контекста. Омонимы не
различаются (*mira* — «смотри» или «прицел», *vela* — «свеча» или «смотрит»).
Устойчивые сочетания и перифразы (*darse cuenta, tener que, echar de menos, a lo mejor*)
не выделяются в отдельные единицы и не «засчитываются» по отдельным словам: знание
*dar* и *cuenta* — не знание *darse cuenta*.

Если simplemma не установлен, `lemmatize` возвращает слово в нижнем регистре (разные формы —
разные единицы), а энклитики отделяются только по надёжным признакам (ударение, инфинитив).
"""
from __future__ import annotations

import re
from functools import lru_cache

try:   # необязательная зависимость (есть в requirements.txt)
    import simplemma
except ImportError:   # pragma: no cover - зависит от окружения
    simplemma = None

BACKEND = "simplemma" if simplemma is not None else "none"

# Служебные слова: остаются как есть. Глагольных форм тут нет (es, está, fue -> ser/estar).
FUNCTION_WORDS = frozenset("""
yo me mí conmigo tú tu te ti contigo él ella ello lo la le se sí consigo nosotros nosotras nos
vosotros vosotras os ellos ellas los las les usted ustedes vos
el un una unos unas mi mis tus su sus nuestro nuestra nuestros nuestras vuestro vuestra
vuestros vuestras este esta estos estas ese esa esos esas aquel aquella aquellos aquellas
esto eso aquello
a al ante bajo con contra de del desde en entre hacia hasta para por según sin sobre tras
y e o u ni pero sino que qué quien quién quienes quiénes cual cuál cuales cuáles cuando cuándo
donde dónde adonde adónde como cómo cuanto cuánto cuánta cuántos cuántas si no
ya más mas muy tan también tampoco aquí ahí allí allá acá nunca siempre todavía aún aun
gracias ojalá jamás oh eh ah ay uh mm hmm ok hola adiós
""".split())

# Известные промахи simplemma на частых словах субтитров (слово -> лемма).
OVERRIDES = {
    "amiga": "amigo", "amigas": "amigo",       # simplemma: amigar
    "vete": "ir", "vente": "venir",             # simplemma: verse, ventar
    "ven": "venir", "di": "decir",              # simplemma: ver, dar (императивы)
    "sale": "salir", "salgo": "salir",          # simplemma: salar, salgar
    "visto": "ver", "vista": "ver",             # simplemma: vestir (причастие ver)
    "fuerte": "fuerte", "fuertes": "fuerte",    # simplemma: fuer
    "segura": "seguro", "seguras": "seguro",    # simplemma: segurar
    "fácil": "fácil", "fáciles": "fácil",       # simplemma: facer
    "mala": "malo", "malas": "malo",           # simplemma: mal (это наречие)
    "viva": "vivo",                             # simplemma: vivar
    "hablas": "hablar", "esperas": "esperar",   # simplemma: habla, espera (сущ.)
    "pa": "para", "pa'l": "para",
}

# Инфинитивы с ударением: «oye» и «óyeme» должны дать один ключ.
CANONICAL = {"oir": "oír", "reir": "reír", "sonreir": "sonreír", "freir": "freír"}

# Апокопы -> полная форма (simplemma отдаёт buenas -> buen).
APOCOPES = {"buen": "bueno", "gran": "grande", "primer": "primero", "tercer": "tercero",
            "algún": "alguno", "ningún": "ninguno", "cualquier": "cualquiera"}

# Энклитики; «os» не берём: Dios, adiós.
CLITICS = ("nos", "los", "las", "les", "me", "te", "se", "lo", "la", "le")

# Короткие императивы, к которым клитики пишутся без ударения: dime, dale, hazlo, ponte.
# «ve» нет: vela, vele — обычные слова (vete — в OVERRIDES).
SHORT_IMPERATIVES = {"di": "decir", "da": "dar", "haz": "hacer", "pon": "poner",
                     "ven": "venir", "ten": "tener", "sal": "salir"}
SHORT_INFINITIVES = frozenset({"ir", "dar", "ver", "ser", "oir", "reir"})

_DEACCENT = str.maketrans("áéíóú", "aeiou")
_ACCENTED = set("áéíóú")
_VOWEL_GROUPS = re.compile(r"[aeiouáéíóúü]+")


def deaccent(word: str) -> str:
    """Снимает только знак ударения (ñ и ü остаются)."""
    return word.translate(_DEACCENT)


def _known(word: str) -> bool:
    return simplemma is not None and simplemma.is_known(word, lang="es")


def _sm(word: str) -> str:
    return simplemma.lemmatize(word, lang="es") if simplemma is not None else word


def _syllables(w: str) -> int:
    return len(_VOWEL_GROUPS.findall(w))


def _is_infinitive(w: str) -> bool:
    return w.endswith(("ar", "er", "ir")) or w in SHORT_INFINITIVES


def _verb_lemma(stem: str) -> str | None:
    """Глагольная лемма для формы без клитик (без ударения) или None, если это не похоже на глагол."""
    if stem in SHORT_IMPERATIVES:
        return SHORT_IMPERATIVES[stem]
    if _is_infinitive(stem) and (stem in SHORT_INFINITIVES or len(stem) >= 4):
        return stem
    if simplemma is None:
        return None
    lemma = _sm(stem)
    if lemma != stem and _is_infinitive(deaccent(lemma)):
        return deaccent(lemma)
    # императив = 3 л. ед. ч., у которого simplemma нашёл омоним-существительное: mira -> mirar
    # …в том числе с чередованием в корне: cuenta -> contar, vuelve -> volver, pide -> pedir
    stems = [stem]
    for diph, vowel in (("ue", "o"), ("ie", "e"), ("i", "e")):
        i = stem.rfind(diph, 0, len(stem) - 1)
        if i > 0:
            stems.append(stem[:i] + vowel + stem[i + len(diph):])
    for s in stems:
        for cand in (s + "r", s[:-1] + "ir", s[:-1] + "er"):
            if len(cand) >= 4 and _known(cand) and _sm(cand) == cand:
                return cand
    return None


def split_enclitics(word: str) -> tuple[str, tuple[str, ...]] | None:
    """'dámelo' -> ('dar', ('me', 'lo')); None, если клитик нет или остаток — не глагол.

    Отделяем 1–2 клитики с конца, только если:
      * остаток — инфинитив (известный словарю или короткий: ir, dar, ver…): hablarle, irse;
      * или в слове есть ударение (его ставят именно из-за клитик): dámelo, mírame, haciéndolo;
      * или остаток — короткий императив из таблицы: dime, hazlo, ponte.
    """
    accented = any(ch in _ACCENTED for ch in word)
    options, frontier = [], [(word, ())]
    for _ in range(2):
        nxt = []
        for rest, cl in frontier:
            for c in CLITICS:
                if rest.endswith(c) and len(rest) - len(c) >= 2:
                    nxt.append((rest[: -len(c)], (c,) + cl))
        options = nxt + options          # сначала две клитики: decír|se|lo, а не decírse|lo
        frontier = nxt
    # 1-й проход — надёжные признаки (таблица, инфинитив, герундий), сначала две клитики:
    # dá|me|lo, decír|se|lo.
    for rest, cl in options:
        stem = deaccent(rest)
        if stem in SHORT_IMPERATIVES:
            return SHORT_IMPERATIVES[stem], cl
        if _is_infinitive(stem):
            if stem in SHORT_INFINITIVES or (len(stem) >= 4 and (simplemma is None and accented or _known(stem))):
                return stem, cl
        elif accented and stem.endswith(("ando", "iendo", "yendo")):
            return (_verb_lemma(stem) or stem), cl
    if not accented:
        return None
    # 2-й проход — императив с ударением, сначала одна клитика: regála|me (а не regá|la|me),
    # cálla|te (а не cál|la|te).
    for rest, cl in sorted(options, key=lambda o: len(o[1])):
        stem = deaccent(rest)
        if _syllables(stem) < 2 or _is_infinitive(stem):
            continue
        lemma = _verb_lemma(stem)
        if lemma:
            return lemma, cl
        if simplemma is None:
            return stem, cl
    return None


def _strip_reflexive(lemma: str) -> str:
    """callarse -> callar, irse -> ir; base, clase, frase не трогаем."""
    if len(lemma) >= 4 and lemma.endswith("se") and _is_infinitive(deaccent(lemma[:-2])):
        return deaccent(lemma[:-2])
    return lemma


@lru_cache(maxsize=200_000)
def lemmatize(word: str) -> str:
    """Словоформа (любой регистр) -> единица словаря.

    Результат устойчив: lemmatize(lemmatize(w)) == lemmatize(w). Это важно, потому что ключ
    из плана сохраняется в словарь и при следующем расчёте нормализуется ещё раз
    (dejas -> deja -> dejar; chicas -> chica -> chico)."""
    w = word.strip().lower().replace("’", "'")
    seen = [w]
    for _ in range(4):
        nxt = _lemma_once(w)
        if nxt == w or nxt in seen:
            break
        seen.append(nxt)
        w = nxt
    return CANONICAL.get(w, w)


def _lemma_once(w: str) -> str:
    if not w:
        return w
    if w in OVERRIDES:
        return OVERRIDES[w]
    if w in FUNCTION_WORDS:
        return w
    if "'" in w or any(ch.isdigit() for ch in w):
        return w
    split = split_enclitics(w)
    if split is not None:
        return _strip_reflexive(split[0])
    lemma = _sm(w).lower()
    lemma = APOCOPES.get(lemma, lemma)
    # сам simplemma отдаёт личные местоимения для «спорных» слов (sí -> él): не принимаем
    if lemma in FUNCTION_WORDS and lemma != w:
        return w
    return _strip_reflexive(lemma)
