from dataclasses import dataclass
from typing import Optional

STATUSES = ("learning", "mastered")


@dataclass(frozen=True)
class Video:
    id: int
    title: str
    file_path: str          # относительно корня проекта, если файл внутри него
    language: str
    is_sample: bool
    created_at: str
    subtitle_count: int = 0


@dataclass(frozen=True)
class Subtitle:
    position: int
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class VocabEntry:
    id: int
    word: str
    translation: Optional[str]
    status: str
    added_at: str
    box: int = 1
    due_at: Optional[str] = None
    correct_count: int = 0
    wrong_count: int = 0


@dataclass(frozen=True)
class Example:
    word_id: int
    video_id: int
    video_title: str
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Deck:
    id: int
    name: str
    video_id: Optional[int]
    created_at: str
    word_count: int = 0
    due_count: int = 0


@dataclass(frozen=True)
class Text:
    id: int
    title: str
    body: str
    language: str
    is_sample: bool
    created_at: str
