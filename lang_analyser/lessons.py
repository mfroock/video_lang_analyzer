"""Логика уроков: интервальные повторения (Лейтнер), слова фильма, генерация квиза.

Только чистые функции — без БД и Streamlit, чтобы их легко было тестировать.
"""
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from .matching import tokenize
from .models import Subtitle

# ---------- интервальные повторения ----------

MAX_BOX = 5
INTERVAL_DAYS = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}   # коробка -> через сколько дней повторить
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
    good — следующая коробка. В последней коробке слово считается выученным."""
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

    status = "mastered" if new_box >= MAX_BOX else "learning"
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
) -> list[Candidate]:
    freq = word_frequencies(subtitles)
    result = []
    for word, count in freq.most_common():
        if len(word) < min_len or (hide_stopwords and word in SPANISH_STOPWORDS):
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
