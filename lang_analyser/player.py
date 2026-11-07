"""Сборка HTML плеера из шаблона ui/player.html."""
import json
from typing import Callable, Optional

from . import config
from .matching import AnnotatedSubtitle
from .similarity import Match
from .texts import TextAnalysis

TEMPLATE_PATH = config.ROOT / "ui" / "player.html"
READER_TEMPLATE_PATH = config.ROOT / "ui" / "text_reader.html"
PLACEHOLDER = "__PLAYER_DATA__"
READER_PLACEHOLDER = "__READER_DATA__"


def _template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _safe_json(data) -> str:
    # "</script>" внутри субтитров не должен закрыть тег <script>
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def _match_json(m: Match, video_url_for: Callable[[int], str]) -> dict:
    p = m.phrase
    return {
        "videoId": p.video_id, "videoUrl": video_url_for(p.video_id), "title": p.video_title,
        "start": p.start, "end": p.end, "score": m.score,
        "tokens": [[t, shared] for t, shared in m.tokens],
    }


def render_player(
    video_url: str,
    subtitles: list[AnnotatedSubtitle],
    highlight_color: str,
    font_size: int,
    similar: Optional[list[list[Match]]] = None,          # similar[i] — похожие фразы для subtitles[i]
    video_url_for: Optional[Callable[[int], str]] = None,
    start_time: Optional[float] = None,                    # открыть видео сразу на этом месте
) -> str:
    items = []
    for i, s in enumerate(subtitles):
        item = {"start": s.start, "end": s.end, "tokens": [[t, k] for t, k in s.tokens]}
        if similar and similar[i] and video_url_for:
            item["similar"] = [_match_json(m, video_url_for) for m in similar[i]]
        items.append(item)
    data = {
        "videoUrl": video_url,
        "highlightColor": highlight_color,
        "fontSize": int(font_size),
        "subtitles": items,
        "startTime": start_time,
    }
    return _template().replace(PLACEHOLDER, _safe_json(data))


def render_text_reader(analysis: TextAnalysis, highlight_color: str, font_size: int,
                       video_url_for: Callable[[int], str], app_url: str) -> str:
    data = {
        "highlightColor": highlight_color,
        "fontSize": int(font_size),
        "appUrl": app_url,
        "sentences": [
            {"tokens": [[t, key, known] for t, key, known in s.tokens],
             "similar": [_match_json(m, video_url_for) for m in s.similar]}
            for s in analysis.sentences
        ],
        "occ": {
            key: {"count": analysis.counts.get(key, len(items)),
                  "items": [_match_json(m, video_url_for) for m in items]}
            for key, items in analysis.occurrences.items()
        },
    }
    return READER_TEMPLATE_PATH.read_text(encoding="utf-8").replace(READER_PLACEHOLDER, _safe_json(data))
