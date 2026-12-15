"""Getting video details, captions and audio from YouTube through yt-dlp."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import tools
from .errors import WorkflowError
from .files import clean_title, is_valid_file


# The two kinds of YouTube captions.
CAPTION_KINDS = ("manual", "auto")
# Caption track names to look for, best first, for each supported language.
CAPTION_PREFERENCES = {
    "es": ("es", "es-419", "es-MX", "es-US", "es-ES"),
    "ko": ("ko", "ko-KR"),
}
VIDEO_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]+)")


def get_info(url: str, cookie_args: list[str]) -> dict[str, Any]:
    """Fetch the metadata for a single video without downloading it."""
    raw = tools.run(
        ["yt-dlp", "--ignore-config", "--no-playlist", "--no-warnings", "-J", *cookie_args, url],
        capture=True,
    )
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkflowError("yt-dlp returned invalid video metadata JSON") from exc
    if info.get("_type") in ("playlist", "multi_video"):
        raise WorkflowError("URL must identify one video (playlists are not expanded)")
    if not info.get("id"):
        raise WorkflowError("Video ID missing from metadata")
    return info


def select_subtitle(info: dict[str, Any], language: str, kind: str) -> str | None:
    """Select the best existing track for a language, separately for manual and auto."""
    if kind not in CAPTION_KINDS:
        raise WorkflowError(f"Unsupported caption kind: {kind}")
    tracks = info.get("subtitles" if kind == "manual" else "automatic_captions") or {}
    if not isinstance(tracks, dict):
        return None
    if language not in CAPTION_PREFERENCES:
        raise WorkflowError(f"Unsupported language: {language}")
    for target in CAPTION_PREFERENCES[language]:
        for key, formats in tracks.items():
            if key.lower() == target.lower() and formats:
                return key
    for key, formats in tracks.items():
        if key.lower().startswith(language.lower() + "-") and formats:
            return key
    return None


def download_mp3(url: str, folder: Path, cookies: list[str], filename: str) -> Path:
    """Fetch only the audio stream; convert to MP3 without downloading video.

    Existing MP3 files are reused.
    """
    final = folder / filename
    if is_valid_file(final):
        print("    MP3 already downloaded; skipping")
        return final
    # A temporary folder avoids leaving a partial audio.mp3 behind on errors.
    # yt-dlp's -x delegates audio conversion to ffmpeg when needed.
    with tempfile.TemporaryDirectory(prefix="audio_download_", dir=folder) as td:
        base = Path(td)
        tools.run(
            [
                "yt-dlp",
                "--ignore-config",
                "--no-playlist",
                "--no-warnings",
                *cookies,
                "-f",
                "bestaudio/best",
                "--extract-audio",
                "--audio-format",
                "mp3",
                "--audio-quality",
                "192K",
                "--output",
                str(base / "audio.%(ext)s"),
                url,
            ]
        )
        temporary_mp3 = base / "audio.mp3"
        if not is_valid_file(temporary_mp3):
            raise WorkflowError("Audio download completed without audio.mp3")
        temporary_mp3.replace(final)
    return final


def download_youtube_subtitles(
    url: str,
    language_code: str,
    folder: Path,
    cookies: list[str],
    kind: str,
    filename: str,
) -> Path:
    """Download just the selected caption track, with a stable source-specific name."""
    if kind not in CAPTION_KINDS:
        raise WorkflowError(f"Unsupported caption kind: {kind}")
    final = folder / filename
    if is_valid_file(final):
        print(f"    {kind.title()} YouTube captions already downloaded; skipping")
        return final
    with tempfile.TemporaryDirectory(prefix=f"{kind}_subs_", dir=folder) as td:
        base = Path(td)
        # Explicitly disable the opposite caption kind so each output is unambiguous.
        kind_flags = (
            ["--write-subs", "--no-write-auto-subs"]
            if kind == "manual"
            else ["--no-write-subs", "--write-auto-subs"]
        )
        tools.run(
            [
                "yt-dlp",
                "--ignore-config",
                "--no-playlist",
                *cookies,
                "--skip-download",
                *kind_flags,
                "--sub-langs",
                language_code,
                "--sub-format",
                "srt/best",
                "--convert-subs",
                "srt",
                "--output",
                str(base / "source.%(ext)s"),
                url,
            ]
        )
        matches = list(base.glob("source.*.srt"))
        if len(matches) != 1 or not is_valid_file(matches[0]):
            raise WorkflowError(
                f"{kind.title()} YouTube captions were listed but no usable .srt was downloaded"
            )
        shutil.copyfile(matches[0], final)
    return final


def get_playlist_info(url: str, cookies: list[str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Retrieve all playlist entries in playlist order, without downloads."""
    raw = tools.run(
        [
            "yt-dlp",
            "--ignore-config",
            "--flat-playlist",
            "--yes-playlist",
            "--no-warnings",
            "-J",
            *cookies,
            url,
        ],
        capture=True,
    )
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkflowError("yt-dlp returned invalid playlist metadata JSON") from exc
    if info.get("_type") != "playlist" or not isinstance(info.get("entries"), list):
        raise WorkflowError("--playlist/--pl requires a YouTube playlist URL")
    entries = []
    seen = set()
    for entry in info["entries"]:
        if not isinstance(entry, dict):
            continue  # Removed/deleted/unavailable playlist entry.
        video_id = str(entry.get("id") or "").strip()
        if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
            print("    SKIP: playlist entry has no valid video ID", file=sys.stderr)
            continue
        if video_id in seen:
            continue
        seen.add(video_id)
        entries.append(
            {
                "id": video_id,
                "title": clean_title(entry.get("title"), f"Video {video_id}"),
                "url": f"https://www.youtube.com/watch?v={quote(video_id)}",
            }
        )
    if not entries:
        raise WorkflowError("The playlist contains no usable video entries")
    return info, entries


def video_id_from_url(url: str) -> str | None:
    """Return the video ID in a YouTube link, if it has a recognizable one."""
    match = VIDEO_ID_RE.search(url)
    return match.group(1) if match else None
