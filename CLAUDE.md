# video_lang_analyzer

Streamlit app for learning Spanish from films: plays local videos with subtitles,
highlights known/unknown words, builds lessons and study plans from the vocabulary.

## Commands
Always use the project venv (`.venv`, Python 3.12). System `python3` is 3.8 and too old.

```bash
.venv/bin/streamlit run app.py              # run the app (media server starts on 127.0.0.1:8555)
.venv/bin/pytest                            # all tests (~15 s)
.venv/bin/pytest tests/test_study_plan.py   # one file
.venv/bin/pytest --cov --cov-report=term-missing   # coverage
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pyright                           # type check (~6 s; config in pyproject.toml)
```
Setup from scratch: `uv venv --python 3.12 .venv && uv pip install --python .venv -r requirements-dev.txt`.

## Layout
- `app.py` — Streamlit entry point and tabs. UI only, no SQL.
- `lang_analyser/` — core, no Streamlit imports:
  - `repository.py` — **all** SQL; UI goes through these functions only.
  - `db.py` (SQLite schema), `models.py` (dataclasses), `config.py` (paths, `VLA_*` env vars).
  - `subtitles.py` (SRT parsing), `matching.py` (word ↔ vocab matching, normalization),
    `spanish.py` (simplemma lemmatization), `similarity.py` (cross-film phrase search).
  - `translate.py` — word auto-translation via Ollama (`VLA_OLLAMA_URL`, `VLA_OLLAMA_MODEL`, default `qwen3.8:27b`);
    tests pass a fake `post`, never a real model.
  - `lessons.py` (Leitner spaced repetition, quiz — pure functions), `study_plan.py`.
  - `media_server.py` — local HTTP server with Range support (seeking in the player).
  - `player.py` builds the player HTML from `ui/player.html`.
- `ui/` — Streamlit tabs (`lesson.py`, `study_plan.py`, `texts.py`) and HTML templates/components.
- `tests/` — pytest; `conftest.py` puts the repo root on `sys.path`.
- `data/` (gitignored) — `app.db` + uploaded media. `sample_videos/` — demo; only `.srt` is in git.

## Conventions
- Keep logic in `lang_analyser/` as pure, testable functions; Streamlit code stays thin.
- Tests must not touch the real `data/`: `monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")`
  (and `MEDIA_DIR`, `SAMPLE_DIR`, ...) — see the `isolated` fixture in `tests/test_app.py`.
- Add or update tests with every behaviour change; run `pytest` before finishing.
- Code comments, docstrings and UI text are in **Russian**; identifiers in English.
- Videos are stored on disk, the DB holds only (relative) paths, never BLOBs.
- `openai-whisper` is in `requirements.txt` but not imported anywhere; don't install it
  just for dev work (pulls ~2 GB of torch).

## Roadmap
Open tasks live in `TODO.md` (`- [ ]` items). Mark items `[x]` when done.

## Claude hooks (local, `.claude/settings.local.json`)
- SessionStart: injects git status, recent commits and open TODO items.
- PostToolUse: `ruff check --fix` on edited `.py` files; unfixable issues are reported back.
  Auto-format kicks in only after the whole project has been `ruff format`-ed once.
- Stop: runs `pytest` if `.py` files changed; failing tests block finishing (once).
