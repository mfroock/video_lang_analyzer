"""Разбор испанского текста: какие слова и предложения звучат в фильмах библиотеки."""
import re
from dataclasses import dataclass, field

from .lessons import SPANISH_STOPWORDS
from .matching import norm_word, tokenize
from .similarity import Match, PhraseIndex

# Предложение заканчивается на . ! ? … (с кавычками/скобками после) или переводом строки.
_SENT_END = re.compile(r"[.!?…]+[\"»”')\]]*(?=\s|$)|\n+")
_STOP = frozenset(norm_word(w) for w in SPANISH_STOPWORDS)


def split_sentences(text: str) -> list[str]:
    """Режет текст на куски без потерь: ''.join(result) == text."""
    parts, start = [], 0
    for m in _SENT_END.finditer(text):
        end = m.end()
        # пробелы после конца предложения прилипают к нему
        while end < len(text) and text[end] in " \t":
            end += 1
        parts.append(text[start:end])
        start = end
    if start < len(text):
        parts.append(text[start:])
    return [p for p in parts if p]


@dataclass
class Sentence:
    tokens: list            # [(кусок, ключ слова | None, знакомое ли)]
    similar: list[Match] = field(default_factory=list)


@dataclass
class TextAnalysis:
    sentences: list[Sentence]
    occurrences: dict[str, list[Match]]     # ключ слова -> где оно звучит
    counts: dict[str, int]                  # ключ слова -> сколько раз в фильмах
    words_in_films: int = 0
    known_in_text: int = 0
    sentences_with_similar: int = 0


def analyze_text(body: str, index: PhraseIndex, vocab: set[str], highlight_all: bool = False,
                 occ_limit: int = 5, sim_limit: int = 3) -> TextAnalysis:
    """vocab — слова словаря (нижний регистр). Подсвечиваем слова словаря, которые звучат в фильмах;
    с highlight_all — ещё и все значимые слова, которые звучат в фильмах."""
    vocab_norm = {norm_word(w) for w in vocab}
    occurrences, counts = {}, {}
    sentences = []
    known_keys, film_keys = set(), set()

    for chunk in split_sentences(body):
        tokens = []
        for part, is_word in tokenize(chunk):
            if not is_word:
                tokens.append((part, None, False))
                continue
            key = norm_word(part)
            known = key in vocab_norm
            if known:
                known_keys.add(key)
            eligible = known or (highlight_all and key not in _STOP and len(key) > 2)
            if eligible and key not in occurrences:
                occurrences[key] = index.occurrences(key, limit=occ_limit)
                counts[key] = index.occurrence_count(key)
            if eligible and occurrences.get(key):
                film_keys.add(key)
                tokens.append((part, key, known))
            else:
                tokens.append((part, None, known))
        sentences.append(Sentence(tokens))

    for s in sentences:
        text = "".join(t for t, _, _ in s.tokens)
        content_words = {norm_word(t) for t, _, _ in s.tokens if t.strip() and t[0].isalpha()} - _STOP
        if content_words:   # одно значимое слово — найдётся только точное совпадение фразы
            s.similar = index.similar(text, limit=sim_limit)

    occurrences = {k: v for k, v in occurrences.items() if v}
    return TextAnalysis(
        sentences, occurrences, {k: counts[k] for k in occurrences},
        words_in_films=len(film_keys), known_in_text=len(known_keys),
        sentences_with_similar=sum(1 for s in sentences if s.similar),
    )
