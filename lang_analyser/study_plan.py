"""План изучения перед просмотром нескольких видео (сезон, курс, список «посмотреть»).

Только чистая логика — без БД и Streamlit (загрузка из БД — в `load_sources` в самом низу).

Метрика — **покрытие известными лексическими токенами**: доля слов-токенов в субтитрах,
которые есть в словаре пользователя. Это не «понимание фильма»: идиомы, скорость речи,
многозначность и грамматика в неё не входят.

Как считаем
-----------
* Субтитры чистятся от шума (теги HTML/ASS, `[música]`, `(risas)`, ♪ песни ♪, метки
  говорящих, таймкоды в тексте, повторы), затем токенизируются. Числа и токены со
  цифрами («3D», «R2D2») не считаются словами.
* Нормализация задаётся параметром `lemmatize`. По умолчанию — слово в нижнем регистре
  (как в таблице `vocabulary`); вкладка «План» передаёт `spanish.lemmatize`: формы и
  энклитики сворачиваются в лемму (*sabía, sé* -> *saber*; *dámelo* -> *dar*), реальные
  формы остаются в `Item.forms` как примеры. Правила и ограничения — в `spanish.py`.
* Считаем по одному слову: устойчивые сочетания (*darse cuenta, tener que, echar de menos*)
  отдельными единицами не становятся и по отдельным словам не «засчитываются».
* Вероятные имена (`lessons.proper_nouns`: с заглавной в середине фразы и ни разу со
  строчной; начало фразы не в счёт) по умолчанию исключаются целиком, иначе — помечаются.
  Имена не лемматизируются (*Jace* не превратится в глагол).
* Покрытие *аддитивно* по словам в обоих режимах (корпусном и сбалансированном по видео),
  поэтому жадный выбор по убыванию предельного прироста даёт **минимальное** число новых
  слов для каждого порога — не приближение.
* Зипф–Мандельброт `f(r) = C / (r + q)^s` подгоняется только для диагностики формы кривой
  и оценки «стоимости хвоста». Список слов выбирает жадный алгоритм, а не модель.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from .lessons import clean_subtitles, proper_nouns
from .matching import norm_word
from .models import Subtitle

DEFAULT_TARGETS = (80.0, 85.0, 90.0, 95.0)
MODES = ("corpus", "balanced")
_EPS = 1e-9

# ---------- шум в субтитрах ----------

_TAGS = re.compile(r"<[^>]*>|\{\\[^}]*\}")                      # <i>, <font …>, {\an8}
_BRACKETED = re.compile(r"\[[^\]]*\]|\([^)]*\)|（[^）]*）")       # [música], (risas)
_SONG = re.compile(r"[♪♫][^♪♫]*(?:[♪♫]|$)|[♪♫#]")             # ♪ строки песен ♪
_TIMECODE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:[,.]\d{1,3})?\b")
# Метка говорящего — слово(а) ЗАГЛАВНЫМИ и двоеточие: «JINX:», «- VI:», «SR. ALCALDE:».
# Смешанный регистр («Vi:») не трогаем: в испанском слишком легко съесть обычное слово.
_SPEAKER = re.compile(r"(^|[-–—]\s*)[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ.'’]+(?:\s+[A-ZÁÉÍÓÚÑÜ.'’]+){0,2}:\s*")
_SPACES = re.compile(r"\s+")

# Слово: только буквы (+ апостроф внутри); не прилипает к цифрам с обеих сторон.
_WORD = re.compile(r"(?<![^\W_])[^\W\d_]+(?:['’][^\W\d_]+)*(?![^\W_])")


def strip_noise(text: str) -> str:
    """Убирает из строки субтитров всё нелексическое; возвращает текст для подсчёта слов."""
    text = _TAGS.sub(" ", text)
    text = _BRACKETED.sub(" ", text)
    text = _SONG.sub(" ", text)
    text = _TIMECODE.sub(" ", text)
    text = _SPEAKER.sub(lambda m: m.group(1), text)
    return _SPACES.sub(" ", text).strip()


def words(text: str) -> list[str]:
    """Слова строки в исходном регистре (числа и токены с цифрами отброшены)."""
    return _WORD.findall(text)


def clean_cues(subtitles: list[Subtitle], drop_repeats: bool = True) -> list[Subtitle]:
    """Чистит шум в каждой фразе, выкидывает пустые и подряд идущие дубли.
    drop_repeats — ещё и строки, повторённые много раз (галлюцинации Whisper), как в уроках."""
    result, prev = [], None
    for s in subtitles:
        text = strip_noise(s.text)
        key = " ".join(norm_word(w) for w in words(text))
        if not key or key == prev:
            prev = key or prev
            continue
        prev = key
        result.append(Subtitle(s.position, s.start, s.end, text))
    return clean_subtitles(result) if drop_repeats else result


# ---------- корпус ----------

@dataclass
class Item:
    """Единица словаря (слово или лемма) с частотами по всему набору видео."""
    key: str
    total: int = 0
    per_video: dict[int, int] = field(default_factory=dict)
    forms: Counter = field(default_factory=Counter)
    examples: list[tuple[int, str]] = field(default_factory=list)   # (video_id, фраза)
    is_name: bool = False


@dataclass
class VideoStats:
    video_id: int
    title: str
    tokens: int
    types: int
    cues: int
    duration: float
    counts: Counter            # key -> сколько раз в этом видео


@dataclass
class Corpus:
    videos: list[VideoStats]               # только видео, где нашлись слова
    items: dict[str, Item]
    names: set[str]                        # исключённые/помеченные имена (ключи)
    skipped: list[tuple[int, str, str]]    # (video_id, title, причина)
    excluded_name_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return sum(v.tokens for v in self.videos)

    def frequencies(self) -> list[tuple[str, int]]:
        """Ранговое распределение: [(ключ, частота)] по убыванию частоты."""
        return sorted(((k, it.total) for k, it in self.items.items()), key=lambda x: (-x[1], x[0]))


def _good_example(text: str) -> bool:
    return 20 <= len(text) <= 100


def build_corpus(
    sources: Iterable[tuple[int, str, list[Subtitle]]],
    exclude_names: bool = True,
    lemmatize: Optional[Callable[[str], str]] = None,
    drop_repeats: bool = True,
    max_examples: int = 2,
) -> Corpus:
    """sources — (video_id, название, фразы). Видео без слов попадают в `skipped`."""
    lemmatize = lemmatize or (lambda w: w)
    cleaned, skipped = [], []
    for video_id, title, subs in sources:
        if not subs:
            skipped.append((video_id, title, "нет субтитров"))
            continue
        cues = clean_cues(subs, drop_repeats)
        if not cues:
            skipped.append((video_id, title, "в субтитрах нет слов"))
            continue
        cleaned.append((video_id, title, cues))

    # имена ищем по всему набору: «Jace» с заглавной в одной серии и ни разу со строчной во всех
    names_surface = proper_nouns([c for _, _, cues in cleaned for c in cues])
    names = set(names_surface)

    items: dict[str, Item] = {}
    videos, excluded = [], 0
    for video_id, title, cues in cleaned:
        counts = Counter()
        for cue in cues:
            seen_in_cue = set()
            for surface in words(cue.text):
                low = surface.lower()
                is_name = low in names_surface
                if is_name:
                    if exclude_names:
                        excluded += 1
                        continue
                    key = low
                else:
                    key = lemmatize(low)
                item = items.get(key)
                if item is None:
                    item = items[key] = Item(key)
                item.is_name = item.is_name or is_name   # только по токену-имени, не по совпадению леммы
                item.total += 1
                item.forms[low] += 1
                counts[key] += 1
                if key not in seen_in_cue and len(item.examples) < max_examples * 3:
                    seen_in_cue.add(key)
                    item.examples.append((video_id, cue.text))
        tokens = sum(counts.values())
        if not tokens:
            skipped.append((video_id, title, "остались только имена" if excluded else "в субтитрах нет слов"))
            continue
        for key, n in counts.items():
            items[key].per_video[video_id] = n
        videos.append(VideoStats(video_id, title, tokens, len(counts), len(cues),
                                 max((c.end for c in cues), default=0.0), counts))

    # примеры: «удобной» длины вперёд, без повторов текста
    for item in items.values():
        uniq, seen = [], set()
        for vid, text in sorted(item.examples, key=lambda e: not _good_example(e[1])):
            if text.lower() not in seen:
                seen.add(text.lower())
                uniq.append((vid, text))
        item.examples = uniq[:max_examples]
    return Corpus(videos, items, names, skipped, excluded)


# ---------- покрытие ----------

def item_weights(corpus: Corpus, mode: str = "corpus") -> dict[str, float]:
    """Вклад каждого слова в покрытие (доля 0..1).

    corpus   — доля от всех токенов набора (длинный фильм весит больше);
    balanced — среднее по видео долей в каждом видео (все видео весят одинаково).
    В обоих режимах покрытие множества слов = сумма их весов."""
    if mode not in MODES:
        raise ValueError(f"Неизвестный режим: {mode!r}")
    if not corpus.videos:
        return {}
    if mode == "corpus":
        total = corpus.total_tokens
        return {k: it.total / total for k, it in corpus.items.items()}
    n = len(corpus.videos)
    weights = dict.fromkeys(corpus.items, 0.0)
    for v in corpus.videos:
        for key, c in v.counts.items():
            weights[key] += c / v.tokens / n
    return weights


def coverage(weights: dict[str, float], known: set[str]) -> float:
    return min(sum(w for k, w in weights.items() if k in known), 1.0)


def video_coverage(video: VideoStats, known: set[str]) -> float:
    return sum(c for k, c in video.counts.items() if k in known) / video.tokens if video.tokens else 0.0


def known_keys(vocab: Iterable[str], lemmatize: Optional[Callable[[str], str]] = None) -> set[str]:
    """Словарь пользователя -> ключи корпуса (та же нормализация, что и для субтитров).
    Записи из нескольких слов (*darse cuenta*) остаются как есть: знание выражения не
    засчитывается его отдельным словам. Само слово тоже остаётся ключом: так сохранённое
    из плана имя персонажа (не лемматизируется) совпадёт с ключом корпуса."""
    lemmatize = lemmatize or (lambda w: w)
    keys = set()
    for w in vocab:
        w = (w or "").strip().lower()
        if w:
            keys.add(w)
            if " " not in w:
                keys.add(lemmatize(w))
    return keys


@dataclass(frozen=True)
class StudyItem:
    rank: int                  # порядок изучения, с 1
    key: str
    count: int                 # вхождений во всём наборе
    videos: int                # в скольких видео встречается
    gain: float                # прирост покрытия (доля)
    coverage_after: float      # покрытие после изучения этого слова
    tier: Optional[float]      # первый порог (в %), для которого слово нужно
    forms: tuple[str, ...]
    examples: tuple[tuple[int, str], ...]
    is_name: bool = False


@dataclass(frozen=True)
class Tier:
    target: float              # %
    new_words: Optional[int]   # None — недостижимо
    delta: Optional[int]       # прирост к предыдущему порогу
    achieved: Optional[float]  # фактическое покрытие, %

    @property
    def reachable(self) -> bool:
        return self.new_words is not None


@dataclass
class StudyPlan:
    mode: str
    baseline: float                    # покрытие до изучения, доля
    max_coverage: float                # если выучить все допустимые слова
    tiers: list[Tier]
    items: list[StudyItem]             # весь упорядоченный список кандидатов
    curve: list[tuple[int, float]]     # (слов выучено, покрытие %), прореженная
    n_videos: int
    total_tokens: int
    known_types: int                   # сколько ключей корпуса уже известно


def _curve(cum: list[float], max_points: int = 400) -> list[tuple[int, float]]:
    n = len(cum)
    if n <= max_points:
        idx = range(n)
    else:
        step = (n - 1) / (max_points - 1)
        idx = sorted({round(i * step) for i in range(max_points)})
    return [(i, cum[i] * 100) for i in idx]


def build_plan(
    corpus: Corpus,
    known: set[str],
    targets: Iterable[float] = DEFAULT_TARGETS,
    mode: str = "corpus",
    min_count: int = 1,
    max_words: Optional[int] = None,
) -> StudyPlan:
    """Жадный план: неизвестные слова по убыванию прироста покрытия.

    min_count — слова, встречающиеся реже, в план не берём (тогда высокие пороги могут
    стать недостижимыми); max_words — бюджет длины списка."""
    targets = sorted({float(t) for t in targets})
    if any(not 0 < t <= 100 for t in targets):
        raise ValueError("Пороги должны быть в диапазоне (0, 100]")
    weights = item_weights(corpus, mode)
    baseline = coverage(weights, known)

    candidates = [it for k, it in corpus.items.items() if k not in known and it.total >= min_count]
    candidates.sort(key=lambda it: (-weights[it.key], -len(it.per_video), -it.total, it.key))
    if max_words is not None:
        candidates = candidates[:max_words]

    cum = [baseline]
    for it in candidates:
        cum.append(min(cum[-1] + weights[it.key], 1.0))

    tiers, prev_n, tier_of = [], 0, {}
    for t in targets:
        goal = t / 100
        n = next((i for i, c in enumerate(cum) if c + _EPS >= goal), None)
        if n is None:
            tiers.append(Tier(t, None, None, None))
            continue
        for i in range(prev_n, n):
            tier_of.setdefault(i, t)
        tiers.append(Tier(t, n, n - prev_n, cum[n] * 100))
        prev_n = n

    study = [
        StudyItem(i + 1, it.key, it.total, len(it.per_video), weights[it.key], cum[i + 1],
                  tier_of.get(i), tuple(f for f, _ in it.forms.most_common()), tuple(it.examples),
                  it.is_name)
        for i, it in enumerate(candidates)
    ]
    return StudyPlan(mode, baseline, cum[-1], tiers, study, _curve(cum), len(corpus.videos),
                     corpus.total_tokens, sum(1 for k in corpus.items if k in known))


# ---------- порядок просмотра ----------

@dataclass(frozen=True)
class WatchStep:
    position: int
    video_id: int
    title: str
    start_coverage: float               # покрытие этого видео до доучивания, доля
    new_words: Optional[int]            # сколько слов доучить до цели (None — недостижимо)
    cumulative_new: int
    coverage_after: float
    words: tuple[str, ...]


def _words_needed(video: VideoStats, known: set[str], goal: float,
                  allowed: Optional[set[str]]) -> tuple[Optional[list[str]], float]:
    """Минимальный набор новых слов, чтобы покрытие видео достигло goal (жадно по частоте)."""
    have = sum(c for k, c in video.counts.items() if k in known)
    need = goal * video.tokens - have
    picked = []
    if need > _EPS:
        cands = sorted(((c, k) for k, c in video.counts.items()
                        if k not in known and (allowed is None or k in allowed)), key=lambda x: (-x[0], x[1]))
        for c, k in cands:
            picked.append(k)
            have += c
            if have + _EPS >= goal * video.tokens:
                break
        else:
            return None, have / video.tokens
    return picked, have / video.tokens


def watch_order(
    corpus: Corpus,
    known: set[str],
    target: float = 90.0,
    allowed: Optional[set[str]] = None,
) -> list[WatchStep]:
    """Жадный порядок: каждый раз — непросмотренное видео, которому нужно меньше всего *новых*
    слов, чтобы его покрытие дошло до target %. Выученные слова переходят к следующим видео.
    При равенстве — видео с большим стартовым покрытием, затем исходный порядок.
    allowed — какие слова вообще можно учить (например, с учётом min_count); None — любые."""
    goal = target / 100
    current = set(known)
    remaining = list(corpus.videos)
    steps, total_new = [], 0
    while remaining:
        best = None
        for order, v in enumerate(remaining):
            picked, _ = _words_needed(v, current, goal, allowed)
            start = video_coverage(v, current)
            score = (picked is None, len(picked) if picked is not None else 0, -start, order)
            if best is None or score < best[0]:
                best = (score, v, picked, start)
        _, v, picked, start = best
        if picked is None:   # недостижимо: учим всё, что можно, и показываем потолок
            picked = [k for k in v.counts if k not in current and (allowed is None or k in allowed)]
            new = None
        else:
            new = len(picked)
        current.update(picked)
        total_new += len(picked)
        steps.append(WatchStep(len(steps) + 1, v.video_id, v.title, start, new, total_new,
                               video_coverage(v, current), tuple(picked)))
        remaining.remove(v)
    return steps


# ---------- Зипф–Мандельброт ----------

@dataclass(frozen=True)
class ZipfFit:
    s: float
    q: float
    C: float
    r2: float                  # в лог-пространстве
    s_zipf: float              # базовая модель q = 0
    C_zipf: float
    r2_zipf: float
    n_types: int
    n_tokens: int

    @property
    def delta_r2(self) -> float:
        return self.r2 - self.r2_zipf

    def predict(self, rank: float) -> float:
        return self.C / (rank + self.q) ** self.s

    def predict_zipf(self, rank: float) -> float:
        return self.C_zipf / rank ** self.s_zipf


def _ols_at_q(ranks: list[int], logf: list[float], q: float) -> tuple[float, float, float]:
    """log f = a − s·log(r + q): закрытая форма МНК. Возвращает (s, a, SSE)."""
    xs = [math.log(r + q) for r in ranks]
    n = len(xs)
    mx, my = sum(xs) / n, sum(logf) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return 0.0, my, sum((y - my) ** 2 for y in logf)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, logf)) / sxx
    a = my - slope * mx
    sse = sum((y - a - slope * x) ** 2 for x, y in zip(xs, logf))
    return -slope, a, sse


def fit_zipf_mandelbrot(freqs: list[int], q_max: Optional[float] = None, grid: int = 60,
                        tol: float = 1e-4) -> Optional[ZipfFit]:
    """Подгонка f(r) = C/(r+q)^s по частотам (в любом порядке) минимизацией квадрата
    ошибки в лог-пространстве при q ≥ 0: сетка по q (0 и логарифмическая), затем
    золотое сечение в окрестности лучшей точки; s и log C — МНК при каждом q."""
    freqs = sorted((f for f in freqs if f > 0), reverse=True)
    if len(freqs) < 3:
        return None
    ranks = list(range(1, len(freqs) + 1))
    logf = [math.log(f) for f in freqs]
    my = sum(logf) / len(logf)
    sst = sum((y - my) ** 2 for y in logf)

    def sse(q):
        return _ols_at_q(ranks, logf, q)[2]

    q_max = q_max if q_max is not None else max(10.0, float(len(freqs)))
    lo_exp, hi_exp = -3.0, math.log10(q_max)
    qs = [0.0] + [10 ** (lo_exp + (hi_exp - lo_exp) * i / (grid - 1)) for i in range(grid)]
    errs = [sse(q) for q in qs]
    i = min(range(len(qs)), key=errs.__getitem__)
    a, b = qs[max(i - 1, 0)], qs[min(i + 1, len(qs) - 1)]

    g = (math.sqrt(5) - 1) / 2
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = sse(c), sse(d)
    while b - a > tol * max(1.0, b):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = sse(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = sse(d)
    q_best = min([(errs[i], qs[i]), (fc, c), (fd, d)])[1]

    s, log_c, err = _ols_at_q(ranks, logf, q_best)
    s0, log_c0, err0 = _ols_at_q(ranks, logf, 0.0)
    r2 = 1 - err / sst if sst > 0 else 1.0
    r2_0 = 1 - err0 / sst if sst > 0 else 1.0
    return ZipfFit(s, q_best, math.exp(log_c), r2, s0, math.exp(log_c0), r2_0, len(freqs), sum(freqs))


@dataclass(frozen=True)
class Outlier:
    rank: int
    key: str
    observed: int
    predicted: float

    @property
    def ratio(self) -> float:
        return self.observed / self.predicted if self.predicted > 0 else math.inf


def positive_outliers(ranked: list[tuple[str, int]], fit: ZipfFit, min_ratio: float = 1.5,
                      min_count: int = 3, limit: int = 15) -> list[Outlier]:
    """Слова, чья частота заметно выше кривой ZM на их ранге (observed/predicted ≥ min_ratio):
    обычно жаргон фильма, коронные фразы, имена."""
    out = [Outlier(r, k, f, fit.predict(r)) for r, (k, f) in enumerate(ranked, start=1) if f >= min_count]
    out = [o for o in out if o.ratio >= min_ratio]
    out.sort(key=lambda o: (-o.ratio, o.rank))
    return out[:limit]


def model_types_for(fit: ZipfFit, share: float, max_rank: Optional[int] = None) -> Optional[int]:
    """Сколько самых частых типов по модели дают долю share токенов корпуса (с экстраполяцией
    за пределы наблюдённого словаря до max_rank, по умолчанию 20×). None — не хватает."""
    if share <= 0:
        return 0
    max_rank = max_rank or 20 * fit.n_types
    goal, acc = share * fit.n_tokens, 0.0
    for r in range(1, max_rank + 1):
        acc += fit.predict(r)
        if acc + _EPS >= goal:
            return r
    return None


def tail_forecast(fit: ZipfFit, from_share: float, to_share: float) -> Optional[int]:
    """Оценка по модели: сколько ещё слов (по рангам) отделяет покрытие from_share от to_share,
    если учить слова в порядке частоты. Модель знает только форму кривой, а не ваш словарь."""
    a, b = model_types_for(fit, from_share), model_types_for(fit, to_share)
    if a is None or b is None:
        return None
    return max(b - a, 0)


def words_per_point(fit: ZipfFit, rank: int) -> float:
    """Стоимость хвоста: сколько слов около этого ранга нужно на +1 п.п. покрытия."""
    per_word = fit.predict(max(rank, 1)) / fit.n_tokens
    return 0.01 / per_word if per_word > 0 else math.inf


# ---------- экспорт ----------

def parse_targets(text: str) -> list[float]:
    """'80, 85 90;95%' -> [80.0, 85.0, 90.0, 95.0]. ValueError при мусоре или выходе за (0, 100]."""
    parts = [p for p in re.split(r"[\s,;%]+", text or "") if p]
    if not parts:
        raise ValueError("Укажите хотя бы один порог")
    values = sorted({float(p.replace(",", ".")) for p in parts})
    if any(not 0 < v <= 100 for v in values):
        raise ValueError("Пороги должны быть в диапазоне (0, 100]")
    return values


def to_dictionary_txt(items: Iterable[StudyItem], translations: Optional[dict] = None) -> str:
    """Формат импорта словаря проекта: `palabra - перевод` (без перевода — просто слово)."""
    translations = translations or {}
    lines = []
    for it in items:
        tr = translations.get(it.key)
        lines.append(f"{it.key} - {tr}" if tr else it.key)
    return "\n".join(lines) + ("\n" if lines else "")


def to_delimited(items: Iterable[StudyItem], titles: dict[int, str], sep: str = ",") -> str:
    """CSV/TSV: word, translation (пусто), rank, tier, count, videos, coverage_after, forms, example."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=sep, lineterminator="\n")
    w.writerow(["word", "translation", "rank", "tier", "count", "videos", "coverage_after_pct", "forms", "example"])
    for it in items:
        ex = it.examples[0] if it.examples else None
        w.writerow([it.key, "", it.rank, "" if it.tier is None else f"{it.tier:g}", it.count, it.videos,
                    f"{it.coverage_after * 100:.2f}", " ".join(it.forms),
                    f"{ex[1]} [{titles.get(ex[0], ex[0])}]" if ex else ""])
    return buf.getvalue()


# ---------- загрузка из БД ----------

SIDECAR_SUFFIXES = (".srt", ".es.srt", ".spa.srt")


@dataclass(frozen=True)
class SourceInfo:
    video_id: int
    title: str
    source: str               # db | sidecar | none
    cues: int
    sidecar: Optional[Path]
    video_file_exists: bool
    duration: float = 0.0     # по субтитрам из БД (для sidecar — 0, пока не разобран)


def find_sidecar(video_path: Path) -> Optional[Path]:
    base = video_path.with_suffix("")
    for suffix in SIDECAR_SUFFIXES:
        p = base.with_name(base.name + suffix)
        if p.is_file():
            return p
    return None


def discover(conn) -> list[SourceInfo]:
    """Все видео библиотеки и откуда у них субтитры: из БД или sidecar-файл рядом с видео."""
    from . import repository
    result = []
    durations = repository.subtitle_durations(conn)
    for v in repository.list_videos(conn):
        path = repository.to_absolute_path(v.file_path)
        sidecar = None if v.subtitle_count else find_sidecar(path)
        source = "db" if v.subtitle_count else ("sidecar" if sidecar else "none")
        result.append(SourceInfo(v.id, v.title, source, v.subtitle_count, sidecar, path.exists(),
                                 durations.get(v.id, 0.0)))
    return result


_SIDECAR_CACHE: dict[tuple[str, int, int], list[Subtitle]] = {}
_SIDECAR_CACHE_MAX = 64


def _decode_subtitles(data: bytes) -> str:
    """UTF-8 (с BOM или без), иначе cp1252 — частая кодировка испанских .srt; latin-1 — всегда."""
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def read_sidecar(path: Path) -> list[Subtitle]:
    """Разбирает .srt рядом с видео; результат кэшируется по (путь, mtime, размер), так что
    повторное построение плана не разбирает неизменившиеся файлы заново."""
    from .subtitles import parse_srt
    try:
        st = path.stat()
    except OSError:
        return []
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    if key not in _SIDECAR_CACHE:
        try:
            data = path.read_bytes()
        except OSError:
            return []                      # ошибку чтения не кэшируем
        raw = parse_srt(_decode_subtitles(data))
        if len(_SIDECAR_CACHE) >= _SIDECAR_CACHE_MAX:
            _SIDECAR_CACHE.pop(next(iter(_SIDECAR_CACHE)))
        _SIDECAR_CACHE[key] = [Subtitle(i, s["start"], s["end"], s["text"]) for i, s in enumerate(raw, start=1)]
    return list(_SIDECAR_CACHE[key])


def load_sources(conn, infos: Iterable[SourceInfo]) -> list[tuple[int, str, list[Subtitle]]]:
    """Фразы выбранных видео; sidecar читается с диска (в БД ничего не пишем)."""
    from . import repository
    out = []
    for info in infos:
        if info.source == "db":
            subs = repository.get_subtitles(conn, info.video_id)
        elif info.source == "sidecar":
            subs = read_sidecar(info.sidecar)
        else:
            subs = []
        out.append((info.video_id, info.title, subs))
    return out


# ---------- квиз по выбранным словам плана ----------

@dataclass(frozen=True)
class CueExample:
    video_id: int
    start: float
    end: float
    text: str
    form: str                  # форма слова, которая стоит во фразе (её и пропускаем)


def find_examples(sources: Iterable[tuple[int, str, list[Subtitle]]], forms: dict[str, Iterable[str]],
                  per_key: int = 3) -> dict[str, list[CueExample]]:
    """Фразы с таймкодами для выбранных ключей плана. forms — ключ -> его формы в нижнем
    регистре (как в StudyItem.forms): лемма *saber* найдётся по *sé, sabía*.
    Короткие «удобные» фразы идут первыми, одинаковый текст не повторяется."""
    by_form: dict[str, list[str]] = {}
    for key, fs in forms.items():
        for f in set(fs) | {key}:
            by_form.setdefault(f.lower(), []).append(key)
    found: dict[str, list[CueExample]] = {k: [] for k in forms}
    seen: dict[str, set[str]] = {k: set() for k in forms}
    for video_id, _title, subs in sources:
        for cue in clean_cues(subs):
            for surface in words(cue.text):
                low = surface.lower()
                for key in by_form.get(low, ()):
                    if cue.text.lower() not in seen[key]:
                        seen[key].add(cue.text.lower())
                        found[key].append(CueExample(video_id, cue.start, cue.end, cue.text, low))
    for key, exs in found.items():
        exs.sort(key=lambda e: (not _good_example(e.text), len(e.text)))
        found[key] = exs[:per_key]
    return found


def build_plan_quiz(keys: list[str], examples: dict[str, list[CueExample]], translations: dict[str, str],
                    word_ids: dict[str, int], distractor_forms: Iterable[str] = (),
                    seed: Optional[int] = None, cards: bool = False) -> list:
    """По вопросу на каждое выбранное слово (в случайном порядке):
    cloze — фраза из фильма с пропуском, варианты — формы (ответ — форма, стоящая во фразе);
    translate — «как переводится», если у слова есть перевод и хватает чужих переводов.
    Слово без фраз и без перевода пропускается.
    cards=True — карточки «выбери перевод»: только translate, с фразой из фильма как контекстом
    (слово без перевода пропускается)."""
    import random
    from .lessons import BLANK, Question, make_cloze
    rng = random.Random(seed)
    chosen = set(keys)
    other_tr = [t for k, t in translations.items() if t and k not in chosen] + \
               [translations[k] for k in keys if translations.get(k)]
    form_pool = [e.form for k in keys for e in examples.get(k, [])[:1]] + list(distractor_forms)

    def distract(correct: str, pool: list[str], n: int = 3) -> list[str]:
        seen, out = {correct.strip().lower()}, []
        for p in rng.sample(pool, len(pool)):
            low = (p or "").strip().lower()
            if low and low not in seen:
                seen.add(low)
                out.append(p.strip())
                if len(out) == n:
                    break
        return out if len(out) == n else []

    questions = []
    for key in rng.sample(keys, len(keys)):
        kinds = []
        tr = (translations.get(key) or "").strip()
        if tr:
            wrong = distract(tr, other_tr)
            if wrong:
                ex = (examples.get(key) or [None])[0] if cards else None
                kinds.append(Question("translate", word_ids[key], key, f"Как переводится «{key}»?",
                                      rng.sample([tr] + wrong, 4), tr, context=ex.text if ex else None,
                                      example=ex and {"video_id": ex.video_id, "start": ex.start,
                                                      "end": ex.end, "text": ex.text}))
        for ex in ([] if cards else examples.get(key, [])):
            cloze = make_cloze(ex.text, ex.form)
            wrong = distract(ex.form, form_pool)
            if cloze and BLANK in cloze and wrong:
                kinds.append(Question("cloze", word_ids[key], key, "Какое слово пропущено во фразе из фильма?",
                                      rng.sample([ex.form] + wrong, 4), ex.form, context=cloze,
                                      example={"video_id": ex.video_id, "start": ex.start, "end": ex.end,
                                               "text": ex.text}))
                break
        if kinds:
            questions.append(rng.choice(kinds))
    return questions


def plan_deck_name(titles: list[str]) -> str:
    """Отдельный список слов на каждый набор видео (серия, сезон…)."""
    titles = sorted(titles)
    head = ", ".join(titles[:3]) + (f" и ещё {len(titles) - 3}" if len(titles) > 3 else "")
    return f"🧭 План: {head}"
