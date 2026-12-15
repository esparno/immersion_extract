#!/usr/bin/env python3
"""Download YouTube audio, captions and produce LingQ-ready SRT/TXT transcripts.

Python 3 standard library only. External tools: yt-dlp, ffmpeg, MacWhisper Pro CLI (mw).
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

DEFAULT_MODELS = {
    "ko": "qwen3-asr:qwen3-asr-1.7b",
    "es": "parakeet-pro:nvidia_parakeet-v3",
}
TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})[,\.](\d{3})$")
SRT_TIME_RE = re.compile(
    r"^(\d{2,}):(\d{2}):(\d{2})[,\.](\d{3})\s*-->\s*"
    r"(\d{2,}):(\d{2}):(\d{2})[,\.](\d{3})(?:\s+.*)?$"
)
# These are *labels*, not naturally spoken text. Don't strip general words or repeats.
OBVIOUS_SPEAKER_RE = re.compile(
    r"^\s*(?:[-–—]\s*)?(?:speaker|hablante|locutor|locutora|화자)\s*"
    r"(?:#?\s*\d+|[A-Z])\s*[:：-]\s*",
    re.IGNORECASE,
)
# Readable LingQ cues, not one-word ASR chunks. A long, continuous utterance is
# still split at the configured upper bounds. These are formatting limits only;
# recognized words are never removed or rewritten.
GROUPING = {
    "ko": {"target_ms": 5000, "max_ms": 8000, "max_chars": 90},
    "es": {"target_ms": 5000, "max_ms": 8000, "max_chars": 120},
}
SENTENCE_END_RE = re.compile(r"(?:[.!?。？！](?![.!?。？！])|[.!?。？！]{2,})[\"'’”)]*$")
SOFT_END_RE = re.compile(r"[,;:，；：][\"'’”)]*$")

FULL_STAGE_DIRECTIONS = {
    "[music]",
    "[applause]",
    "[laughter]",
    "[música]",
    "[aplausos]",
    "[risas]",
    "[음악]",
    "[박수]",
    "[웃음]",
    "(music)",
    "(música)",
    "♪",
    "♫",
}

# Speech recognition occasionally stamps a word or comma slightly wrong. Errors up to
# MAX_TIMING_JITTER_MS are repaired; anything larger is treated as bad output.
MAX_TIMING_JITTER_MS = 2000
MIN_SEGMENT_MS = 100
LEGACY_FILENAMES = (
    "LingQ_UPLOAD_YOUTUBE.srt",
    "LingQ_BACKUP_YOUTUBE.txt",
    "Original_Subtitles.srt",
    "LingQ_UPLOAD.srt",
    "LingQ_BACKUP.txt",
)


class WorkflowError(Exception):
    """An expected failure, reported to the user as a message."""


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string, for reports."""
    return datetime.now(timezone.utc).isoformat()


def run(command: list[str], *, capture: bool = False, cwd: Path | None = None) -> str:
    """Run a shell-free subprocess; never mix stderr/progress into transcript data."""
    display = " ".join(repr(a) if " " in a else a for a in command[:4])
    print(f"    $ {display}{' ...' if len(command) > 4 else ''}", flush=True)
    try:
        if capture:
            result = subprocess.run(
                command,
                cwd=cwd,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode:
                detail = (result.stderr or result.stdout).strip()[-1800:]
                raise WorkflowError(f"Command failed ({result.returncode}): {detail}")
            return result.stdout
        result = subprocess.run(command, cwd=cwd, check=False)
        if result.returncode:
            raise WorkflowError(f"Command failed ({result.returncode}): {command[0]}")
        return ""
    except FileNotFoundError as exc:
        raise WorkflowError(f"Missing command: {exc.filename}") from exc


def ensure_tools() -> None:
    """Stop early if yt-dlp, ffmpeg or ffprobe is not installed."""
    missing = [app for app in ("yt-dlp", "ffmpeg", "ffprobe") if not shutil.which(app)]
    if missing:
        raise WorkflowError(
            f"Install these tools first: {', '.join(missing)}. Example: brew install yt-dlp ffmpeg"
        )


def is_valid_file(path: Path) -> bool:
    """Return True if the path is a file that is not empty."""
    return path.is_file() and path.stat().st_size > 0


def slug(text: str) -> str:
    """Turn a title into a safe file or folder name of up to 88 characters."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[/\\\x00-\x1f:<>|?*\"]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:88].rstrip(" .") or "Untitled"


def get_info(url: str, cookie_args: list[str]) -> dict[str, Any]:
    """Fetch the metadata for a single video without downloading it."""
    raw = run(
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
    if kind not in ("manual", "auto"):
        raise WorkflowError(f"Unsupported caption kind: {kind}")
    tracks = info.get("subtitles" if kind == "manual" else "automatic_captions") or {}
    if not isinstance(tracks, dict):
        return None
    if language == "es":
        preferences = ["es", "es-419", "es-MX", "es-US", "es-ES"]
    else:
        preferences = ["ko", "ko-KR"]
    for target in preferences:
        for key, formats in tracks.items():
            if key.lower() == target.lower() and formats:
                return key
    for key, formats in tracks.items():
        if key.lower().startswith(language.lower() + "-") and formats:
            return key
    return None


def download_mp3(url: str, folder: Path, cookies: list[str], filename: str = "audio.mp3") -> Path:
    """Fetch only the audio stream; convert to MP3 without downloading video.

    Existing MP3 files are reused, including those made by older versions of
    this downloader. Any preexisting video.mp4 is intentionally left untouched.
    """
    final = folder / filename
    if is_valid_file(final):
        print("    MP3 already downloaded; skipping")
        return final
    # A temporary folder avoids leaving a partial audio.mp3 behind on errors.
    # yt-dlp's -x delegates audio conversion to ffmpeg when needed.
    with tempfile.TemporaryDirectory(prefix="audio_download_", dir=folder) as td:
        base = Path(td)
        run(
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
    filename: str | None = None,
) -> Path:
    """Download just the selected caption track, with a stable source-specific name."""
    if kind not in ("manual", "auto"):
        raise WorkflowError(f"Unsupported caption kind: {kind}")
    final = folder / (filename or f"YouTube_{kind.upper()}_RAW.srt")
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
        run(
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


def milliseconds(h: str, m: str, s: str, ms: str) -> int:
    """Convert the parts of a subtitle timestamp to milliseconds."""
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def srt_timestamp(ms: int) -> str:
    """Format milliseconds as an SRT timestamp (HH:MM:SS,mmm)."""
    ms = max(0, int(ms))
    h, r = divmod(ms, 3600000)
    m, r = divmod(r, 60000)
    s, milli = divmod(r, 1000)
    return f"{h:02}:{m:02}:{s:02},{milli:03}"


def prepare_text(raw_text: str) -> str:
    """Strip subtitle markup, speaker labels and [music]-style markers only.

    Spoken words are never corrected or deduplicated.
    """
    lines = []
    for line in str(raw_text).replace("\\N", "\n").splitlines():
        line = re.sub(r"\{\\[^}]*\}", "", line)  # subtitle positioning codes
        line = re.sub(
            r"</?(?:i|b|u|font|c|v|ruby|rt)(?:\.[^>]*)?(?:\s+[^>]*)?>", "", line, flags=re.I
        )
        line = html.unescape(line).strip()
        line = OBVIOUS_SPEAKER_RE.sub("", line).strip()
        if line.casefold() in FULL_STAGE_DIRECTIONS:
            continue
        if line:
            lines.append(line)
    return " ".join(lines)


def parse_srt(source: str) -> list[dict[str, Any]]:
    """Read SRT text into a list of cues with start, end and text."""
    cues = []
    source = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n\s*\n", source.strip()):
        lines = [x for x in block.split("\n") if x.strip()]
        if not lines:
            continue
        timing_idx = next(
            (i for i, line in enumerate(lines[:3]) if SRT_TIME_RE.match(line.strip())), -1
        )
        if timing_idx < 0:
            raise WorkflowError(f"Unexpected subtitle cue; timing line missing: {block[:100]!r}")
        match = SRT_TIME_RE.match(lines[timing_idx].strip())
        assert match
        data = match.groups()
        start = milliseconds(*data[:4])
        end = milliseconds(*data[4:])
        text = prepare_text("\n".join(lines[timing_idx + 1 :]))
        if text:
            cues.append({"start": start, "end": end, "text": text})
    return validate_cues(cues)


def repair_timing_jitter(cues: list[dict[str, Any]]) -> int:
    """Fix small timestamp glitches in place and return how many cues changed.

    Text is never reordered. A cue stamped later than the one after it is moved
    earlier, and a zero-length cue is given a minimal duration.
    """
    changed = set()
    for i in range(len(cues) - 2, -1, -1):
        overshoot = cues[i]["start"] - cues[i + 1]["start"]
        if 0 < overshoot <= MAX_TIMING_JITTER_MS:
            cues[i]["start"] = cues[i + 1]["start"]
            changed.add(i)
    for i, cue in enumerate(cues):
        if cue["end"] == cue["start"]:
            cue["end"] += MIN_SEGMENT_MS
            changed.add(i)
    return len(changed)


def parse_macwhisper_json(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn MacWhisper's JSON segments into cleaned, validated cues."""
    raw = data.get("segments")
    if not isinstance(raw, list) or not raw:
        raise WorkflowError("MacWhisper JSON has no usable 'segments' array")
    cues = []
    for idx, seg in enumerate(raw):
        if not isinstance(seg, dict):
            raise WorkflowError(f"Invalid MacWhisper segment #{idx + 1}")
        try:
            start, end = int(seg["start"]), int(seg["end"])
        except (ValueError, TypeError, KeyError) as exc:
            raise WorkflowError(f"MacWhisper segment #{idx + 1} has invalid timing") from exc
        # 'speaker' lives in separate metadata; we NEVER copy it into LingQ text.
        text = prepare_text(seg.get("text", ""))
        if text:
            cue = {"start": start, "end": end, "text": text}
            # Store speaker identity only in memory while grouping, never in an
            # export file. The source JSON retains full speaker information.
            speaker = next(
                (
                    seg[key]
                    for key in ("speaker", "speaker_id", "speakerId", "speakerID")
                    if seg.get(key) is not None
                ),
                None,
            )
            if speaker is not None and str(speaker).strip():
                cue["speaker"] = str(speaker)
            cues.append(cue)
    repaired = repair_timing_jitter(cues)
    if repaired:
        print(f"    Repaired minor timing glitches in {repaired} MacWhisper segments")
    return validate_cues(cues)


def group_macwhisper_cues(cues: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    """Merge ASR word/phrase segments into readable, time-bounded LingQ cues.

    Prefer ends of sentences, natural pauses, or commas; enforce 8s/character
    bounds when speech continues. Source text appears exactly once and in its
    original order; original segment timings stay intact in MacWhisper_RAW.json.
    No transcription, grammar correction, or interpolation of timings occurs.
    """
    if language not in GROUPING:
        raise WorkflowError(f"Unsupported grouping language: {language}")
    validate_cues(cues)
    settings = GROUPING[language]
    result: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def emit() -> None:
        """Combine the pending segments into one cue and start a new group."""
        if not pending:
            return
        result.append(
            {
                "start": pending[0]["start"],
                "end": max(piece["end"] for piece in pending),
                "text": " ".join(piece["text"] for piece in pending),
            }
        )
        pending.clear()

    for cue in cues:
        if pending:
            previous = pending[-1]
            prior_start = pending[0]["start"]
            prior_end = max(piece["end"] for piece in pending)
            projected_end = max(prior_end, cue["end"])
            projected_duration = projected_end - prior_start
            projected_length = (
                sum(len(piece["text"]) for piece in pending) + len(pending) + len(cue["text"])
            )
            gap = cue["start"] - previous["end"]
            current_duration = prior_end - prior_start
            prev_text = previous["text"].strip()
            # Prevent combining one speaker's words with another's even when
            # their speech overlaps (if speaker identities are available).
            a, b = previous.get("speaker"), cue.get("speaker")
            speaker_changed = a is not None and b is not None and a != b
            # An ellipsis/unfinished thought ('I...') is NOT a hard sentence end.
            sentence_end = bool(SENTENCE_END_RE.search(prev_text)) and not prev_text.endswith(
                ("...", "…")
            )
            pause = gap >= 950
            extended_pause = gap >= 1700
            soft_boundary = gap >= 350 or bool(SOFT_END_RE.search(prev_text))
            target_reached = current_duration >= settings["target_ms"]
            exceeds_cap = (
                projected_duration > settings["max_ms"] or projected_length > settings["max_chars"]
            )
            # Don't strand the last short word of a sentence in its own cue.
            # Allow up to 1.5s of bounded grace to finish a nearly complete
            # sentence rather than displaying e.g. '있어요.' alone.
            short_sentence_tail = (
                not speaker_changed
                and not sentence_end
                and gap < 1500
                and len(cue["text"].split()) <= 2
                and bool(SENTENCE_END_RE.search(cue["text"].strip()))
                and projected_duration <= settings["max_ms"] + 1500
                and projected_length <= settings["max_chars"]
            )
            if (
                speaker_changed
                or sentence_end
                or (
                    not short_sentence_tail
                    and (
                        (pause and (current_duration >= 1500 or extended_pause))
                        or (target_reached and soft_boundary)
                        or exceeds_cap
                    )
                )
            ):
                emit()
        pending.append(cue)
    emit()
    # A crucial fidelity guarantee: grouping may move boundaries but must not
    # silently delete, repeat, or reorder a single recognized word.
    expected = " ".join(" ".join(piece["text"].split()) for piece in cues)
    actual = " ".join(" ".join(piece["text"].split()) for piece in result)
    if expected != actual:
        raise WorkflowError("QA failed: regrouping modified spoken transcript text")
    return validate_cues(result)


def count_overlong_cues(cues: list[dict[str, Any]], language: str) -> int:
    """Count grouped cues that exceed the duration (plus grace) or character limits."""
    limits = GROUPING[language]
    return sum(
        cue["end"] - cue["start"] > limits["max_ms"] + 1500
        or len(cue["text"]) > limits["max_chars"]
        for cue in cues
    )


def validate_cues(cues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check that there are cues, with positive durations and in time order."""
    if not cues:
        raise WorkflowError("Transcript contains no spoken text")
    for i, cue in enumerate(cues):
        if cue["start"] < 0 or cue["end"] <= cue["start"]:
            raise WorkflowError(f"Invalid cue timing at cue #{i + 1}")
        if i and cue["start"] < cues[i - 1]["start"]:
            raise WorkflowError(f"Out-of-order subtitle timing at cue #{i + 1}")
        # Overlapping speakers/captions are legitimate: DO NOT discard them.
    return cues


def render_srt(cues: list[dict[str, Any]]) -> str:
    """Format cues as SRT subtitle text."""
    return (
        "\n\n".join(
            f"{i}\n{srt_timestamp(cue['start'])} --> {srt_timestamp(cue['end'])}\n{cue['text']}"
            for i, cue in enumerate(cues, 1)
        )
        + "\n"
    )


def render_txt(cues: list[dict[str, Any]]) -> str:
    """Format cues as plain text without timestamps."""
    return "\n\n".join(cue["text"] for cue in cues) + "\n"


def save_text_atomic(path: Path, content: str) -> None:
    """Write a file in one step, so an interruption can't leave it half written."""
    temp = path.with_suffix(path.suffix + ".partial")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def transcribe(
    mp3: Path,
    folder: Path,
    model: str,
    language: str,
    force: bool,
    raw_name: str = "MacWhisper_RAW.json",
) -> Path:
    """Run MacWhisper on an MP3 and save its JSON, reusing an earlier result."""
    raw_file = folder / raw_name
    if is_valid_file(raw_file) and not force:
        print("    MacWhisper JSON already exists; reusing (pass --force to re-transcribe)")
        return raw_file
    if not shutil.which("mw"):
        raise WorkflowError(
            "MacWhisper CLI 'mw' is required to generate the requested MacWhisper transcript"
        )
    tmp = raw_file.with_suffix(".partial.json")
    tmp.unlink(missing_ok=True)
    try:
        run(
            [
                "mw",
                "transcribe",
                str(mp3),
                "--model",
                model,
                "--language",
                language,
                "--speakers",
                "--format",
                "json",
                "--output",
                str(tmp),
                "--overwrite",
            ]
        )
        if not is_valid_file(tmp):
            raise WorkflowError("MacWhisper did not produce JSON; check Pro and CLI permissions")
        try:
            parsed = json.loads(tmp.read_text(encoding="utf-8-sig"))
            parse_macwhisper_json(parsed)  # validate before retaining output
        except json.JSONDecodeError as exc:
            raise WorkflowError("MacWhisper returned invalid JSON") from exc
        tmp.replace(raw_file)
    finally:
        tmp.unlink(missing_ok=True)
    return raw_file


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


def audit(
    cues: list[dict[str, Any]],
    srt: str,
    txt: str,
    audio_ms: int | None = None,
    auto_captions: bool = False,
) -> dict[str, Any]:
    """Check that the SRT and TXT match the cues, and collect warnings to review."""
    round_trip = parse_srt(srt)
    if round_trip != cues:
        raise WorkflowError("QA failed: SRT round-trip modified the transcript")
    expected_text = " ".join(x["text"] for x in cues)
    actual_text = " ".join(txt.split())
    if " ".join(expected_text.split()) != actual_text:
        raise WorkflowError("QA failed: TXT words differ from SRT words")
    last_speech = max(x["end"] for x in cues)
    estimated_words = sum(len(x["text"].split()) for x in cues)
    warnings = []
    if estimated_words > 6000:
        warnings.append(
            "More than 6,000 space-delimited words; LingQ may split the lesson. "
            "This is an estimate, especially for Korean."
        )
    if audio_ms is not None and audio_ms >= 60000:
        trailing_ms = audio_ms - last_speech
        if trailing_ms > max(60000, int(audio_ms * 0.15)):
            warnings.append(
                f"Transcript ends {trailing_ms / 1000:.0f}s before the audio; "
                "verify that no spoken material was omitted."
            )
        if cues[0]["start"] > max(60000, int(audio_ms * 0.15)):
            warnings.append("The first transcript cue starts unusually late; check the beginning.")
    return {
        "cue_count": len(cues),
        "first_speech_ms": cues[0]["start"],
        "last_speech_ms": last_speech,
        "audio_duration_ms": audio_ms,
        "estimated_space_delimited_words": estimated_words,
        "warnings": warnings,
        "txt_srt_text_identical": True,
        "speaker_metadata_in_upload": False,
        "automatic_youtube_captions_used": auto_captions,
    }


def write_manifest(path: Path, data: dict[str, Any]) -> None:
    """Save a report or index as formatted JSON."""
    save_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def output_transcript(
    lang_folder: Path, origin: str, cues: list[dict[str, Any]], audio_ms: int | None
) -> dict[str, Any]:
    """Create source-labeled upload and backup files from ONE transcript source."""
    if origin not in ("YOUTUBE_MANUAL", "YOUTUBE_AUTO", "MACWHISPER"):
        raise WorkflowError(f"Unexpected transcript source: {origin}")
    srt_file = lang_folder / f"LingQ_UPLOAD_{origin}.srt"
    txt_file = lang_folder / f"LingQ_BACKUP_{origin}.txt"
    srt_text, txt_text = render_srt(cues), render_txt(cues)
    qa = audit(cues, srt_text, txt_text, audio_ms, auto_captions=(origin == "YOUTUBE_AUTO"))
    for warning in qa["warnings"]:
        print(f"    CHECK [{origin}]: {warning}")
    save_text_atomic(srt_file, srt_text)
    save_text_atomic(txt_file, txt_text)
    print(f"    READY [{origin}]: {srt_file}", flush=True)
    return {"upload": srt_file.name, "backup": txt_file.name, "qa": qa}


def archive_legacy_files(lang_folder: Path) -> None:
    """Move ambiguously named files from older versions out of the upload folder.

    Nothing is deleted or overwritten: name clashes get a numeric suffix.
    """
    outdated = [lang_folder / name for name in LEGACY_FILENAMES if (lang_folder / name).is_file()]
    if not outdated:
        return
    archive = lang_folder / "Previous_Version_Files"
    archive.mkdir(exist_ok=True)
    for old_file in outdated:
        destination = archive / old_file.name
        number = 2
        while destination.exists():
            destination = archive / f"{old_file.stem}_{number}{old_file.suffix}"
            number += 1
        old_file.replace(destination)
        print(f"    Archived previous naming: {old_file.name}")


def process(
    url: str, base_dir: Path, lang: str, cookies: list[str], force: bool, model_override: str | None
) -> Path:
    """Download and transcribe one video into its own folder (URL-list mode)."""
    print(f"\nChecking: {url}", flush=True)
    info = get_info(url, cookies)
    video_id = str(info["id"])
    # Stable ID avoids collisions between videos with identical titles.
    existing = [f for f in base_dir.glob(f"*__{slug(video_id)}") if f.is_dir()]
    video_folder = (
        existing[0]
        if existing
        else (base_dir / f"{slug(str(info.get('title') or 'Untitled'))}__{slug(video_id)}")
    )
    lang_folder = video_folder / lang
    lang_folder.mkdir(parents=True, exist_ok=True)
    # Keep both the display title and canonical link together for LingQ imports.
    # Refresh this file on every run, including when the assets are already cached.
    video_title = " ".join(str(info.get("title") or "Untitled Video").split())
    video_url = str(info.get("webpage_url") or url)
    save_text_atomic(video_folder / "youtube_url.txt", f"Title: {video_title}\nURL: {video_url}\n")
    # Both caption sources are optional, but MacWhisper always runs for either language.
    manual_language = select_subtitle(info, lang, "manual")
    auto_language = select_subtitle(info, lang, "auto")
    chosen_model = model_override or DEFAULT_MODELS[lang]
    manifest_file = lang_folder / "PROCESSING_REPORT.json"
    youtube_sources = [
        ("YOUTUBE_MANUAL", "manual", manual_language),
        ("YOUTUBE_AUTO", "auto", auto_language),
    ]
    requested = [origin for origin, _, code in youtube_sources if code] + ["MACWHISPER"]
    manifest: dict[str, Any] = {
        "video_title": info.get("title"),
        "video_id": video_id,
        "url": info.get("webpage_url") or url,
        "language": lang,
        "requested_sources": requested,
        "source_subtitle_languages": {"manual": manual_language, "auto": auto_language},
        "model": chosen_model,
        "speaker_detection": True,
        "sources": {},
        "status": "processing",
        "updated_utc": utc_now(),
    }
    write_manifest(manifest_file, manifest)
    try:
        mp3 = download_mp3(url, video_folder, cookies)
        duration_ms = audio_duration_ms(mp3)
        failures: list[str] = []

        # Distinct caption versions are saved independently, even when both exist.
        for origin, kind, language_code in youtube_sources:
            if not language_code:
                continue
            try:
                subs = download_youtube_subtitles(url, language_code, lang_folder, cookies, kind)
                cues = parse_srt(subs.read_text(encoding="utf-8-sig"))
                result = output_transcript(lang_folder, origin, cues, duration_ms)
                manifest["sources"][origin] = {
                    "status": "complete",
                    "caption_type": kind,
                    "subtitle_language": language_code,
                    "raw_subtitles": subs.name,
                    **result,
                }
            except Exception as exc:
                manifest["sources"][origin] = {"status": "failed", "error": str(exc)}
                failures.append(f"{origin}: {exc}")
                print(f"    FAILED [{origin}]: {exc}", file=sys.stderr, flush=True)

        # Always run exactly one ASR pass per video/language, regardless of subtitles.
        try:
            raw_file = transcribe(mp3, lang_folder, chosen_model, lang, force)
            original_cues = parse_macwhisper_json(
                json.loads(raw_file.read_text(encoding="utf-8-sig"))
            )
            cues = group_macwhisper_cues(original_cues, lang)
            # Preserve the original fine-grained timing in a separate SRT for
            # inspection; the main LingQ upload uses the readable grouped form.
            raw_timing = lang_folder / "MacWhisper_ORIGINAL_SEGMENTS.srt"
            save_text_atomic(
                raw_timing,
                render_srt(original_cues),
            )
            result = output_transcript(lang_folder, "MACWHISPER", cues, duration_ms)
            overlong = count_overlong_cues(cues, lang)
            if overlong:
                note = (
                    f"{overlong} grouped subtitles exceeded grouping safety limits; "
                    "their text/timing was preserved rather than inventing word timestamps"
                )
                result["qa"]["warnings"].append(note)
                print(f"    CHECK [MACWHISPER]: {note}")
            manifest["sources"]["MACWHISPER"] = {
                "status": "complete",
                "raw_json": raw_file.name,
                "original_segment_srt": raw_timing.name,
                "original_segment_count": len(original_cues),
                "grouped_cue_count": len(cues),
                "grouping_rules": GROUPING[lang],
                **result,
            }
        except Exception as exc:
            manifest["sources"]["MACWHISPER"] = {"status": "failed", "error": str(exc)}
            failures.append(f"MACWHISPER: {exc}")
            print(f"    FAILED [MACWHISPER]: {exc}", file=sys.stderr, flush=True)

        archive_legacy_files(lang_folder)

        if failures:
            manifest["status"] = "partial" if len(failures) < len(requested) else "failed"
            manifest["errors"] = failures
        else:
            manifest["status"] = "complete"
        manifest["updated_utc"] = utc_now()
        write_manifest(manifest_file, manifest)
        if failures:
            raise WorkflowError("; ".join(failures))
        print(f"  DONE: {lang_folder}", flush=True)
        return lang_folder
    except Exception as exc:
        if manifest["status"] == "processing":
            manifest.update(status="failed", error=str(exc), updated_utc=utc_now())
            write_manifest(manifest_file, manifest)
        raise


# Playlist mode keeps ONE directory per media TYPE, not one per episode.
# Only LingQ_Bulk_Import contains both MP3 and SRT; everything else is a
# source/QA archive with descriptive type-specific folders.
PLAYLIST_FOLDERS = {
    "audio": "MP3",
    "import": "LingQ_Bulk_Import",
    "mw_upload": "MacWhisper_LingQ_SRT",
    "mw_json": "MacWhisper_Original_JSON",
    "mw_original": "MacWhisper_Original_SRT",
    "yt_manual_raw": "YouTube_Manual_Original_SRT",
    "yt_auto_raw": "YouTube_Auto_Original_SRT",
    "yt_manual_upload": "YouTube_Manual_LingQ_SRT",
    "yt_auto_upload": "YouTube_Auto_LingQ_SRT",
    "txt_mw": "Text_Backups/MacWhisper",
    "txt_manual": "Text_Backups/YouTube_Manual",
    "txt_auto": "Text_Backups/YouTube_Auto",
    "reports": "Reports",
}


def get_playlist_info(url: str, cookies: list[str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Retrieve all playlist entries in playlist order, without downloads."""
    raw = run(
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
                "title": " ".join(str(entry.get("title") or f"Video {video_id}").split()),
                "url": f"https://www.youtube.com/watch?v={quote(video_id)}",
            }
        )
    if not entries:
        raise WorkflowError("The playlist contains no usable video entries")
    return info, entries


def load_episode_names(path: Path) -> dict[str, str]:
    """Load the saved video ID to filename index for a playlist."""
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected an object")
        names = {}
        for video_id, stem in value.items():
            if (
                isinstance(video_id, str)
                and re.fullmatch(r"[A-Za-z0-9_-]+", video_id)
                and isinstance(stem, str)
                and slug(stem) == stem
            ):
                names[video_id] = stem
        return names
    except (ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read existing filename index {path}: {exc}") from exc


def choose_episode_stem(video_id: str, title: str, names: dict[str, str]) -> str:
    """Pick a unique filename for an episode and keep it on later runs."""
    if video_id in names:
        return names[video_id]
    desired = slug(title)
    taken = {name.casefold() for name in names.values()}
    if desired.casefold() in taken:
        suffix = f" [{video_id}]"
        desired = slug(title)[: max(1, 88 - len(suffix))].rstrip(" .") + suffix
    if desired.casefold() in taken:
        raise WorkflowError(f"Filename conflict for video ID {video_id}")
    names[video_id] = desired
    return desired


def copy_for_import(source: Path, destination: Path) -> None:
    """Hard-link audio if possible (no disk duplication), otherwise copy.

    Replace the old destination atomically so forced re-transcription also
    refreshes LingQ_Bulk_Import. Do not use symlinks (some uploaders reject them).
    """
    if not is_valid_file(source):
        raise WorkflowError(f"Cannot prepare LingQ import: source missing: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".partial")
    temporary.unlink(missing_ok=True)
    try:
        try:
            os.link(source, temporary)
        except OSError:
            shutil.copy2(source, temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def write_playlist_urls(folder: Path, title: str, entries: list[dict[str, str]]) -> None:
    """Write the list of episode titles and links for a playlist."""
    lines = [f"Playlist: {title}", "", "Episode title | YouTube URL", ""]
    for index, episode in enumerate(entries, 1):
        lines.append(f"{index:03}. {episode['title']} | {episode['url']}")
    save_text_atomic(folder / "playlist_episodes.txt", "\n".join(lines) + "\n")


def create_playlist_folders(folder: Path) -> dict[str, Path]:
    """Create the per-type playlist folders and return their paths."""
    paths = {key: folder / part for key, part in PLAYLIST_FOLDERS.items()}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def process_playlist_episode(
    entry: dict[str, str],
    info: dict[str, Any],
    stem: str,
    paths: dict[str, Path],
    lang: str,
    cookies: list[str],
    force: bool,
    model_override: str | None,
) -> dict[str, Any]:
    """Process one playlist episode into shared TYPE directories.

    Human-created captions are the default LingQ import transcript. Fall back
    to MacWhisper if usable human captions are unavailable or fail processing.
    All available sources are still generated/archived independently.
    """
    video_id, url = entry["id"], entry["url"]
    title = " ".join(str(info.get("title") or entry["title"]).split())
    model = model_override or DEFAULT_MODELS[lang]
    manual_code = select_subtitle(info, lang, "manual")
    auto_code = select_subtitle(info, lang, "auto")
    manifest_path = paths["reports"] / f"{stem}.json"
    manifest: dict[str, Any] = {
        "video_id": video_id,
        "episode_title": title,
        "filename_stem": stem,
        "url": url,
        "language": lang,
        "model": model,
        "speaker_detection": True,
        "source_subtitle_languages": {"manual": manual_code, "auto": auto_code},
        "sources": {},
        "status": "processing",
        "updated_utc": utc_now(),
    }
    write_manifest(manifest_path, manifest)
    failures = []
    try:
        mp3 = download_mp3(url, paths["audio"], cookies, f"{stem}.mp3")
        duration = audio_duration_ms(mp3)
        for kind, code in (("manual", manual_code), ("auto", auto_code)):
            if code is None:
                manifest["sources"][f"YOUTUBE_{kind.upper()}"] = {"status": "not_available"}
                continue
            raw_key = "yt_manual_raw" if kind == "manual" else "yt_auto_raw"
            clean_key = "yt_manual_upload" if kind == "manual" else "yt_auto_upload"
            txt_key = "txt_manual" if kind == "manual" else "txt_auto"
            origin = f"YOUTUBE_{kind.upper()}"
            try:
                raw = download_youtube_subtitles(
                    url, code, paths[raw_key], cookies, kind, f"{stem}.srt"
                )
                cues = parse_srt(raw.read_text(encoding="utf-8-sig"))
                srt_text, txt_text = render_srt(cues), render_txt(cues)
                qa = audit(cues, srt_text, txt_text, duration, auto_captions=(kind == "auto"))
                save_text_atomic(paths[clean_key] / f"{stem}.srt", srt_text)
                save_text_atomic(paths[txt_key] / f"{stem}.txt", txt_text)
                manifest["sources"][origin] = {
                    "status": "complete",
                    "subtitle_language": code,
                    "qa": qa,
                }
            except Exception as exc:
                failures.append(f"{origin}: {exc}")
                manifest["sources"][origin] = {"status": "failed", "error": str(exc)}
                print(f"    FAILED [{origin}]: {exc}", file=sys.stderr)
        try:
            raw_json = transcribe(mp3, paths["mw_json"], model, lang, force, f"{stem}.json")
            original = parse_macwhisper_json(json.loads(raw_json.read_text(encoding="utf-8-sig")))
            grouped = group_macwhisper_cues(original, lang)
            original_srt = render_srt(original)
            upload_srt, upload_txt = render_srt(grouped), render_txt(grouped)
            qa = audit(grouped, upload_srt, upload_txt, duration)
            overlong = count_overlong_cues(grouped, lang)
            if overlong:
                qa["warnings"].append(
                    f"{overlong} SRT cues exceed grouping limits; "
                    "timestamps and words were preserved"
                )
            save_text_atomic(paths["mw_original"] / f"{stem}.srt", original_srt)
            save_text_atomic(paths["mw_upload"] / f"{stem}.srt", upload_srt)
            save_text_atomic(paths["txt_mw"] / f"{stem}.txt", upload_txt)
            manifest["sources"]["MACWHISPER"] = {
                "status": "complete",
                "original_segments": len(original),
                "grouped_cues": len(grouped),
                "qa": qa,
            }
            for warning in qa["warnings"]:
                print(f"    CHECK [MACWHISPER]: {warning}")
        except Exception as exc:
            failures.append(f"MACWHISPER: {exc}")
            manifest["sources"]["MACWHISPER"] = {"status": "failed", "error": str(exc)}
            print(f"    FAILED [MACWHISPER]: {exc}", file=sys.stderr)
        # Select the LingQ bulk upload transcript only after ALL independent
        # source-processing attempts. Never use automatically generated YouTube
        # captions as the fallback; MacWhisper is the requested backup.
        preferred = (
            ("YOUTUBE_MANUAL", paths["yt_manual_upload"] / f"{stem}.srt"),
            ("MACWHISPER", paths["mw_upload"] / f"{stem}.srt"),
        )
        selected = next(
            (
                (source, source_path)
                for source, source_path in preferred
                if manifest["sources"].get(source, {}).get("status") == "complete"
                and is_valid_file(source_path)
            ),
            None,
        )
        bulk_mp3 = paths["import"] / f"{stem}.mp3"
        bulk_srt = paths["import"] / f"{stem}.srt"
        if selected:
            selected_source, subtitle_path = selected
            try:
                # This is the ONLY directory containing both MP3 and SRT files.
                copy_for_import(mp3, bulk_mp3)
                copy_for_import(subtitle_path, bulk_srt)
                manifest["import_source"] = selected_source
                manifest["import_audio"] = f"LingQ_Bulk_Import/{stem}.mp3"
                manifest["import_subtitles"] = f"LingQ_Bulk_Import/{stem}.srt"
                print(f"    LingQ bulk subtitles: {selected_source}")
            except Exception as exc:
                bulk_mp3.unlink(missing_ok=True)
                bulk_srt.unlink(missing_ok=True)
                failures.append(f"LingQ import pair: {exc}")
        else:
            # Remove any previous pair from an earlier run rather than leaving
            # misleading stale import-ready files when both sources fail.
            bulk_mp3.unlink(missing_ok=True)
            bulk_srt.unlink(missing_ok=True)
            failures.append("LingQ import pair: no usable manual or MacWhisper subtitles")

        if failures:
            manifest["errors"] = failures
        manifest["status"] = (
            ("partial" if failures else "complete") if manifest.get("import_source") else "failed"
        )
    except Exception as exc:
        manifest["status"] = "failed"
        manifest["errors"] = [str(exc)]
    manifest["updated_utc"] = utc_now()
    write_manifest(manifest_path, manifest)
    return manifest


def process_playlist(
    playlist_url: str,
    base_dir: Path,
    lang: str,
    cookies: list[str],
    force: bool,
    model_override: str | None,
) -> int:
    """Process every video in a playlist and write a summary report.

    Returns the exit status: 0 if all episodes completed, otherwise 1.
    """
    info, episodes = get_playlist_info(playlist_url, cookies)
    playlist_id = slug(str(info.get("id") or "playlist"))
    title = " ".join(str(info.get("title") or "YouTube Playlist").split())
    # Reuse an existing playlist folder by ID even if YouTube renamed the playlist.
    # The ID suffix prevents collisions between identically named playlists.
    existing = sorted(p for p in base_dir.glob(f"*__{playlist_id}") if p.is_dir())
    folder = existing[0] if existing else base_dir / f"{slug(title)}__{playlist_id}"
    # Existing output is language-specific: never accidentally reuse the raw
    # MacWhisper JSON generated for a different language (same filename stems).
    prior_report = folder / PLAYLIST_FOLDERS["reports"] / "_playlist_report.json"
    config_file = folder / PLAYLIST_FOLDERS["reports"] / "_playlist_config.json"
    for previous_file in (config_file, prior_report):
        if previous_file.is_file():
            try:
                previous_language = json.loads(previous_file.read_text(encoding="utf-8")).get(
                    "language"
                )
            except (json.JSONDecodeError, OSError) as exc:
                raise WorkflowError(
                    f"Cannot read existing playlist metadata {previous_file}: {exc}"
                ) from exc
            if previous_language and previous_language != lang:
                raise WorkflowError(
                    f"This playlist folder already contains {previous_language} transcripts; "
                    f"choose a different --output-dir for {lang} to avoid overwriting them"
                )
    paths = create_playlist_folders(folder)
    # Written *before* processing: protects against cross-language reuse even
    # if the program is interrupted halfway through the first playlist run.
    write_manifest(config_file, {"language": lang, "playlist_id": playlist_id})
    names_file = paths["reports"] / "_episode_filenames.json"
    names = load_episode_names(names_file)
    write_playlist_urls(folder, title, episodes)
    print(f"Playlist: {title} | {len(episodes)} videos | {folder}", flush=True)
    successes = 0
    failures = []
    for index, episode in enumerate(episodes, 1):
        print(f"[{index}/{len(episodes)}] {episode['title']}", flush=True)
        try:
            video_info = get_info(episode["url"], cookies)
            # Favor the exact full video title over possible flat-list placeholders.
            episode["title"] = " ".join(str(video_info.get("title") or episode["title"]).split())
            stem = choose_episode_stem(episode["id"], episode["title"], names)
            write_manifest(names_file, names)  # persist after every completed title lookup
            result = process_playlist_episode(
                episode, video_info, stem, paths, lang, cookies, force, model_override
            )
            if result["status"] == "complete":
                successes += 1
            else:
                failures.append(
                    {
                        "id": episode["id"],
                        "title": episode["title"],
                        "status": result["status"],
                        "errors": result.get("errors", []),
                    }
                )
        except Exception as exc:
            failures.append(
                {
                    "id": episode["id"],
                    "title": episode["title"],
                    "status": "failed",
                    "errors": [str(exc)],
                }
            )
            print(f"    FAILED: {exc}", file=sys.stderr)
        # Keep URL/title index up to date even if a later episode fails.
        write_playlist_urls(folder, title, episodes)
    report = {
        "playlist_title": title,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "language": lang,
        "total": len(episodes),
        "complete": successes,
        "partial_or_failed": len(failures),
        "failures": failures,
        "lingq_bulk_folder": str(paths["import"]),
        "updated_utc": utc_now(),
    }
    write_manifest(paths["reports"] / "_playlist_report.json", report)
    bulk_pairs = len(list(paths["import"].glob("*.srt")))
    print(
        f"\nPlaylist finished: {successes} fully complete; {len(failures)} partial/failed."
        f"\nLingQ-ready MP3/SRT pairs in {paths['import']} ({bulk_pairs} SRTs)"
    )
    if failures:
        for error in failures:
            print(f"  {error['title']}: {'; '.join(error['errors'])}", file=sys.stderr)
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    """Define the command-line options."""
    parser = argparse.ArgumentParser(
        description="YouTube → MP3 + LingQ timed SRT & TXT (no video download)"
    )
    parser.add_argument(
        "urls",
        nargs="?",
        type=Path,
        default=None,
        help="Optional URL list (default: youtube_urls.txt beside this script)",
    )
    parser.add_argument(
        "--playlist",
        "--pl",
        metavar="YOUTUBE_PLAYLIST_URL",
        help="Process an entire playlist, organized by file type",
    )
    parser.add_argument(
        "--language",
        "-l",
        default="ko",
        choices=("ko", "es"),
        help="Transcript language (default: ko; Spanish: es)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.home() / "Lingq_Videos",
        help="Destination (default: ~/Lingq_Videos)",
    )
    parser.add_argument("--model", help="Override the MacWhisper model ID for this run")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "-b",
        "--browser",
        "--cookies-from-browser",
        dest="browser",
        choices=("chrome", "firefox", "safari", "brave", "edge"),
        default="chrome",
        help="Use cookies from this browser (default: chrome; no flag needed)",
    )
    auth.add_argument(
        "--no-browser-cookies",
        action="store_true",
        help="Do not pass browser cookies (for public videos that work without login)",
    )
    parser.add_argument(
        "--force", action="store_true", help="Re-run MacWhisper, even if raw JSON exists"
    )
    return parser


def read_url_file(path: Path) -> list[str]:
    """Return the unique video URLs in a file, ignoring blank lines and # comments."""
    if not path.is_file():
        raise WorkflowError(f"URLs file not found: {path}")
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith(("https://", "http://")):
            raise WorkflowError(f"Expected a video URL, got: {line[:100]}")
        if line not in urls:
            urls.append(line)
    if not urls:
        raise WorkflowError("The URLs file has no video links")
    return urls


def process_url_list(
    urls: list[str],
    base_dir: Path,
    lang: str,
    cookies: list[str],
    force: bool,
    model_override: str | None,
) -> int:
    """Process each video, continuing past failures. Return the exit status."""
    successes = 0
    failures = []
    for i, url in enumerate(urls, 1):
        print(f"[{i}/{len(urls)}]", flush=True)
        try:
            process(url, base_dir, lang, cookies, force, model_override)
            successes += 1
        except Exception as exc:
            failures.append((url, str(exc)))
            print(f"  FAILED: {exc}", file=sys.stderr, flush=True)
    print(f"\nFinished: {successes} succeeded; {len(failures)} failed.")
    for url, reason in failures:
        print(f"  {url}: {reason}", file=sys.stderr)
    if successes:
        print(
            "Upload one LingQ_UPLOAD_*.srt in each language folder; "
            "attach audio.mp3 and the YouTube URL."
        )
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line: a single playlist or a file of video URLs."""
    args = build_parser().parse_args(argv)
    cookies = [] if args.no_browser_cookies else ["--cookies-from-browser", args.browser]
    try:
        ensure_tools()
        if args.playlist and args.urls is not None:
            raise WorkflowError("Use either a URL-list file or --playlist/--pl, not both")
        # Read the URL list first so a bad file fails before anything is created.
        urls = []
        if not args.playlist:
            urls = read_url_file(args.urls or Path(__file__).resolve().parent / "youtube_urls.txt")
        base_dir = args.output_dir.expanduser().resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        if args.playlist:
            return process_playlist(
                args.playlist, base_dir, args.language, cookies, args.force, args.model
            )
        auth = "disabled" if args.no_browser_cookies else f"browser: {args.browser}"
        print(
            f"Found {len(urls)} URLs | language={args.language} | "
            f"folder={base_dir} | cookies={auth}"
        )
        return process_url_list(urls, base_dir, args.language, cookies, args.force, args.model)
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
