"""Running the external programs: yt-dlp, ffmpeg and ffprobe, and checking they are there.

Other modules call run() as tools.run() so tests can replace it."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path

from .errors import WorkflowError


def _failure(message: str, command: list[str]) -> WorkflowError:
    """The error for a command that failed, with a hint where a missing tool is a likely cause."""
    if command[0] == "yt-dlp" and not shutil.which("deno"):
        message += (
            "\nDeno was not found. If this is a YouTube link, current yt-dlp needs Deno (and "
            "yt-dlp-ejs) to read YouTube: brew install deno. See Troubleshooting in the README."
        )
    return WorkflowError(message)


def run(command: list[str], *, capture: bool = False) -> str:
    """Run a shell-free subprocess; never mix stderr/progress into transcript data."""
    display = " ".join(repr(a) if " " in a else a for a in command[:4])
    print(f"    $ {display}{' ...' if len(command) > 4 else ''}", flush=True)
    try:
        if capture:
            result = subprocess.run(
                command,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode:
                detail = (result.stderr or result.stdout).strip()[-1800:]
                raise _failure(f"Command failed ({result.returncode}): {detail}", command)
            return result.stdout
        result = subprocess.run(command, check=False)
        if result.returncode:
            raise _failure(f"Command failed ({result.returncode}): {command[0]}", command)
        return ""
    except FileNotFoundError as exc:
        raise WorkflowError(f"Missing command: {exc.filename}") from exc


# The Homebrew package each tool comes from, for the message that says what to install.
PACKAGES = {"yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg", "ffprobe": "ffmpeg"}


def ensure_tools(needed: Iterable[str]) -> None:
    """Stop early if one of the tools a run needs is not installed."""
    missing = sorted({app for app in needed if not shutil.which(app)})
    if missing:
        packages = sorted({PACKAGES.get(app, app) for app in missing})
        raise WorkflowError(
            f"Install these tools first: {', '.join(missing)}. "
            f"Example: brew install {' '.join(packages)}"
        )


def audio_duration_ms(path: Path) -> int | None:
    """Return the audio length in milliseconds, or None if it can't be read."""
    try:
        output = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture=True,
        )
        return max(0, int(float(output.strip()) * 1000))
    except (WorkflowError, ValueError):
        return None


def audio_title(path: Path) -> str | None:
    """The title in an audio file's own tags, or None if it has none (or can't be read)."""
    try:
        output = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format_tags=title",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture=True,
        )
    except WorkflowError:
        return None
    lines = output.strip().splitlines()
    return lines[0].strip() or None if lines else None
