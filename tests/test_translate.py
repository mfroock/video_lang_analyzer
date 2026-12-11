import json
import urllib.error

import pytest

from lang_analyser import translate


def test_build_messages_puts_film_lines_under_each_word():
    msgs = translate.build_messages({"saber": ["Yo no sé nada.", "¿Sabías eso?"], "casa": []})
    user = msgs[-1]["content"]
    assert msgs[0]["role"] == "system" and "JSON" in msgs[0]["content"]
    assert user.index("- saber") < user.index("Yo no sé nada.") < user.index("- casa")


def test_parse_reply_tolerates_think_fences_lists_and_case():
    text = '<think>hmm {"x": 1}</think>```json\n{"Saber": ["знать", "уметь"], "casa": " дом ", "extra": "x"}\n```'
    assert translate.parse_reply(text, ["saber", "casa", "perro"]) == {"saber": "знать / уметь", "casa": "дом"}
    assert translate.parse_reply("не JSON", ["casa"]) == {}
    assert translate.parse_reply('["a"]', ["casa"]) == {}


def test_translate_words_batches_and_merges():
    calls = []

    def post(url, payload):
        calls.append((url, payload))
        words = [ln[2:] for ln in payload["messages"][-1]["content"].splitlines() if ln.startswith("- ")]
        return {"message": {"content": json.dumps({w: w.upper() for w in words})}}

    got = translate.translate_words({w: [] for w in "abcde"}, url="http://h:1/", model="m", batch=2, post=post)
    assert got == {w: w.upper() for w in "abcde"}
    assert len(calls) == 3 and calls[0][0] == "http://h:1/api/chat"
    assert calls[0][1]["model"] == "m" and calls[0][1]["stream"] is False


def test_translate_words_explains_unreachable_ollama():
    def post(url, payload):
        raise urllib.error.URLError("refused")

    with pytest.raises(translate.TranslateError, match="Ollama недоступна"):
        translate.translate_words({"casa": []}, post=post)


def test_categorize_words_passes_earlier_categories_to_next_batch():
    calls = []

    def post(url, payload):
        user = payload["messages"][-1]["content"]
        calls.append(user)
        words = [ln[2:].split(" (")[0] for ln in user.splitlines() if ln.startswith("- ")]
        return {"message": {"content": json.dumps({w: "Еда" if w in ("pan", "leche") else "семья" for w in words})}}

    got = translate.categorize_words({"pan": "хлеб", "madre": "", "leche": "молоко"}, batch=2, post=post)
    assert got == {"pan": "еда", "madre": "семья", "leche": "еда"}           # к нижнему регистру
    assert "- pan (хлеб)" in calls[0] and "- madre\n" in calls[0] + "\n"
    assert "Уже есть категории: еда, семья" in calls[1]                       # вторая пачка видит прежние темы
