"""Начальные (моковые) данные: видео из sample_videos/ и словарь sample_words.txt.

Сидинг выполняется один раз — флаг в app_meta. Если пользователь удалит демо-видео,
при следующем запуске оно не вернётся.
"""
import re
from pathlib import Path

from . import config, repository
from .lessons import word_frequencies
from .subtitles import parse_srt, parse_vocab_entries

SEED_FLAG = "seeded"


def title_from_filename(stem: str) -> str:
    """'arcane_season_1_01' -> 'Arcane — сезон 1, серия 1'; иначе просто 'Some file'."""
    m = re.fullmatch(r"(.+?)_season_(\d+)_(\d+)", stem, flags=re.IGNORECASE)
    if m:
        name = m.group(1).replace("_", " ").strip().title()
        return f"{name} — сезон {int(m.group(2))}, серия {int(m.group(3))}"
    return stem.replace("_", " ").strip().capitalize()


def find_sample_videos(sample_dir: Path) -> list[tuple[Path, Path | None]]:
    if not sample_dir.is_dir():
        return []
    videos = sorted(p for p in sample_dir.iterdir() if p.suffix.lower() in config.VIDEO_EXTENSIONS)
    return [(v, v.with_suffix(".srt") if v.with_suffix(".srt").exists() else None) for v in videos]


def seed(conn, sample_dir: Path | None = None, vocab_file: Path | None = None) -> bool:
    """Заполняет пустую БД демо-данными. Возвращает True, если сидинг был выполнен сейчас."""
    if repository.get_meta(conn, SEED_FLAG):
        return False

    sample_dir = Path(sample_dir or config.SAMPLE_DIR)
    vocab_file = Path(vocab_file or config.SAMPLE_VOCAB)

    for video_path, srt_path in find_sample_videos(sample_dir):
        video_id = repository.add_video(conn, title_from_filename(video_path.stem), video_path, is_sample=True)
        if srt_path:
            repository.replace_subtitles(conn, video_id, parse_srt(srt_path.read_text(encoding="utf-8-sig")))

    if vocab_file.exists():
        repository.import_words(conn, parse_vocab_entries(vocab_file.read_text(encoding="utf-8-sig")))

    repository.set_meta(conn, SEED_FLAG, "1")
    return True


TEXTS_SEED_FLAG = "seeded_texts"

SAMPLE_TEXT_TITLE = "Una noche en las calles (демо)"
SAMPLE_TEXT = """Era una noche fría en las calles de la ciudad. Cuatro amigos caminaban sin hacer ruido.
—¿Qué estamos haciendo aquí? —preguntó el más pequeño.
—Tranquilo. Nadie nos va a ver —dijo su hermano—. ¡Por aquí!
Bajaron por una escalera vieja. Abajo todo estaba oscuro y olía a humo.
—Nunca debimos ir allá —pensó él, pero no dijo nada.
De pronto escucharon pasos. Alguien gritó: «¡Oigan, abran la puerta!»
—¿Todos están bien? —preguntó la hermana mayor.
Al final todos volvieron a casa. Teníamos un trato: nadie habla de esta noche.
"""


def seed_texts(conn) -> bool:
    """Демо-текст для вкладки «Тексты» — с фразами, которые звучат в демо-сериях."""
    if repository.get_meta(conn, TEXTS_SEED_FLAG):
        return False
    repository.add_text(conn, SAMPLE_TEXT_TITLE, SAMPLE_TEXT, is_sample=True)
    repository.set_meta(conn, TEXTS_SEED_FLAG, "1")
    return True


LESSONS_SEED_FLAG = "seeded_lessons"


def seed_lessons(conn) -> bool:
    """Демо-наборы карточек: для каждого демо-видео — слова словаря, которые в нём звучат.
    Отдельный флаг, чтобы это сработало и на БД, созданной до появления уроков."""
    if repository.get_meta(conn, LESSONS_SEED_FLAG):
        return False
    vocab = {e.word: e.translation for e in repository.list_vocabulary(conn)}
    for video in repository.list_videos(conn):
        if not video.is_sample:
            continue
        freq = word_frequencies(repository.get_subtitles(conn, video.id))
        words = [w for w in vocab if w in freq]
        if words:
            repository.create_cards_from_video(
                conn, video.id, [(w, vocab[w]) for w in words], deck_name=video.title,
            )
    repository.set_meta(conn, LESSONS_SEED_FLAG, "1")
    return True
