"""Reading, cleaning and writing subtitle cues."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any, TypedDict

from ..errors import WorkflowError


SRT_TIME_RE = re.compile(
    r"^(\d{2,}):(\d{2}):(\d{2})[,\.](\d{3})\s*-->\s*"
    r"(\d{2,}):(\d{2}):(\d{2})[,\.](\d{3})(?:\s+.*)?$"
)


@dataclass(frozen=True)
class Cleanup:
    """What to remove from subtitle text: labels, not naturally spoken text.

    The lists come from config.ini. General words and repeats are always kept.
    """

    markers: frozenset[str]  # a whole line that is only one of these, lowercase
    speaker_label: re.Pattern[str] | None  # the start of a line such as "Speaker 1:"


NO_CLEANUP = Cleanup(frozenset(), None)

# Speech recognition occasionally stamps a word or comma slightly wrong. Errors up to
# MAX_TIMING_JITTER_MS are repaired; anything larger is treated as bad output.
MAX_TIMING_JITTER_MS = 2000
MIN_SEGMENT_MS = 100


class _CueTimes(TypedDict):
    start: int  # milliseconds from the start of the audio
    end: int
    text: str


class Cue(_CueTimes, total=False):
    """One subtitle: a time range and its text, plus a speaker when known."""

    speaker: str


def milliseconds(hours: str, minutes: str, seconds: str, millis: str) -> int:
    """Convert the parts of a subtitle timestamp to milliseconds."""
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(millis)


def srt_timestamp(ms: int) -> str:
    """Format milliseconds as an SRT timestamp (HH:MM:SS,mmm)."""
    hours, rest = divmod(max(0, int(ms)), 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def prepare_text(raw_text: str, cleanup: Cleanup = NO_CLEANUP) -> str:
    """Strip subtitle markup, and the speaker labels and [music]-style markers in `cleanup`.

    Spoken words are never corrected or deduplicated.
    """
    lines = []
    for line in str(raw_text).replace("\\N", "\n").splitlines():
        line = re.sub(r"\{\\[^}]*\}", "", line)  # subtitle positioning codes
        line = re.sub(
            r"</?(?:i|b|u|font|c|v|ruby|rt)(?:\.[^>]*)?(?:\s+[^>]*)?>", "", line, flags=re.I
        )
        line = html.unescape(line).strip()
        if cleanup.speaker_label:
            line = cleanup.speaker_label.sub("", line).strip()
        if line.casefold() in cleanup.markers:
            continue
        if line:
            lines.append(line)
    return " ".join(lines)


VTT_TIME_RE = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})")


def vtt_to_srt(source: str) -> str:
    """Turn WebVTT text into SRT text: no header or notes, hours in every time, numbered cues."""
    source = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = []
    for block in re.split(r"\n\s*\n", source.strip()):
        lines = [line for line in block.split("\n") if line.strip()]
        if not lines or lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        timing = next((i for i, line in enumerate(lines[:2]) if "-->" in line), -1)
        if timing < 0:
            raise WorkflowError(f"Unexpected subtitle cue; timing line missing: {block[:100]!r}")
        start, _, rest = lines[timing].partition("-->")
        times = []
        for part in (start, rest.strip().split(maxsplit=1)[0] if rest.strip() else ""):
            found = VTT_TIME_RE.fullmatch(part.strip())
            if not found:
                raise WorkflowError(f"Unreadable subtitle time: {lines[timing][:100]!r}")
            hours, minutes, seconds, millis = found.groups()
            times.append(f"{int(hours or 0):02}:{minutes}:{seconds},{millis}")
        blocks.append(
            f"{len(blocks) + 1}\n{times[0]} --> {times[1]}\n" + "\n".join(lines[timing + 1 :])
        )
    return "\n\n".join(blocks) + "\n"


def parse_srt(source: str, *, repair: bool = False, cleanup: Cleanup = NO_CLEANUP) -> list[Cue]:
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
        text = prepare_text("\n".join(lines[timing_idx + 1 :]), cleanup)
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


def parse_macwhisper_json(data: dict[str, Any], cleanup: Cleanup = NO_CLEANUP) -> list[Cue]:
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
        text = prepare_text(seg.get("text", ""), cleanup)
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
