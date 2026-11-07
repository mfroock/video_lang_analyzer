"""Сопоставление слов субтитров со словарём (раньше это делалось в JS плеера).

Здесь же позже появится лемматизация (spaCy): достаточно будет нормализовать слово
перед проверкой `in vocab`.
"""
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .models import Subtitle

# Разбиение без потерь: нечётные элементы — слова (только буквы), чётные — всё между ними.
_WORD_SPLIT = re.compile(r"([^\W\d_]+)")


@dataclass(frozen=True)
class AnnotatedSubtitle:
    start: float
    end: float
    tokens: list[tuple[str, bool]]   # (кусок текста, знакомое ли слово)

    @property
    def known_words(self) -> list[str]:
        seen = []
        for text, known in self.tokens:
            w = text.lower()
            if known and w not in seen:
                seen.append(w)
        return seen


def norm_word(word: str) -> str:
    """'Qué' -> 'que': нижний регистр и без диакритики (ñ тоже станет n — для сравнения это ок)."""
    decomposed = unicodedata.normalize("NFD", word.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def tokenize(text: str) -> list[tuple[str, bool]]:
    """-> [(кусок, is_word)]; ''.join(кусков) == text."""
    parts = _WORD_SPLIT.split(text)
    return [(p, i % 2 == 1) for i, p in enumerate(parts) if p]


def annotate(subtitles: list[Subtitle], vocab: set[str]) -> list[AnnotatedSubtitle]:
    result = []
    for sub in subtitles:
        tokens = [(part, is_word and part.lower() in vocab) for part, is_word in tokenize(sub.text)]
        result.append(AnnotatedSubtitle(sub.start, sub.end, tokens))
    return result


def known_word_stats(annotated: list[AnnotatedSubtitle]) -> Counter:
    """Сколько раз каждое знакомое слово встречается в видео."""
    counter = Counter()
    for sub in annotated:
        counter.update(text.lower() for text, known in sub.tokens if known)
    return counter
