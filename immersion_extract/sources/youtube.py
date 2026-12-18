"""Getting video details, captions and audio from YouTube through yt-dlp."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .. import tools
from ..errors import WorkflowError
from ..files import clean_title, is_valid_file, save_text_atomic
from ..transcripts.languages import LanguageProfile, base_language
from ..transcripts.subtitles import parse_srt

if TYPE_CHECKING:
    from ..episode import Transcripts
    from ..run_options import Options


# The two kinds of YouTube captions.
CAPTION_KINDS = ("manual", "auto")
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


def _tracks(info: dict[str, Any], kind: str) -> dict[str, Any]:
    """The caption tracks of one kind that have files to download."""
    tracks = info.get("subtitles" if kind == "manual" else "automatic_captions") or {}
    if not isinstance(tracks, dict):
        return {}
    return {key: formats for key, formats in tracks.items() if formats}


def _original_caption(
    info: dict[str, Any], tracks: dict[str, Any], base: str, kind: str
) -> str | None:
    """The track in the language of the video itself, when YouTube makes that clear.

    Automatic captions mark it with "-orig" (as in "ko-orig"). Manual captions don't, so it is
    the track that is named exactly as the video's own language.
    """
    if kind == "auto":
        return next(
            (k for k in tracks if k.lower().endswith("-orig") and base_language(k) == base), None
        )
    spoken = str(info.get("language") or "").lower()
    return next((k for k in tracks if k.lower() == spoken and base_language(k) == base), None)


def plan_captions(
    info: dict[str, Any], profile: LanguageProfile, kind: str
) -> tuple[str | None, str | None]:
    """Choose the caption track to use and, if the profile asks for it, one more to keep.

    The tracks are tried in this order: the profile's own variants, then the language's code,
    then its plain code, then any other track in the same language.
    """
    if kind not in CAPTION_KINDS:
        raise WorkflowError(f"Unsupported caption kind: {kind}")
    tracks = _tracks(info, kind)
    by_lower = {key.lower(): key for key in tracks}
    ranked = [
        by_lower[code.lower()]
        for code in dict.fromkeys((*profile.caption_variants, profile.youtube_code, profile.base))
        if code.lower() in by_lower
    ]
    ranked += [k for k in tracks if base_language(k) == profile.base and k not in ranked]
    original = _original_caption(info, tracks, profile.base, kind)
    chosen = original if profile.prefer_original and original else next(iter(ranked), None)
    extra = None
    if profile.save_both and chosen:
        other = original if chosen != original else next((k for k in ranked if k != original), None)
        extra = other if other != chosen else None
    return chosen, extra


def select_subtitle(info: dict[str, Any], profile: LanguageProfile, kind: str) -> str | None:
    """Select the best existing track for a language, separately for manual and auto."""
    return plan_captions(info, profile, kind)[0]


def caption_hint(info: dict[str, Any], profile: LanguageProfile) -> str | None:
    """A message for when a video has captions but none in the language that was asked for."""
    if any(select_subtitle(info, profile, kind) for kind in CAPTION_KINDS):
        return None
    # Automatic captions are offered in about a hundred languages, so only list the manual
    # tracks and the video's own language.
    available = sorted(
        {*_tracks(info, "manual")}
        | {key for key in _tracks(info, "auto") if key.lower().endswith("-orig")}
    )
    if not available:
        return None
    return (
        f'No captions in "{profile.code}". This video has: {", ".join(available)}. If YouTube '
        f"uses a different code for it, set youtube_code under [languages.{profile.code}] "
        "in config.ini."
    )


def spoken_languages(info: dict[str, Any]) -> set[str]:
    """The languages the video's audio seems to be in, as base codes; empty if unknown."""
    audio = [
        f
        for f in info.get("formats") or []
        if isinstance(f, dict)
        and f.get("vcodec") == "none"
        and f.get("acodec") not in (None, "none")
    ]
    originals = {
        base_language(str(f["language"]))
        for f in audio
        if f.get("language") and "original" in str(f.get("format_note") or "").lower()
    }
    if originals:
        return originals
    found = {base_language(str(info["language"]))} if info.get("language") else set()
    found |= {
        base_language(key)
        for key in (info.get("automatic_captions") or {})
        if str(key).lower().endswith("-orig")
    }
    return found or {base_language(str(f["language"])) for f in audio if f.get("language")}


def language_mismatch(info: dict[str, Any], profile: LanguageProfile) -> str | None:
    """What to say when the video's audio seems to be in another language, else None."""
    spoken = spoken_languages(info)
    if not spoken or profile.base in spoken:
        return None
    return f'seems to be in {", ".join(sorted(spoken))}, not "{profile.code}"'


def language_warning(info: dict[str, Any], profile: LanguageProfile) -> str | None:
    """A note for when the video is processed although its audio seems to be in another language."""
    mismatch = language_mismatch(info, profile)
    if not mismatch:
        return None
    return f"Note: this video {mismatch}. The transcript may not be in the language you asked for."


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
                # The video's own audio, not a dubbed track, when YouTube says which that is.
                "bestaudio[format_note*=original]/bestaudio/best",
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


def _fetch_track(
    url: str, kind: str, code: str, saved: Path, extras_dir: Path, options: Options
) -> None:
    """Download one caption track to `saved`, replacing a file saved from a different track."""
    track_file = saved.with_suffix(".track")
    if is_valid_file(saved) and (
        not track_file.is_file() or track_file.read_text(encoding="utf-8") != code
    ):
        saved.unlink()  # saved from a different variant, or before variants were recorded
    download_youtube_subtitles(url, code, extras_dir, options.cookies, kind, saved.name)
    save_text_atomic(track_file, code)


def collect_captions(
    found: Transcripts, url: str, info: dict[str, Any], extras_dir: Path, options: Options
) -> None:
    """Download and check the manual and automatic YouTube captions, adding what is found."""
    for kind in CAPTION_KINDS:
        code, extra = plan_captions(info, options.profile, kind)
        saved = extras_dir / f"{kind}.srt"
        if code is None and not is_valid_file(saved):
            found.sources[kind] = {"status": "not_available"}
            continue
        try:
            if code is not None:
                _fetch_track(url, kind, code, saved, extras_dir, options)
                print(f"    Captions [{kind}]: {code}", flush=True)
            cues = parse_srt(saved.read_text(encoding="utf-8-sig"), cleanup=options.profile.cleanup)
            found.add(kind, cues)
        except Exception as exc:
            found.fail(kind, exc)
            continue
        if extra:  # kept for reference; not checked or used for the import
            try:
                other = extras_dir / f"{kind}.{extra}.srt"
                download_youtube_subtitles(
                    url, extra, extras_dir, options.cookies, kind, other.name
                )
                print(f"    Also saved [{kind}]: {extra}", flush=True)
            except Exception as exc:
                print(f"    Could not save the {extra} captions: {exc}", file=sys.stderr)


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
                "url": watch_link(video_id),
            }
        )
    if not entries:
        raise WorkflowError("The playlist contains no usable video entries")
    return info, entries


def watch_link(video_id: str) -> str:
    """The plain YouTube link for a video ID."""
    return f"https://www.youtube.com/watch?v={quote(video_id)}"


def video_id_from_url(url: str) -> str | None:
    """Return the video ID in a YouTube link, if it has a recognizable one."""
    match = VIDEO_ID_RE.search(url)
    return match.group(1) if match else None
