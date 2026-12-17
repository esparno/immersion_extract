"""Small helpers for names, timestamps and files."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import WorkflowError


MIB = 1024 * 1024
AUDIO_SUFFIXES = (".mp3", ".m4a")  # the audio files an episode can have
MAX_AUDIO_BYTES = 200 * MIB  # LingQ's import page refuses audio files larger than this
MAX_NAME_LENGTH = 88  # longest folder name made from a title (episode file names are shorter)
UNTITLED_VIDEO = "Untitled Video"
REPORT_FILE = "report.json"  # an episode's report, and a run's summary
BULK_FOLDER = "LingQ_Bulk_Import"
EXTRAS_FOLDER = "Extras"


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string, for reports."""
    return datetime.now(timezone.utc).isoformat()


def is_valid_file(path: Path) -> bool:
    """Return True if the path is a file that is not empty."""
    return path.is_file() and path.stat().st_size > 0


def safe_name(text: str) -> str:
    """Make text safe to use in a file name, without shortening it."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[/\\\x00-\x1f:<>|?*\"]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" .")


def slug(text: str) -> str:
    """Turn a title into a safe folder name of up to MAX_NAME_LENGTH characters."""
    return safe_name(text)[:MAX_NAME_LENGTH].rstrip(" .") or "Untitled"


def clean_title(title: object, default: str) -> str:
    """Return a title with its whitespace tidied, or the default if it has no text."""
    return " ".join(str(title or default).split())


def save_text_atomic(path: Path, content: str) -> None:
    """Write a file in one step, so an interruption can't leave it half written."""
    temp = path.with_suffix(path.suffix + ".partial")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Save a report or index as formatted JSON."""
    save_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def read_saved_json(path: Path) -> dict[str, Any]:
    """Read a JSON file from an earlier run, or return nothing if there isn't one."""
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected an object")
    except (ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read {path}: {exc}") from exc
    return value


def episode_dirs(folder: Path, layout: str, stem: str) -> tuple[Path, Path]:
    """Where an episode's MP3/SRT go, and where its other files (such as its report) are kept."""
    if layout == "bulk":
        return folder / BULK_FOLDER, folder / EXTRAS_FOLDER / stem
    return folder / stem, folder / stem / EXTRAS_FOLDER
