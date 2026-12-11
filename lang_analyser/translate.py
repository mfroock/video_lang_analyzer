"""Автоперевод испанских слов на русский локальной моделью (Qwen через Ollama).

Модели передаются фразы из субтитров, где встречается слово, — перевод подбирается по смыслу в фильме.
"""
import json
import re
import urllib.error
import urllib.request
from typing import Callable, Optional

from . import config

SYSTEM = (
    "Ты переводчик испанского для русскоязычного ученика. Для каждого испанского слова дай короткий "
    "русский перевод (1–3 варианта через « / »), подходящий по смыслу к фразам из фильма. "
    "Слово дано в словарной форме (глагол — инфинитив) — переводи именно её. "
    'Ответь только JSON-объектом {"слово": "перевод", ...} со всеми словами из запроса.'
)


class TranslateError(RuntimeError):
    pass


def build_messages(items: dict[str, list[str]], max_lines: int = 3) -> list[dict]:
    """items — слово -> фразы из субтитров с ним."""
    lines = []
    for word, ctx in items.items():
        lines.append(f"- {word}")
        lines += [f"    «{c.strip()[:200]}»" for c in ctx[:max_lines]]
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Слова и фразы из фильма:\n" + "\n".join(lines)}]


def parse_reply(text: str, words) -> dict[str, str]:
    """JSON из ответа модели -> {слово: перевод} только для запрошенных слов (регистр не важен)."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    got = {str(k).strip().lower(): v for k, v in data.items()}
    out = {}
    for w in words:
        v = got.get(w.lower())
        if isinstance(v, list):
            v = " / ".join(map(str, v))
        if isinstance(v, str) and v.strip():
            out[w] = v.strip()
    return out


def _post(url: str, payload: dict, timeout: float = 300) -> dict:
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def translate_words(items: dict[str, list[str]], url: Optional[str] = None, model: Optional[str] = None,
                    batch: int = 20, post: Callable[[str, dict], dict] = _post) -> dict[str, str]:
    """Переводит слова пачками через Ollama /api/chat. Не переведённые моделью слова в ответ не попадают."""
    url = (url or config.OLLAMA_URL).rstrip("/") + "/api/chat"
    model = model or config.OLLAMA_MODEL
    words = list(items)
    out: dict[str, str] = {}
    for i in range(0, len(words), batch):
        chunk = {w: items[w] for w in words[i:i + batch]}
        payload = {"model": model, "messages": build_messages(chunk), "stream": False, "format": "json",
                   "think": False, "options": {"temperature": 0.2}}
        try:
            reply = post(url, payload)
        except urllib.error.HTTPError as e:
            raise TranslateError(f"Ollama ответила ошибкой {e.code}: {e.read().decode(errors='replace')[:200]}") from e
        except (urllib.error.URLError, OSError) as e:
            raise TranslateError(f"Ollama недоступна ({url}): {e}. Запущена ли `ollama serve` "
                                 f"и скачана ли модель `{model}`?") from e
        out.update(parse_reply(reply.get("message", {}).get("content", ""), chunk))
    return out
