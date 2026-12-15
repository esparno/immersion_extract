#!/usr/bin/env python3
"""Download YouTube audio and captions and produce LingQ-ready MP3 and SRT pairs.

Python 3 standard library only. External tools: yt-dlp, ffmpeg, MacWhisper CLI (mw).
"""

from __future__ import annotations

import argparse
import configparser
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict
from urllib.parse import quote

# Optional settings file beside this script; see config.example.ini.
CONFIG_FILENAME = "config.ini"
DEFAULT_OUTPUT_DIR = "~/Lingq_Videos"
LANGUAGES = ("ko", "es")
# MacWhisper export formats. JSON needs Pro and is the only one used with speaker detection.
TRANSCRIPT_FORMATS = ("json", "srt")
DEFAULT_FORMAT = "srt"
# Bulk: one folder of MP3/SRT pairs. Episode: one folder per video.
LAYOUTS = ("bulk", "episode")
DEFAULT_PLAYLIST_LAYOUT = "bulk"
DEFAULT_URLS_LAYOUT = "episode"
# When to run MacWhisper, and which transcript becomes the episode's SRT.
MACWHISPER_MODES = ("always", "no_manual", "missing_any", "never")
# The two kinds of YouTube captions, and every source a transcript can come from.
CAPTION_KINDS = ("manual", "auto")
TRANSCRIPT_SOURCES = ("manual", "macwhisper", "auto")
DEFAULT_MACWHISPER = "no_manual"
DEFAULT_PRIORITY = ("manual", "macwhisper", "auto")
CONFIG_KEYS = {
    "output": {"directory", "playlist_layout", "urls_layout"},
    "transcription": {"macwhisper", "format"},
    "models": {"default", *LANGUAGES},
    "limits": {"playlist", "urls"},
    "import": {"priority"},
}
BULK_FOLDER = "LingQ_Bulk_Import"
EXTRAS_FOLDER = "Extras"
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

# How segments are joined into subtitles (see group_macwhisper_cues).
SHORT_PAUSE_MS = 350  # a gap this long can end a subtitle that is long enough
PAUSE_MS = 950  # a gap this long ends a subtitle that has run at least MIN_PAUSE_CUE_MS
LONG_PAUSE_MS = 1700  # a gap this long always ends a subtitle
MIN_PAUSE_CUE_MS = 1500
TAIL_GRACE_MS = 1500  # extra time allowed to finish a sentence with a short last piece

# Quality checks on the finished transcript (see audit).
MAX_LESSON_WORDS = 6000  # above this, LingQ may split the lesson
MIN_AUDIO_TO_CHECK_MS = 60_000  # shorter audio isn't checked for missing start or end
EDGE_GAP_MIN_MS = 60_000  # a start or end gap must exceed this...
EDGE_GAP_FRACTION = 0.15  # ...and this share of the audio to be flagged


class _CueTimes(TypedDict):
    start: int  # milliseconds from the start of the audio
    end: int
    text: str


class Cue(_CueTimes, total=False):
    """One subtitle: a time range and its text, plus a speaker when known."""

    speaker: str


class WorkflowError(Exception):
    """An expected failure, reported to the user as a message."""


@dataclass(frozen=True)
class Settings:
    """Values from config.ini, or the defaults."""

    output_dir: Path
    macwhisper: str
    priority: tuple[str, ...]
    transcript_format: str
    models: dict[str, str]
    playlist_layout: str
    urls_layout: str
    playlist_limit: int | None
    urls_limit: int | None


@dataclass(frozen=True)
class Options:
    """Choices that apply to every episode in a run."""

    language: str
    cookies: list[str]
    force: bool
    model: str | None  # None uses the model selected in the MacWhisper app
    macwhisper: str
    priority: tuple[str, ...]
    transcript_format: str
    layout: str
    limit: int | None = None
    retry: bool = False


class ProRequiredError(WorkflowError):
    """The settings need MacWhisper Pro. This stops the whole run."""


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string, for reports."""
    return datetime.now(timezone.utc).isoformat()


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
                raise WorkflowError(f"Command failed ({result.returncode}): {detail}")
            return result.stdout
        result = subprocess.run(command, check=False)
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
    if kind not in CAPTION_KINDS:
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
    if kind not in CAPTION_KINDS:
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


def milliseconds(hours: str, minutes: str, seconds: str, millis: str) -> int:
    """Convert the parts of a subtitle timestamp to milliseconds."""
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(millis)


def srt_timestamp(ms: int) -> str:
    """Format milliseconds as an SRT timestamp (HH:MM:SS,mmm)."""
    hours, rest = divmod(max(0, int(ms)), 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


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


def parse_srt(source: str, *, repair: bool = False) -> list[Cue]:
    """Read SRT text into cues, optionally repairing speech recognition timing glitches."""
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
        data = SRT_TIME_RE.match(lines[timing_idx].strip()).groups()
        start = milliseconds(*data[:4])
        end = milliseconds(*data[4:])
        text = prepare_text("\n".join(lines[timing_idx + 1 :]))
        if text:
            cues.append({"start": start, "end": end, "text": text})
    if repair:
        repair_timing_jitter(cues)
    return validate_cues(cues)


def repair_timing_jitter(cues: list[Cue]) -> int:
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


def parse_macwhisper_json(data: dict[str, Any]) -> list[Cue]:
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
        # The speaker is kept apart from the text and never copied into the subtitles.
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


def group_macwhisper_cues(cues: list[Cue], language: str) -> list[Cue]:
    """Merge ASR word/phrase segments into readable, time-bounded LingQ cues.

    Prefer ends of sentences, natural pauses, or commas; enforce 8s/character
    bounds when speech continues. Source text appears exactly once and in its
    original order; original segment timings stay intact in macwhisper.json.
    No transcription, grammar correction, or interpolation of timings occurs.
    """
    if language not in GROUPING:
        raise WorkflowError(f"Unsupported grouping language: {language}")
    validate_cues(cues)
    settings = GROUPING[language]
    result: list[Cue] = []
    pending: list[Cue] = []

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
            previous_speaker, speaker = previous.get("speaker"), cue.get("speaker")
            speaker_changed = (
                previous_speaker is not None and speaker is not None and previous_speaker != speaker
            )
            # An ellipsis/unfinished thought ('I...') is NOT a hard sentence end.
            sentence_end = bool(SENTENCE_END_RE.search(prev_text)) and not prev_text.endswith(
                ("...", "…")
            )
            pause = gap >= PAUSE_MS
            extended_pause = gap >= LONG_PAUSE_MS
            soft_boundary = gap >= SHORT_PAUSE_MS or bool(SOFT_END_RE.search(prev_text))
            target_reached = current_duration >= settings["target_ms"]
            exceeds_cap = (
                projected_duration > settings["max_ms"] or projected_length > settings["max_chars"]
            )
            # Don't leave the last short word of a sentence in a subtitle of its
            # own (e.g. '있어요.'); allow a little extra time to finish the sentence.
            short_sentence_tail = (
                not speaker_changed
                and not sentence_end
                and gap < TAIL_GRACE_MS
                and len(cue["text"].split()) <= 2
                and bool(SENTENCE_END_RE.search(cue["text"].strip()))
                and projected_duration <= settings["max_ms"] + TAIL_GRACE_MS
                and projected_length <= settings["max_chars"]
            )
            if (
                speaker_changed
                or sentence_end
                or (
                    not short_sentence_tail
                    and (
                        (pause and (current_duration >= MIN_PAUSE_CUE_MS or extended_pause))
                        or (target_reached and soft_boundary)
                        or exceeds_cap
                    )
                )
            ):
                emit()
        pending.append(cue)
    emit()
    # Safety check: grouping may move subtitle boundaries, but must not delete,
    # repeat or reorder any recognized word.
    expected = " ".join(" ".join(piece["text"].split()) for piece in cues)
    actual = " ".join(" ".join(piece["text"].split()) for piece in result)
    if expected != actual:
        raise WorkflowError("QA failed: regrouping modified spoken transcript text")
    return validate_cues(result)


def count_overlong_cues(cues: list[Cue], language: str) -> int:
    """Count grouped cues that exceed the duration (plus grace) or character limits."""
    limits = GROUPING[language]
    return sum(
        cue["end"] - cue["start"] > limits["max_ms"] + TAIL_GRACE_MS
        or len(cue["text"]) > limits["max_chars"]
        for cue in cues
    )


def validate_cues(cues: list[Cue]) -> list[Cue]:
    """Check that there are cues, with positive durations and in time order."""
    if not cues:
        raise WorkflowError("Transcript contains no spoken text")
    for i, cue in enumerate(cues):
        if cue["start"] < 0 or cue["end"] <= cue["start"]:
            raise WorkflowError(f"Invalid cue timing at cue #{i + 1}")
        if i and cue["start"] < cues[i - 1]["start"]:
            raise WorkflowError(f"Out-of-order subtitle timing at cue #{i + 1}")
        # Overlapping cues are legitimate (two people talking), so they are kept.
    return cues


def render_srt(cues: list[Cue]) -> str:
    """Format cues as SRT subtitle text."""
    return (
        "\n\n".join(
            f"{i}\n{srt_timestamp(cue['start'])} --> {srt_timestamp(cue['end'])}\n{cue['text']}"
            for i, cue in enumerate(cues, 1)
        )
        + "\n"
    )


def save_text_atomic(path: Path, content: str) -> None:
    """Write a file in one step, so an interruption can't leave it half written."""
    temp = path.with_suffix(path.suffix + ".partial")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read_transcript(path: Path) -> list[Cue]:
    """Read saved MacWhisper output, either JSON or SRT."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".srt":
        return parse_srt(text, repair=True)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WorkflowError("MacWhisper returned invalid JSON") from exc
    return parse_macwhisper_json(data)


def run_mw(command: list[str]) -> tuple[int, str]:
    """Run MacWhisper, showing its error messages and also returning them.

    A pseudo-terminal is used so that its progress display keeps working.
    """
    print(f"    $ {' '.join(command[:2])} ...", flush=True)
    reader, writer = os.openpty()
    chunks = []
    try:
        try:
            process = subprocess.Popen(command, stderr=writer)
        finally:
            os.close(writer)
        with process:
            while True:
                try:
                    chunk = os.read(reader, 4096)
                except OSError:  # some systems raise this once the program exits
                    break
                if not chunk:
                    break
                chunks.append(chunk)
                sys.stderr.write(chunk.decode(errors="replace"))
                sys.stderr.flush()
    finally:
        os.close(reader)
    return process.returncode, b"".join(chunks).decode(errors="replace")


def transcribe(mp3: Path, output: Path, model: str | None, language: str) -> None:
    """Run MacWhisper on an MP3, saving in the format given by output's extension.

    Speaker detection is requested only for JSON.
    """
    if not shutil.which("mw"):
        raise WorkflowError("MacWhisper CLI 'mw' is required to transcribe")
    tmp = output.with_suffix(f".partial{output.suffix}")
    tmp.unlink(missing_ok=True)
    try:
        returncode, messages = run_mw(
            [
                "mw",
                "transcribe",
                str(mp3),
                *(["--model", model] if model else []),
                "--language",
                language,
                "--speakers" if output.suffix == ".json" else "--no-speakers",
                "--format",
                output.suffix.lstrip("."),
                "--output",
                str(tmp),
                "--overwrite",
            ]
        )
        if returncode:
            wants_json = output.suffix == ".json"
            # mw prints the episode title, which could itself contain "Pro".
            if re.search(r"\bPro\b", messages.replace(mp3.stem, "")):
                raise ProRequiredError(
                    "JSON format is not available in the free version of MacWhisper. "
                    "Set format = srt under [transcription] in config.ini."
                    if wants_json
                    else "MacWhisper says this needs Pro. Choose a free model under [models] "
                    "in config.ini."
                )
            hint = " Without MacWhisper Pro, set format = srt in config.ini." if wants_json else ""
            raise WorkflowError(f"MacWhisper failed ({returncode}).{hint}")
        if not is_valid_file(tmp):
            raise WorkflowError("MacWhisper produced no transcript; check its CLI permissions")
        read_transcript(tmp)  # validate before retaining output
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)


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
    cues: list[Cue],
    srt: str,
    audio_ms: int | None = None,
    auto_captions: bool = False,
) -> dict[str, Any]:
    """Check that the SRT matches the cues, and collect warnings to review."""
    round_trip = parse_srt(srt)
    if round_trip != cues:
        raise WorkflowError("QA failed: SRT round-trip modified the transcript")
    last_speech = max(x["end"] for x in cues)
    estimated_words = sum(len(x["text"].split()) for x in cues)
    warnings = []
    if estimated_words > MAX_LESSON_WORDS:
        warnings.append(
            f"More than {MAX_LESSON_WORDS:,} space-delimited words; LingQ may split the lesson. "
            "This is an estimate, especially for Korean."
        )
    if audio_ms is not None and audio_ms >= MIN_AUDIO_TO_CHECK_MS:
        edge_gap_limit = max(EDGE_GAP_MIN_MS, int(audio_ms * EDGE_GAP_FRACTION))
        trailing_ms = audio_ms - last_speech
        if trailing_ms > edge_gap_limit:
            warnings.append(
                f"Transcript ends {trailing_ms / 1000:.0f}s before the audio; "
                "verify that no spoken material was omitted."
            )
        if cues[0]["start"] > edge_gap_limit:
            warnings.append("The first transcript cue starts unusually late; check the beginning.")
    return {
        "cue_count": len(cues),
        "first_speech_ms": cues[0]["start"],
        "last_speech_ms": last_speech,
        "audio_duration_ms": audio_ms,
        "estimated_space_delimited_words": estimated_words,
        "warnings": warnings,
        "automatic_youtube_captions_used": auto_captions,
    }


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


def check_language(saved: dict[str, Any], language: str, folder: Path) -> None:
    """Stop before mixing two languages in one folder."""
    previous = saved.get("language")
    if previous and previous != language:
        raise WorkflowError(
            f"{folder} already contains {previous} transcripts; "
            f"choose a different --output-dir for {language}"
        )


def check_layout(folder: Path, old_names: tuple[str, ...]) -> None:
    """Refuse to touch a folder made by the previous layout."""
    if any((folder / name).exists() for name in old_names):
        raise WorkflowError(
            f"{folder} uses the old layout, so nothing was changed. "
            "Use a different --output-dir to download it again."
        )


def wants_macwhisper(mode: str, captions: set[str]) -> bool:
    """Decide whether to transcribe, given which caption types are usable."""
    if mode == "no_manual":
        return "manual" not in captions
    if mode == "missing_any":
        return not {"manual", "auto"} <= captions
    return mode == "always"


def process_episode(
    url: str,
    info: dict[str, Any],
    stem: str,
    deliver_dir: Path,
    extras_dir: Path,
    options: Options,
    *,
    pairs_only: bool,
) -> dict[str, Any]:
    """Produce one episode's MP3 and SRT, keeping the source material in extras_dir.

    With pairs_only, the MP3 is placed in deliver_dir only when it has an SRT.
    """
    deliver_dir.mkdir(parents=True, exist_ok=True)
    extras_dir.mkdir(parents=True, exist_ok=True)
    report_file = extras_dir / "report.json"
    report: dict[str, Any] = {
        "video_id": str(info["id"]),
        "title": " ".join(str(info.get("title") or "Untitled Video").split()),
        "url": url,
        "filename_stem": stem,
        "language": options.language,
        "model": options.model or "selected in MacWhisper",
        "macwhisper_setting": options.macwhisper,
        "priority": list(options.priority),
        "sources": {},
        "status": "processing",
        "updated_utc": utc_now(),
    }
    write_json(report_file, report)
    try:
        delivered_mp3 = deliver_dir / f"{stem}.mp3"
        audio_dir = extras_dir if pairs_only else deliver_dir
        mp3 = (
            delivered_mp3
            if is_valid_file(delivered_mp3)
            else download_mp3(url, audio_dir, options.cookies, f"{stem}.mp3")
        )
        duration = audio_duration_ms(mp3)
        transcripts: dict[str, str] = {}
        failures: list[str] = []

        def add_transcript(source: str, cues: list[Cue]) -> dict[str, Any]:
            """Check one source's cues and remember its SRT text."""
            srt = render_srt(cues)
            qa = audit(cues, srt, duration, auto_captions=(source == "auto"))
            transcripts[source] = srt
            report["sources"][source] = {"status": "complete", "qa": qa}
            return qa

        def record_failure(source: str, exc: Exception) -> None:
            """Note a failed source without stopping the others."""
            report["sources"][source] = {"status": "failed", "error": str(exc)}
            failures.append(f"{source}: {exc}")
            print(f"    FAILED [{source}]: {exc}", file=sys.stderr, flush=True)

        for kind in CAPTION_KINDS:
            code = select_subtitle(info, options.language, kind)
            saved = extras_dir / f"{kind}.srt"
            if code is None and not is_valid_file(saved):
                report["sources"][kind] = {"status": "not_available"}
                continue
            try:
                if code is not None:
                    download_youtube_subtitles(
                        url, code, extras_dir, options.cookies, kind, saved.name
                    )
                add_transcript(kind, parse_srt(saved.read_text(encoding="utf-8-sig")))
            except Exception as exc:
                record_failure(kind, exc)

        wanted = extras_dir / f"macwhisper.{options.transcript_format}"
        others = [wanted.with_suffix(f".{name}") for name in TRANSCRIPT_FORMATS]
        saved = next((path for path in (wanted, *others) if is_valid_file(path)), None)
        run_macwhisper = wants_macwhisper(options.macwhisper, set(transcripts))
        # A saved transcript is always used; the setting only controls new ones.
        if run_macwhisper or saved:
            try:
                if run_macwhisper and (options.force or not saved):
                    transcribe(mp3, wanted, options.model, options.language)
                    for path in others:
                        if path != wanted:
                            path.unlink(missing_ok=True)  # now out of date
                    saved = wanted
                original = read_transcript(saved)
                grouped = group_macwhisper_cues(original, options.language)
                qa = add_transcript("macwhisper", grouped)
                overlong = count_overlong_cues(grouped, options.language)
                if overlong:
                    qa["warnings"].append(
                        f"{overlong} SRT cues exceed grouping limits; "
                        "timestamps and words were preserved"
                    )
            except ProRequiredError:
                raise
            except Exception as exc:
                record_failure("macwhisper", exc)
        else:
            report["sources"]["macwhisper"] = {"status": "skipped"}

        chosen = next((source for source in options.priority if source in transcripts), None)
        srt_file = deliver_dir / f"{stem}.srt"
        if chosen:
            if mp3 != delivered_mp3:
                mp3.replace(delivered_mp3)
            save_text_atomic(srt_file, transcripts[chosen])
            report["import_source"] = chosen
            print(f"    READY [{chosen}]: {srt_file}", flush=True)
            for warning in report["sources"][chosen]["qa"]["warnings"]:
                print(f"    CHECK [{chosen}]: {warning}")
        else:
            # Don't leave an outdated or unpaired file looking ready to import.
            srt_file.unlink(missing_ok=True)
            if pairs_only and mp3 == delivered_mp3:
                mp3.replace(extras_dir / mp3.name)
            failures.append(f"no transcript available from: {', '.join(options.priority)}")

        report["status"] = "failed" if not chosen else "partial" if failures else "complete"
        if failures:
            report["errors"] = failures
    except ProRequiredError:
        raise
    except Exception as exc:
        report["status"] = "failed"
        report["errors"] = [str(exc)]
    report["updated_utc"] = utc_now()
    write_json(report_file, report)
    return report


def process_video(url: str, base_dir: Path, options: Options) -> dict[str, Any]:
    """Process one video into its own folder (URL-list mode)."""
    print(f"\nChecking: {url}", flush=True)
    info = get_info(url, options.cookies)
    video_id = slug(str(info["id"]))
    title = " ".join(str(info.get("title") or "Untitled Video").split())
    # The ID suffix finds the same folder again even if the video is renamed.
    existing = sorted(f for f in base_dir.glob(f"*__{video_id}") if f.is_dir())
    folder = existing[0] if existing else base_dir / f"{slug(title)}__{video_id}"
    check_layout(folder, ("audio.mp3", "youtube_url.txt", "ko", "es"))
    saved = read_saved_json(folder / EXTRAS_FOLDER / "report.json")
    check_language(saved, options.language, folder)
    stem = slug(str(saved.get("filename_stem") or title))
    folder.mkdir(parents=True, exist_ok=True)
    video_url = str(info.get("webpage_url") or url)
    save_text_atomic(folder / "info.txt", f"Title: {title}\nURL: {video_url}\n")
    return process_episode(
        video_url, info, stem, folder, folder / EXTRAS_FOLDER, options, pairs_only=False
    )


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


def write_episode_list(folder: Path, entries: list[dict[str, str]]) -> None:
    """Write every episode's title and link, in playlist order."""
    blocks = [f"Title: {episode['title']}\nURL: {episode['url']}" for episode in entries]
    save_text_atomic(folder / "episodes.txt", "\n\n".join(blocks) + "\n")


VIDEO_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]+)")


def video_id_from_url(url: str) -> str | None:
    """Return the video ID in a YouTube link, if it has a recognizable one."""
    match = VIDEO_ID_RE.search(url)
    return match.group(1) if match else None


def already_processed(report: dict[str, Any], language: str, retry: bool = False) -> bool:
    """True if an earlier run finished this episode.

    Failed and partly successful episodes count too, unless retry is set.
    """
    finished = ("complete",) if retry else ("complete", "partial", "failed")
    return report.get("status") in finished and report.get("language") == language


def saved_episode_report(
    folder: Path, layout: str, names: dict[str, str], episode: dict[str, str]
) -> dict[str, Any]:
    """Find an episode's report from an earlier run, or return nothing."""
    video_id = episode.get("id") or video_id_from_url(episode["url"])
    stem = names.get(video_id or "")
    if not stem:
        return {}
    path = (
        folder / EXTRAS_FOLDER / stem / "report.json"
        if layout == "bulk"
        else folder / stem / EXTRAS_FOLDER / "report.json"
    )
    return read_saved_json(path)


def process_collection(
    folder: Path,
    title: str,
    episodes: list[dict[str, str]],
    options: Options,
    report_extra: dict[str, Any],
    known_info: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Process a group of videos into one folder (a playlist, or a batch of URLs).

    Returns the exit status: 0 if all episodes completed, otherwise 1.
    """
    known_info = known_info or {}
    extras = folder / EXTRAS_FOLDER
    bulk = folder / BULK_FOLDER
    state_file = extras / "folder.json"
    check_language(read_saved_json(state_file), options.language, folder)
    extras.mkdir(parents=True, exist_ok=True)
    if options.layout == "bulk":
        bulk.mkdir(exist_ok=True)
    # Written before processing, so an interrupted run still records its language.
    write_json(state_file, {"language": options.language})
    names_file = extras / "filenames.json"
    names = load_episode_names(names_file)
    write_episode_list(folder, episodes)
    print(f"{title} | {len(episodes)} videos | {folder}", flush=True)
    successes = 0
    pairs = 0
    processed = 0
    skipped = 0
    failures = []
    used_auto = []
    for index, episode in enumerate(episodes, 1):
        if options.limit:
            saved = saved_episode_report(folder, options.layout, names, episode)
            if not options.force and already_processed(saved, options.language, options.retry):
                skipped += 1
                episode["title"] = str(saved.get("title") or episode["title"])
                episode["url"] = str(saved.get("url") or episode["url"])
                print(f"[{index}/{len(episodes)}] Skipping, already processed: {episode['title']}")
                continue
            if processed >= options.limit:
                print(f"Reached --limit {options.limit}; run again to continue.")
                break
        processed += 1
        print(f"[{index}/{len(episodes)}] {episode['title']}", flush=True)
        try:
            video_info = known_info.get(episode["url"]) or get_info(episode["url"], options.cookies)
            episode.setdefault("id", str(video_info["id"]))
            # Favor the exact full video title over possible flat-list placeholders.
            episode["title"] = " ".join(str(video_info.get("title") or episode["title"]).split())
            episode["url"] = str(video_info.get("webpage_url") or episode["url"])
            stem = choose_episode_stem(episode["id"], episode["title"], names)
            write_json(names_file, names)  # persist after every completed title lookup
            if options.layout == "bulk":
                deliver_dir, episode_extras = bulk, extras / stem
                info_dir = episode_extras
            else:
                deliver_dir = info_dir = folder / stem
                episode_extras = deliver_dir / EXTRAS_FOLDER
            info_dir.mkdir(parents=True, exist_ok=True)
            save_text_atomic(
                info_dir / "info.txt", f"Title: {episode['title']}\nURL: {episode['url']}\n"
            )
            result = process_episode(
                episode["url"],
                video_info,
                stem,
                deliver_dir,
                episode_extras,
                options,
                pairs_only=options.layout == "bulk",
            )
        except ProRequiredError:
            raise
        except Exception as exc:
            result = {"status": "failed", "errors": [str(exc)]}
            print(f"    FAILED: {exc}", file=sys.stderr)
        if result["status"] == "complete":
            successes += 1
        else:
            failures.append(
                {
                    "id": episode.get("id"),
                    "title": episode["title"],
                    "status": result["status"],
                    "errors": result.get("errors", []),
                }
            )
        if result.get("import_source"):
            pairs += 1
        if result.get("import_source") == "auto":
            used_auto.append(episode["title"])
        # Keep URL/title index up to date even if a later episode fails.
        write_episode_list(folder, episodes)
    write_episode_list(folder, episodes)
    write_json(
        folder / "report.json",
        {
            "title": title,
            **report_extra,
            "language": options.language,
            "total": len(episodes),
            "processed": processed,
            "skipped_already_processed": skipped,
            "complete": successes,
            "partial_or_failed": len(failures),
            "failures": failures,
            "used_automatic_captions": used_auto,
            "updated_utc": utc_now(),
        },
    )
    where = bulk if options.layout == "bulk" else folder
    print(
        f"\nFinished: {successes} fully complete; {len(failures)} partial/failed"
        f"{f'; {skipped} skipped (already processed)' if skipped else ''}."
        f"\nMP3/SRT pairs ready to import: {pairs}, in {where}"
    )
    if used_auto:
        print(f"Episodes using automatic captions (see report.json): {len(used_auto)}")
    for failure in failures:
        print(f"  {failure['title']}: {'; '.join(failure['errors'])}", file=sys.stderr)
    return 1 if failures else 0


def process_playlist(playlist_url: str, base_dir: Path, options: Options) -> int:
    """Process every video in a playlist into a folder named after it."""
    info, episodes = get_playlist_info(playlist_url, options.cookies)
    playlist_id = slug(str(info.get("id") or "playlist"))
    title = " ".join(str(info.get("title") or "YouTube Playlist").split())
    # Reuse an existing playlist folder by ID even if YouTube renamed the playlist.
    # The ID suffix prevents collisions between identically named playlists.
    existing = sorted(p for p in base_dir.glob(f"*__{playlist_id}") if p.is_dir())
    folder = existing[0] if existing else base_dir / f"{slug(title)}__{playlist_id}"
    check_layout(folder, ("Reports", "MP3"))
    extra = {"playlist_id": playlist_id, "playlist_url": playlist_url}
    return process_collection(folder, title, episodes, options, extra)


def process_url_batch(
    urls: list[str], base_dir: Path, options: Options, batch_name: str | None
) -> int:
    """Process a list of URLs into one folder, like a playlist.

    The folder is named by batch_name, or after the first video.
    """
    known_info = {}
    if batch_name:
        name = slug(batch_name)
    else:
        print(f"\nChecking: {urls[0]}", flush=True)
        try:
            known_info[urls[0]] = get_info(urls[0], options.cookies)
        except WorkflowError as exc:
            raise WorkflowError(
                f"Cannot name the folder after the first video ({exc}); use --batch-name"
            ) from exc
        name = slug(str(known_info[urls[0]].get("title") or "Untitled Video"))
    episodes = []
    for url in urls:
        episode = {"url": url, "title": url}
        if video_id := video_id_from_url(url):
            episode["id"] = video_id
        episodes.append(episode)
    return process_collection(base_dir / name, name, episodes, options, {}, known_info)


def load_settings(config_file: Path) -> Settings:
    """Read the config file, using defaults for anything it doesn't set.

    A relative output directory is measured from the config file's folder.
    """
    config = configparser.ConfigParser(interpolation=None)
    values: dict[str, str] = {}
    try:
        if config_file.is_file():
            config.read_string(config_file.read_text(encoding="utf-8-sig"))
        for section in config.sections():
            for key, value in config.items(section):
                if key not in CONFIG_KEYS.get(section, ()):
                    raise ValueError(f"unknown setting '{key}' under [{section}]")
                values[key] = value.strip().strip("\"'")
                # A blank limit means no limit.
                if not values[key] and section != "limits":
                    raise ValueError(f"'{key}' is empty")
        macwhisper = values.get("macwhisper", DEFAULT_MACWHISPER).lower()
        if macwhisper not in MACWHISPER_MODES:
            raise ValueError(f"macwhisper must be one of: {', '.join(MACWHISPER_MODES)}")
        priority = DEFAULT_PRIORITY
        if "priority" in values:
            names = [name.strip().lower() for name in values["priority"].split(",")]
            priority = tuple(name for name in names if name)
            unknown = set(priority) - set(TRANSCRIPT_SOURCES)
            if not priority or unknown or len(set(priority)) != len(priority):
                raise ValueError(f"priority must list some of: {', '.join(TRANSCRIPT_SOURCES)}")
    except (configparser.Error, ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read {config_file}: {exc}") from exc
    transcript_format = values.get("format", DEFAULT_FORMAT).lower()
    if transcript_format not in TRANSCRIPT_FORMATS:
        raise WorkflowError(
            f"Cannot read {config_file}: format must be one of: {', '.join(TRANSCRIPT_FORMATS)}"
        )
    layouts = {
        key: values.get(key, default).lower()
        for key, default in (
            ("playlist_layout", DEFAULT_PLAYLIST_LAYOUT),
            ("urls_layout", DEFAULT_URLS_LAYOUT),
        )
    }
    for key, value in layouts.items():
        if value not in LAYOUTS:
            raise WorkflowError(
                f"Cannot read {config_file}: {key} must be one of: {', '.join(LAYOUTS)}"
            )
    limits = {}
    for key in ("playlist", "urls"):
        try:
            limit = int(values.get(key) or 0)
        except ValueError:
            raise WorkflowError(
                f"Cannot read {config_file}: {key} under [limits] must be a whole number"
            ) from None
        limits[key] = limit if limit > 0 else None  # below 1 means no limit
    directory = Path(values.get("directory", DEFAULT_OUTPUT_DIR)).expanduser()
    models = {key: values[key] for key in ("default", *LANGUAGES) if key in values}
    return Settings(
        config_file.parent / directory,
        macwhisper,
        priority,
        transcript_format,
        models,
        layouts["playlist_layout"],
        layouts["urls_layout"],
        limits["playlist"],
        limits["urls"],
    )


def build_parser() -> argparse.ArgumentParser:
    """Define the command-line options."""
    parser = argparse.ArgumentParser(
        description="YouTube → MP3 + timed SRT for LingQ (audio only, no video download)"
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
        help="Process an entire playlist",
    )
    parser.add_argument(
        "--language",
        "-l",
        default="ko",
        choices=LANGUAGES,
        help="Transcript language (default: ko; Spanish: es)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help=f"Destination (default: {CONFIG_FILENAME} setting, else {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--layout",
        choices=LAYOUTS,
        help="bulk: one folder of MP3/SRT pairs; episode: a folder per video "
        f"(default: {CONFIG_FILENAME} setting, else bulk for playlists and episode for URL lists)",
    )
    parser.add_argument(
        "--batch-name",
        help="Name for the folder of a URL-list run with the bulk layout "
        "(default: the first video's title)",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        metavar="COUNT",
        help="Process at most COUNT videos this run, skipping any that an earlier run "
        "already processed, so the next run continues where this one stopped. "
        f"0 means no limit (default: {CONFIG_FILENAME} setting, else no limit)",
    )
    parser.add_argument(
        "--retry",
        action="store_true",
        help="With --limit, don't skip videos that failed or only partly worked earlier",
    )
    parser.add_argument("--model", help="Override the MacWhisper model ID for this run")
    parser.add_argument(
        "--macwhisper",
        choices=MACWHISPER_MODES,
        help=f"When to transcribe (default: {CONFIG_FILENAME} setting, else {DEFAULT_MACWHISPER})",
    )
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
        "--force", action="store_true", help="Re-run MacWhisper even if a saved transcript exists"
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


def already_processed_url(url: str, base_dir: Path, language: str, retry: bool) -> bool:
    """True if this video's folder holds a finished report from an earlier run."""
    video_id = video_id_from_url(url)
    if not video_id:
        return False
    for folder in base_dir.glob(f"*__{slug(video_id)}"):
        report = read_saved_json(folder / EXTRAS_FOLDER / "report.json")
        if already_processed(report, language, retry):
            return True
    return False


def process_url_list(urls: list[str], base_dir: Path, options: Options) -> int:
    """Process each video into its own folder, continuing past failures.

    Returns the exit status.
    """
    successes = 0
    skipped = 0
    processed = 0
    failures = []
    for i, url in enumerate(urls, 1):
        if options.limit:
            if not options.force and already_processed_url(
                url, base_dir, options.language, options.retry
            ):
                skipped += 1
                print(f"[{i}/{len(urls)}] Skipping, already processed: {url}")
                continue
            if processed >= options.limit:
                print(f"Reached --limit {options.limit}; run again to continue.")
                break
        processed += 1
        print(f"[{i}/{len(urls)}]", flush=True)
        try:
            result = process_video(url, base_dir, options)
            if result["status"] != "complete":
                raise WorkflowError("; ".join(result["errors"]))
            successes += 1
        except ProRequiredError:
            raise
        except Exception as exc:
            failures.append((url, str(exc)))
            print(f"  FAILED: {exc}", file=sys.stderr, flush=True)
    print(
        f"\nFinished: {successes} succeeded; {len(failures)} failed"
        f"{f'; {skipped} skipped (already processed)' if skipped else ''}."
    )
    for url, reason in failures:
        print(f"  {url}: {reason}", file=sys.stderr)
    if successes:
        print("Each video folder has a matching MP3 and SRT to import into LingQ.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line: a single playlist or a file of video URLs."""
    args = build_parser().parse_args(argv)
    script_dir = Path(__file__).resolve().parent
    try:
        ensure_tools()
        if args.playlist and args.urls is not None:
            raise WorkflowError("Use either a URL-list file or --playlist/--pl, not both")
        settings = load_settings(script_dir / CONFIG_FILENAME)
        layout = args.layout or (
            settings.playlist_layout if args.playlist else settings.urls_layout
        )
        limit = (
            args.limit
            if args.limit is not None
            else (settings.playlist_limit if args.playlist else settings.urls_limit)
        )
        limit = limit if limit and limit > 0 else None  # below 1 means no limit
        if args.batch_name and (args.playlist or layout != "bulk"):
            raise WorkflowError("--batch-name only applies to a URL list with the bulk layout")
        # Read the inputs before creating anything, so a bad file fails cleanly.
        urls = [] if args.playlist else read_url_file(args.urls or script_dir / "youtube_urls.txt")
        options = Options(
            language=args.language,
            cookies=[] if args.no_browser_cookies else ["--cookies-from-browser", args.browser],
            force=args.force,
            model=args.model
            or settings.models.get(args.language)
            or settings.models.get("default"),
            macwhisper=args.macwhisper or settings.macwhisper,
            priority=settings.priority,
            transcript_format=settings.transcript_format,
            layout=layout,
            limit=limit,
            retry=args.retry,
        )
        base_dir = (args.output_dir or settings.output_dir).expanduser().resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        if args.playlist:
            return process_playlist(args.playlist, base_dir, options)
        auth = "disabled" if args.no_browser_cookies else f"browser: {args.browser}"
        print(
            f"Found {len(urls)} URLs | language={args.language} | "
            f"folder={base_dir} | cookies={auth}"
        )
        if layout == "bulk":
            return process_url_batch(urls, base_dir, options, args.batch_name)
        return process_url_list(urls, base_dir, options)
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130  # the usual exit status for Ctrl+C


if __name__ == "__main__":
    sys.exit(main())
