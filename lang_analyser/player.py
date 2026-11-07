"""Сборка HTML плеера из шаблона ui/player.html."""
import json
from . import config
from .matching import AnnotatedSubtitle

TEMPLATE_PATH = config.ROOT / "ui" / "player.html"
PLACEHOLDER = "__PLAYER_DATA__"


def _template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _safe_json(data) -> str:
    # "</script>" внутри субтитров не должен закрыть тег <script>
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def render_player(video_url: str, subtitles: list[AnnotatedSubtitle], highlight_color: str, font_size: int) -> str:
    data = {
        "videoUrl": video_url,
        "highlightColor": highlight_color,
        "fontSize": int(font_size),
        "subtitles": [
            {"start": s.start, "end": s.end, "tokens": [[t, k] for t, k in s.tokens]}
            for s in subtitles
        ],
    }
    return _template().replace(PLACEHOLDER, _safe_json(data))
