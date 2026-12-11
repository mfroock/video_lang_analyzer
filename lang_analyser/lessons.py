"""Логика уроков: интервальные повторения (Лейтнер), слова фильма, генерация квиза.

Только чистые функции — без БД и Streamlit, чтобы их легко было тестировать.
"""
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from .matching import norm_word, tokenize
from .models import Subtitle

# ---------- интервальные повторения ----------

MAX_BOX = 7
INTERVAL_DAYS = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16, 6: 32, 7: 64}   # коробка -> через сколько дней повторить
MASTERED_BOX = 5            # с этой коробки слово «выучено»; 6–7 — только реже повторять
NEW_PER_DAY = 20            # сколько новых слов в день попадает в очередь повторения

# Новые слова ждут, пока не закреплены старые («сначала разгрести, потом добавлять»):
OVERDUE_LIMIT = 30          # просрочено больше суток у стольких слов -> новых 0
OVERDUE_GRACE_DAYS = 1
FORGOTTEN_LIMIT = 15        # столько слов в 1-й коробке (только что забыты) -> новых 0
ACCURACY_DAYS = 7           # точность считаем по ответам за неделю...
ACCURACY_MIN_ANSWERS = 20   # ...если их хватает для вывода
ACCURACY_STEPS = ((0.9, 1.0), (0.8, 0.5), (0.7, 0.25))   # точность от -> доля дневного лимита


@dataclass(frozen=True)
class NewWordsStatus:
    limit: int        # сколько новых слов можно начать сегодня всего
    started: int      # сколько уже начато сегодня
    left: int         # сколько ещё можно
    waiting: int      # новые слова, которые ждут своей очереди
    reason: str       # почему лимит меньше обычного (пусто — обычный)


def new_words_allowance(overdue: int, forgotten: int, accuracy: Optional[float]) -> tuple[int, str]:
    """Сколько новых слов в день можно начать и почему. Срабатывает самое строгое правило:
    много просроченных или забытых — 0; иначе по точности за неделю (нет данных — обычный лимит)."""
    if overdue > OVERDUE_LIMIT:
        return 0, f"сначала повторите просроченные слова ({overdue}; новые — когда останется не больше {OVERDUE_LIMIT})"
    if forgotten >= FORGOTTEN_LIMIT:
        return 0, (f"сначала закрепите забытые слова ({forgotten} в первой коробке; "
                   f"новые — когда их будет меньше {FORGOTTEN_LIMIT})")
    if accuracy is None:
        return NEW_PER_DAY, ""
    share = next((s for lim, s in ACCURACY_STEPS if accuracy >= lim), 0.0)
    limit = round(NEW_PER_DAY * share)
    if limit == NEW_PER_DAY:
        return limit, ""
    low = min(lim for lim, _ in ACCURACY_STEPS)
    return limit, (f"точность за {ACCURACY_DAYS} дней {accuracy:.0%}" +
                   (f" — ниже {low:.0%}, сначала повторение" if limit == 0 else ""))
GRADES = ("again", "hard", "good")
GRADE_LABELS = {"again": "❌ Не помню", "hard": "🤔 С трудом", "good": "✅ Помню"}

DB_TIME = "%Y-%m-%d %H:%M:%S"   # тот же формат, что у datetime('now') в SQLite (UTC)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_db_time(dt: datetime) -> str:
    return dt.strftime(DB_TIME)


@dataclass(frozen=True)
class ReviewResult:
    box: int
    due_at: datetime
    status: str
    correct: bool


def next_review(box: int, grade: str, now: Optional[datetime] = None) -> ReviewResult:
    """again — в первую коробку и повторить сразу; hard — коробка та же, интервал вдвое короче;
    good — следующая коробка. С коробки MASTERED_BOX слово считается выученным."""
    if grade not in GRADES:
        raise ValueError(f"Неизвестная оценка: {grade!r}")
    now = now or utcnow()
    box = min(max(int(box or 1), 1), MAX_BOX)

    if grade == "again":
        new_box, due = 1, now
    elif grade == "hard":
        new_box = box
        due = now + timedelta(days=max(INTERVAL_DAYS[box] / 2, 1))
    else:
        new_box = min(box + 1, MAX_BOX)
        due = now + timedelta(days=INTERVAL_DAYS[new_box])

    status = "mastered" if new_box >= MASTERED_BOX else "learning"
    return ReviewResult(new_box, due, status, grade != "again")


# ---------- слова фильма ----------

# Частые служебные слова испанского — по умолчанию прячем их из списка кандидатов в карточки.
SPANISH_STOPWORDS = frozenset("""
a al algo algún alguna algunas alguno algunos ante antes aquel aquella aquello así aun aún
bien cada como cómo con contra cual cuál cuando cuándo de del desde donde dónde dos el él
ella ellas ellos en entre era eres es esa esas ese eso esos esta está estas este esto estos
fue fueron ha han has hay he la las le les lo los más me mi mí mis mucho muy nada ni no nos
nosotros o os otra otro para pero poco por porque qué que quien quién se sea ser si sí sin
sobre son su sus también tan te ti tu tú tus un una uno unos unas usted ustedes vos y ya yo
oh eh ah uh mm hmm ok
""".split())


NOISE_REPEATS = 5   # строка, повторённая в видео столько раз, — мусор (галлюцинации Whisper и т.п.)


def clean_subtitles(subtitles: list[Subtitle], repeats: int = NOISE_REPEATS) -> list[Subtitle]:
    """Убирает строки-повторы вроде «¡Suscríbete al canal!», которые Whisper «слышит» в музыке."""
    key = lambda s: " ".join(norm_word(p) for p, w in tokenize(s.text) if w)
    counts = Counter(key(s) for s in subtitles)
    return [s for s in subtitles if key(s) and counts[key(s)] < repeats]


_SENTENCE_END = re.compile(r"[.!?¿¡…:\-—\"«]\s*$")


def proper_nouns(subtitles: list[Subtitle]) -> set[str]:
    """Слова, которые ни разу не встречаются со строчной буквы, но бывают с заглавной
    в середине фразы, — скорее всего имена (Jace, Vander, Piltover)."""
    lower_seen, mid_capital = set(), set()
    for sub in subtitles:
        before = ""
        for part, is_word in tokenize(sub.text):
            if is_word:
                w = part.lower()
                if part[0].islower():
                    lower_seen.add(w)
                elif before.strip() and not _SENTENCE_END.search(before):
                    mid_capital.add(w)
            before += part
    return mid_capital - lower_seen


def word_frequencies(subtitles: list[Subtitle]) -> Counter:
    counter = Counter()
    for sub in subtitles:
        counter.update(part.lower() for part, is_word in tokenize(sub.text) if is_word)
    return counter


def contains_word(text: str, word: str) -> bool:
    return any(is_word and part.lower() == word for part, is_word in tokenize(text))


def pick_examples(subtitles: list[Subtitle], word: str, limit: int = 3) -> list[Subtitle]:
    """Фразы с этим словом: сначала «удобной» длины (20–100 символов), без повторов текста."""
    seen, good, other = set(), [], []
    for sub in subtitles:
        key = sub.text.strip().lower()
        if key in seen or not contains_word(sub.text, word):
            continue
        seen.add(key)
        (good if 20 <= len(sub.text) <= 100 else other).append(sub)
    return (good + other)[:limit]


@dataclass(frozen=True)
class Candidate:
    word: str
    count: int
    in_vocab: bool
    translation: Optional[str]
    example: Optional[str]


def candidate_words(
    subtitles: list[Subtitle],
    vocab: dict[str, Optional[str]],     # слово -> перевод (для слов из словаря)
    mode: str = "all",                   # all | new | known
    hide_stopwords: bool = True,
    min_len: int = 2,
    limit: int = 300,
    hide_names: bool = True,
) -> list[Candidate]:
    subtitles = clean_subtitles(subtitles)
    freq = word_frequencies(subtitles)
    names = proper_nouns(subtitles) if hide_names else set()
    result = []
    for word, count in freq.most_common():
        if len(word) < min_len or (hide_stopwords and word in SPANISH_STOPWORDS) or word in names:
            continue
        in_vocab = word in vocab
        if (mode == "new" and in_vocab) or (mode == "known" and not in_vocab):
            continue
        examples = pick_examples(subtitles, word, limit=1)
        result.append(Candidate(word, count, in_vocab, vocab.get(word), examples[0].text if examples else None))
        if len(result) >= limit:
            break
    return result


# ---------- квиз ----------

BLANK = "_____"


@dataclass
class Question:
    kind: str                 # translate | cloze
    word_id: int
    word: str
    prompt: str
    options: list[str]
    answer: str
    context: Optional[str] = None
    example: Optional[dict] = field(default=None)   # {"video_id", "start", "end", "text"}


def make_cloze(text: str, word: str) -> Optional[str]:
    parts = [BLANK if is_word and part.lower() == word else part for part, is_word in tokenize(text)]
    out = "".join(parts)
    return out if BLANK in out else None


def _distractors(correct: str, pool: list[str], k: int, rng: random.Random) -> list[str]:
    seen = {correct.strip().lower()}
    candidates = []
    for p in pool:
        key = (p or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            candidates.append(p.strip())
    return rng.sample(candidates, k) if len(candidates) >= k else []


def build_quiz(cards, examples_by_word: dict, pool, n: int = 10, seed: Optional[int] = None) -> list[Question]:
    """cards / pool — объекты с .id, .word, .translation (pool — весь словарь, для неверных вариантов);
    examples_by_word — word_id -> [пример с .text и др.]."""
    rng = random.Random(seed)
    translations = [p.translation for p in pool if p.translation]
    words = [p.word for p in pool]

    questions = []
    for card in rng.sample(list(cards), len(cards)):
        kinds = []
        if card.translation:
            wrong = _distractors(card.translation, translations, 3, rng)
            if wrong:
                kinds.append(Question(
                    "translate", card.id, card.word,
                    f"Как переводится «{card.word}»?",
                    rng.sample([card.translation.strip()] + wrong, 4), card.translation.strip(),
                ))
        for ex in examples_by_word.get(card.id, []):
            cloze = make_cloze(ex.text, card.word)
            wrong = _distractors(card.word, words, 3, rng)
            if cloze and wrong:
                kinds.append(Question(
                    "cloze", card.id, card.word,
                    "Какое слово пропущено во фразе из фильма?",
                    rng.sample([card.word] + wrong, 4), card.word, context=cloze,
                    example={"video_id": ex.video_id, "start": ex.start, "end": ex.end, "text": ex.text},
                ))
                break
        if kinds:
            questions.append(rng.choice(kinds))
        if len(questions) >= n:
            break
    return questions


# ---------- ввод ответа с допуском опечаток ----------

def edit_distance(a: str, b: str) -> int:
    """Дамерау–Левенштейн (OSA): перестановка соседних букв — одна ошибка ('caminra' ~ 'caminar')."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def allowed_typos(word: str) -> int:
    n = len(word)
    return 0 if n <= 3 else 1 if n <= 7 else 2


def check_answer(given: str, correct: str, other_words=()) -> str:
    """exact — точно; accent — ошибка только в ударениях/ñ; typo — 1–2 опечатки (по длине слова);
    wrong — неверно. accent и typo засчитываются как верный ответ.
    other_words — известные слова: если введено другое существующее слово ('casa' вместо 'cosa'),
    это не опечатка, а ошибка."""
    g = " ".join((given or "").lower().split())
    c = " ".join((correct or "").lower().split())
    if not g:
        return "wrong"
    if g == c:
        return "exact"
    gn, cn = norm_word(g), norm_word(c)
    if gn == cn:
        return "accent"
    if gn in {norm_word(w) for w in other_words}:
        return "wrong"
    if edit_distance(gn, cn) <= allowed_typos(cn):
        return "typo"
    return "wrong"


def is_correct(verdict: str) -> bool:
    return verdict in ("exact", "accent", "typo")


def hint(word: str, revealed: int = 1) -> str:
    """'aquí' -> 'a _ _ _'"""
    return " ".join(ch if i < revealed or not ch.isalpha() else "_" for i, ch in enumerate(word))


# ---------- вводный урок перед просмотром ----------

@dataclass(frozen=True)
class IntroWord:
    word: str
    count: int
    status: str                    # new | learning
    translation: Optional[str]


def intro_words(
    subtitles: list[Subtitle],
    vocab: dict,                   # слово -> VocabEntry (или объект с .status/.translation)
    limit: int = 15,
    min_count: int = 2,
    include_learning: bool = True,
) -> list[IntroWord]:
    """Частые в фильме слова, которые ещё не выучены: новые и (по желанию) те, что в процессе."""
    subtitles = clean_subtitles(subtitles)
    names = proper_nouns(subtitles)
    result = []
    for word, count in word_frequencies(subtitles).most_common():
        if count < min_count:
            break
        if len(word) < 3 or word in SPANISH_STOPWORDS or word in names:
            continue
        entry = vocab.get(word)
        if entry is not None and (entry.status == "mastered" or not include_learning):
            continue
        result.append(IntroWord(word, count, "learning" if entry else "new",
                                entry.translation if entry else None))
        if len(result) >= limit:
            break
    return result
