"""Поиск похожих фраз между фильмами: TF-IDF по словам + косинусная близость.

Чистая логика, без БД и Streamlit. Индекс строится по всем субтитрам библиотеки.
"""
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Optional

from .lessons import SPANISH_STOPWORDS
from .matching import norm_word, tokenize

NOISE_REPEATS = 5      # фраза, повторённая в одном видео столько раз, — мусор (галлюцинации Whisper и т.п.)
MIN_SCORE = 0.5
MIN_SHARED = 2         # минимум общих значимых слов (если фразы не совпадают целиком)

_STOP = frozenset(norm_word(w) for w in SPANISH_STOPWORDS)


def terms_of(text: str) -> list[str]:
    return [norm_word(part) for part, is_word in tokenize(text) if is_word]


def norm_text(text: str) -> str:
    return " ".join(terms_of(text))


@dataclass(frozen=True)
class Phrase:
    video_id: int
    video_title: str
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Match:
    phrase: Phrase
    score: float
    tokens: list            # [(кусок текста, общее ли это слово с запросом)]


class PhraseIndex:
    def __init__(self, phrases: list[Phrase], noise_repeats: int = NOISE_REPEATS):
        repeats = Counter((p.video_id, norm_text(p.text)) for p in phrases)
        # мусорная в одном видео фраза считается мусором везде
        self.noise = {nt for (_, nt), n in repeats.items() if n >= noise_repeats}

        self.docs: list[Phrase] = []
        self.norm: list[str] = []
        tfs: list[Counter] = []
        for p in phrases:
            nt = norm_text(p.text)
            if not nt or nt in self.noise:
                continue
            self.docs.append(p)
            self.norm.append(nt)
            tfs.append(Counter(nt.split()))

        df = Counter(t for tf in tfs for t in tf)
        n = len(tfs)
        self.idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
        self.vectors = [self._vector(tf) for tf in tfs]

        self.postings: dict[str, list[int]] = defaultdict(list)   # только значимые слова
        self.word_docs: dict[str, list[int]] = defaultdict(list)  # все слова — для «где звучит слово»
        for i, tf in enumerate(tfs):
            for t in tf:
                self.word_docs[t].append(i)
                if t not in _STOP:
                    self.postings[t].append(i)

    def _vector(self, tf: Counter) -> dict[str, float]:
        vec = {t: (1 + math.log(c)) * self.idf.get(t, 1.0) for t, c in tf.items()}
        norm = math.sqrt(sum(w * w for w in vec.values())) or 1.0
        return {t: w / norm for t, w in vec.items()}

    def is_noise(self, text: str) -> bool:
        return norm_text(text) in self.noise

    def similar(self, text: str, exclude_video: Optional[int] = None, limit: int = 3,
                min_score: float = MIN_SCORE, min_shared: int = MIN_SHARED) -> list[Match]:
        nt = norm_text(text)
        if not nt or nt in self.noise:
            return []
        q_terms = Counter(nt.split())
        q_vec = self._vector(q_terms)
        q_content = {t for t in q_terms if t not in _STOP}

        candidates = {i for t in q_content for i in self.postings.get(t, ())}
        scored = []
        for i in candidates:
            doc = self.docs[i]
            if exclude_video is not None and doc.video_id == exclude_video:
                continue
            vec = self.vectors[i]
            shared = q_content & vec.keys()
            exact = self.norm[i] == nt
            if not exact and len(shared) < min_shared:
                continue
            score = 1.0 if exact else sum(w * vec.get(t, 0.0) for t, w in q_vec.items())
            if score >= min_score:
                scored.append((score, i, shared))

        scored.sort(key=lambda x: (-x[0], self.docs[x[1]].video_id, self.docs[x[1]].start))
        result, seen = [], set()
        for score, i, shared in scored:
            doc = self.docs[i]
            key = (doc.video_id, self.norm[i])        # одна и та же фраза в фильме — один раз
            if key in seen:
                continue
            seen.add(key)
            tokens = [(part, is_word and norm_word(part) in shared) for part, is_word in tokenize(doc.text)]
            result.append(Match(doc, round(score, 3), tokens))
            if len(result) >= limit:
                break
        return result

    def has_word(self, word: str) -> bool:
        return norm_word(word) in self.word_docs

    def occurrences(self, word: str, limit: int = 5) -> list[Match]:
        """Фразы из фильмов с этим словом: без повторов текста, фразы «удобной» длины первыми,
        по очереди из разных фильмов."""
        key = norm_word(word)
        by_video: dict[int, list[int]] = defaultdict(list)
        seen = set()
        for i in sorted(self.word_docs.get(key, ()),
                        key=lambda i: (not 15 <= len(self.docs[i].text) <= 100, self.docs[i].start)):
            if self.norm[i] in seen:
                continue
            seen.add(self.norm[i])
            by_video[self.docs[i].video_id].append(i)
        picked, queues = [], [q for _, q in sorted(by_video.items())]
        while queues and len(picked) < limit:
            for q in list(queues):
                if q and len(picked) < limit:
                    picked.append(q.pop(0))
                if not q:
                    queues.remove(q)
        result = []
        for i in picked:
            doc = self.docs[i]
            tokens = [(part, is_word and norm_word(part) == key) for part, is_word in tokenize(doc.text)]
            result.append(Match(doc, 1.0, tokens))
        return result

    def occurrence_count(self, word: str) -> int:
        return len(self.word_docs.get(norm_word(word), ()))
