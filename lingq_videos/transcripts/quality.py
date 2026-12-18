"""Quality checks on a finished transcript."""

from __future__ import annotations

from typing import Any

from ..errors import WorkflowError
from .subtitles import Cue, parse_srt


# Checks on the finished transcript.
MAX_LESSON_WORDS = 6000  # above this, LingQ may split the lesson
MIN_AUDIO_TO_CHECK_MS = 60_000  # shorter audio isn't checked for a missing start or end
EDGE_GAP_MIN_MS = 60_000  # a start or end gap must exceed this...
EDGE_GAP_FRACTION = 0.15  # ...and this share of the audio to be flagged


def audit(
    cues: list[Cue],
    srt: str,
    audio_ms: int | None = None,
    auto_captions: bool = False,
    count_words: bool = True,
) -> dict[str, Any]:
    """Check that the SRT matches the cues, and collect warnings to review."""
    round_trip = parse_srt(srt)
    if round_trip != cues:
        raise WorkflowError("QA failed: SRT round-trip modified the transcript")
    last_speech = max(x["end"] for x in cues)
    estimated_words = sum(len(x["text"].split()) for x in cues)
    warnings = []
    # Without spaces between words there is nothing to count, so there is no estimate.
    if count_words and estimated_words > MAX_LESSON_WORDS:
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
