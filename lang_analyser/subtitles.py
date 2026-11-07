"""Парсинг субтитров (SRT) и словаря — чистые функции без зависимости от Streamlit."""
import re

_TIME = r"\d{2}:\d{2}:\d{2}[,.]\d{3}"
# Блок заканчивается там, где начинается следующий блок (номер + таймкод) или конец текста.
# Требование таймкода после номера не даёт обрезать фразы, где строка начинается с числа ("20 años").
SRT_PATTERN = re.compile(
    rf"(\d+)[ \t]*\n({_TIME}) --> ({_TIME})[^\n]*\n([\s\S]*?)(?=\n\s*\d+[ \t]*\n{_TIME}|\Z)"
)


def to_seconds(t_str):
    """'01:02:03,456' -> 3723.456"""
    h, m, s = t_str.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_srt(srt_text):
    """Возвращает список {"start", "end", "text"} из текста SRT-файла."""
    text = srt_text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    subtitles = []
    for _, start, end, body in SRT_PATTERN.findall(text):
        subtitles.append({
            "start": to_seconds(start),
            "end": to_seconds(end),
            "text": " ".join(line.strip() for line in body.strip().split("\n") if line.strip()),
        })
    return subtitles


def parse_vocab_entries(vocab_text):
    """Строки вида 'palabra - перевод' -> список (слово в нижнем регистре, перевод или None)."""
    entries = []
    for line in vocab_text.lstrip("﻿").splitlines():
        word, _, translation = line.partition("-")
        word = word.strip().lower()
        if word:
            entries.append((word, translation.strip() or None))
    return entries


def parse_vocab(vocab_text):
    """Только множество слов (без переводов)."""
    return {word for word, _ in parse_vocab_entries(vocab_text)}
