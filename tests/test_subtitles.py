import os

import pytest

from lang_analyser.subtitles import parse_srt, parse_vocab, to_seconds

SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,500
Hola, ¿cómo estás?

2
00:00:04,000 --> 00:00:06,000
Vamos a la casa
de mi amigo.

3
00:01:02,250 --> 00:01:05,000
Adiós.
"""


@pytest.mark.parametrize("value, expected", [
    ("00:00:00,000", 0.0),
    ("00:00:01,500", 1.5),
    ("00:01:02.250", 62.25),
    ("01:02:03,456", 3723.456),
])
def test_to_seconds(value, expected):
    assert to_seconds(value) == pytest.approx(expected)


def test_parse_srt_basic():
    subs = parse_srt(SAMPLE_SRT)
    assert len(subs) == 3
    assert subs[0] == {"start": 1.0, "end": 3.5, "text": "Hola, ¿cómo estás?"}
    assert subs[2]["start"] == pytest.approx(62.25)


def test_parse_srt_joins_multiline_text():
    subs = parse_srt(SAMPLE_SRT)
    assert subs[1]["text"] == "Vamos a la casa de mi amigo."


def test_parse_srt_crlf_line_endings():
    subs = parse_srt(SAMPLE_SRT.replace("\n", "\r\n"))
    assert len(subs) == 3
    assert subs[1]["text"] == "Vamos a la casa de mi amigo."
    assert all("\r" not in s["text"] for s in subs)


def test_parse_srt_with_bom():
    assert len(parse_srt("﻿" + SAMPLE_SRT)) == 3


def test_parse_srt_text_line_starting_with_number_is_not_split():
    srt = (
        "1\n00:00:01,000 --> 00:00:02,000\nTengo\n20 años\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nBien\n"
    )
    subs = parse_srt(srt)
    assert [s["text"] for s in subs] == ["Tengo 20 años", "Bien"]


def test_parse_srt_dot_milliseconds_and_position_tags():
    srt = "1\n00:00:01.000 --> 00:00:02.000 X1:0 X2:100\nTexto\n"
    assert parse_srt(srt) == [{"start": 1.0, "end": 2.0, "text": "Texto"}]


def test_parse_srt_no_trailing_newline():
    subs = parse_srt("1\n00:00:01,000 --> 00:00:02,000\nFin")
    assert subs[0]["text"] == "Fin"


@pytest.mark.parametrize("text", ["", "   \n\n", "просто текст без таймкодов"])
def test_parse_srt_empty_or_invalid(text):
    assert parse_srt(text) == []


def test_parse_vocab_strips_translation_and_lowercases():
    text = "antes - раньше / прежде\nAquí - здесь\nCaminar - ходить / гулять"
    assert parse_vocab(text) == {"antes", "aquí", "caminar"}


def test_parse_vocab_skips_blank_lines_and_dedupes():
    text = "casa - дом\n\n   \ncasa - дом\nCASA\n"
    assert parse_vocab(text) == {"casa"}


def test_parse_vocab_crlf_and_bom():
    text = "﻿antes - раньше\r\naquí - здесь\r\n"
    assert parse_vocab(text) == {"antes", "aquí"}


def test_parse_vocab_line_without_translation():
    assert parse_vocab("mirar") == {"mirar"}


def test_parse_vocab_ignores_line_with_only_dash():
    assert parse_vocab(" - перевод без слова") == set()


def test_parse_vocab_sample_file():
    path = os.path.join(os.path.dirname(__file__), "..", "sample_words.txt")
    with open(path, encoding="utf-8-sig") as f:
        words = parse_vocab(f.read())
    assert {"antes", "caminar", "mirar"} <= words
    assert all(w == w.lower() and w == w.strip() and "-" not in w for w in words)
