"""Joining short speech-recognition segments into readable subtitles."""

from __future__ import annotations

import re

from ..errors import WorkflowError
from .languages import LanguageProfile
from .subtitles import Cue, validate_cues


# Readable subtitles, not one-word chunks. A long, continuous utterance is still split at the
# limits of the language (see languages.py). They only shape the subtitles: recognized words
# are never removed or rewritten.
SENTENCE_END_RE = re.compile(
    r"(?:[.!?。？！؟۔।॥](?![.!?。？！؟۔।॥])|[.!?。？！؟۔।॥]{2,})[\"'’”)]*$"
)
SOFT_END_RE = re.compile(r"[,;:，；：،、][\"'’”)]*$")
SHORT_TAIL_CHARS = 4  # in a language written without spaces, a tail this short stays attached

# How segments are joined into subtitles (see _ends_group).
SHORT_PAUSE_MS = 350  # a gap this long can end a subtitle that is long enough
PAUSE_MS = 950  # a gap this long ends a subtitle that has run at least MIN_PAUSE_CUE_MS
LONG_PAUSE_MS = 1700  # a gap this long always ends a subtitle
MIN_PAUSE_CUE_MS = 1500
TAIL_GRACE_MS = 1500  # extra time allowed to finish a sentence with a short last piece


def _merge(group: list[Cue], joiner: str) -> Cue:
    """Combine a group of segments into one subtitle."""
    return {
        "start": group[0]["start"],
        "end": max(piece["end"] for piece in group),
        "text": joiner.join(piece["text"] for piece in group),
    }


def _is_short(text: str, spaced: bool) -> bool:
    """Whether a piece of text is only a word or two (or a few characters, with no spaces)."""
    return len(text.split()) <= 2 if spaced else len(text.strip()) <= SHORT_TAIL_CHARS


def _ends_group(group: list[Cue], cue: Cue, profile: LanguageProfile) -> bool:
    """Decide whether the subtitle being built should end before the next segment."""
    previous = group[-1]
    group_start = group[0]["start"]
    group_end = max(piece["end"] for piece in group)
    projected_duration = max(group_end, cue["end"]) - group_start
    spaces = len(group) if profile.join_with_space else 0
    projected_length = sum(len(piece["text"]) for piece in group) + spaces + len(cue["text"])
    gap = cue["start"] - previous["end"]
    current_duration = group_end - group_start
    previous_text = previous["text"].strip()

    # Never combine one speaker's words with another's, even when they overlap.
    previous_speaker, speaker = previous.get("speaker"), cue.get("speaker")
    speaker_changed = (
        previous_speaker is not None and speaker is not None and previous_speaker != speaker
    )
    # An ellipsis (an unfinished thought) is not a sentence end.
    sentence_end = bool(SENTENCE_END_RE.search(previous_text)) and not previous_text.endswith(
        ("...", "…")
    )
    pause = gap >= PAUSE_MS
    extended_pause = gap >= LONG_PAUSE_MS
    soft_boundary = gap >= SHORT_PAUSE_MS or bool(SOFT_END_RE.search(previous_text))
    target_reached = current_duration >= profile.target_ms
    exceeds_cap = projected_duration > profile.max_ms or projected_length > profile.max_chars
    # Don't leave the last short word of a sentence in a subtitle of its own
    # (e.g. '있어요.'); allow a little extra time to finish the sentence.
    short_sentence_tail = (
        not speaker_changed
        and not sentence_end
        and gap < TAIL_GRACE_MS
        and _is_short(cue["text"], profile.join_with_space)
        and bool(SENTENCE_END_RE.search(cue["text"].strip()))
        and projected_duration <= profile.max_ms + TAIL_GRACE_MS
        and projected_length <= profile.max_chars
    )
    return (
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
    )


def group_macwhisper_cues(cues: list[Cue], profile: LanguageProfile) -> list[Cue]:
    """Merge speech-recognition segments into readable, time-bounded subtitles.

    Prefer ends of sentences, natural pauses, or commas; enforce the time and
    length limits when speech continues. Every word appears exactly once, in its
    original order, and the saved MacWhisper output keeps the original timings.
    """
    validate_cues(cues)
    groups: list[list[Cue]] = []
    group: list[Cue] = []
    for cue in cues:
        if group and _ends_group(group, cue, profile):
            groups.append(group)
            group = []
        group.append(cue)
    groups.append(group)
    result = [_merge(group, profile.joiner) for group in groups]
    # Safety check: grouping may move subtitle boundaries, but must not delete,
    # repeat or reorder any recognized word.
    expected = profile.joiner.join(" ".join(piece["text"].split()) for piece in cues)
    actual = profile.joiner.join(" ".join(piece["text"].split()) for piece in result)
    if expected != actual:
        raise WorkflowError("QA failed: regrouping modified spoken transcript text")
    return validate_cues(result)


def count_overlong_cues(cues: list[Cue], profile: LanguageProfile) -> int:
    """Count grouped cues that exceed the duration (plus grace) or character limits."""
    return sum(
        cue["end"] - cue["start"] > profile.max_ms + TAIL_GRACE_MS
        or len(cue["text"]) > profile.max_chars
        for cue in cues
    )
