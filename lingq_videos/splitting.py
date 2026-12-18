"""Splitting an episode that is too big for LingQ into parts.

LingQ refuses audio files over 200 MB, and audio over 120 minutes. An episode over the size
limit (see limit_bytes) or over MAX_PART_MINUTES is cut into the fewest equal parts that fit,
each with its own SRT, so the audio can still be imported. The cuts are made in the gaps
between subtitles, so no sentence is cut in half and the transcript doesn't have to be made
again, and the audio is copied, not re-encoded.

The parts are named like the episode with " (1-3)" at the end, and the episode's name is
shortened first so that the whole title still fits LingQ's limit. A small file, parts.json in
the episode's extras folder, says which parts an episode was split into; the upload sends
these instead of the original. In the bulk layout the parts go in the folder of pairs to
import (the original moves to the extras folder, so only files LingQ accepts are left); in
the episode layout they go in a "parts" folder beside the original.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import names as naming
from . import tools
from .errors import WorkflowError
from .files import (
    AUDIO_SUFFIXES,
    BULK_FOLDER,
    EXTRAS_FOLDER,
    MAX_AUDIO_BYTES,
    MIB,
    REPORT_FILE,
    episode_dirs,
    is_valid_file,
    read_saved_json,
    save_text_atomic,
    write_json,
)
from .subtitles import Cue, parse_srt, render_srt

PARTS_FOLDER = "parts"
PARTS_FILE = "parts.json"
# Under the 200 MB LingQ allows a file, and under the 195 MB a request may hold (the SRT goes
# in the same request), so a part is never refused for its size.
DEFAULT_MAX_AUDIO_MB = 190
# LingQ also refuses audio longer than 120 minutes, however small the file is.
MAX_PART_MINUTES = 115
MAX_PART_MS = MAX_PART_MINUTES * 60_000
FILL = 0.95  # how full a part is planned to be, since a recording is not the same size all through
EXTRA_TRIES = 20  # how many more parts than planned are tried before giving up


def too_high_message(name: str) -> str:
    """What to say about a size limit set above what LingQ accepts."""
    return f"{name} can't be over {MAX_AUDIO_BYTES // MIB} MB: LingQ refuses larger audio files"


def limit_bytes(megabytes: float | None, name: str = "--max-mb") -> int:
    """The size over which audio is split: the setting in megabytes, or the built-in size."""
    if megabytes is None:
        return DEFAULT_MAX_AUDIO_MB * MIB
    if megabytes <= 0:
        raise WorkflowError(f"{name} must be more than 0")
    if megabytes * MIB > MAX_AUDIO_BYTES:
        raise WorkflowError(too_high_message(name))
    return int(megabytes * MIB)


@dataclass(frozen=True)
class Part:
    """One part of a split episode: a lesson of its own."""

    title: str
    audio: Path
    subtitles: Path


@dataclass(frozen=True)
class Episode:
    """Where an episode's files are."""

    stem: str
    audio_dir: Path  # where its finished audio and SRT go
    extras_dir: Path
    bulk: bool  # the audio folder is shared by all the episodes

    @classmethod
    def in_collection(cls, folder: Path, stem: str, bulk: bool) -> Episode:
        """An episode of a playlist or batch folder."""
        audio_dir, extras_dir = episode_dirs(folder, "bulk" if bulk else "episode", stem)
        return cls(stem, audio_dir, extras_dir, bulk)

    @classmethod
    def in_video_folder(cls, folder: Path) -> Episode | None:
        """The episode of a video's own folder (a URL-list run), or None if it has none."""
        stem = read_saved_json(folder / EXTRAS_FOLDER / REPORT_FILE).get("filename_stem")
        return cls(str(stem), folder, folder / EXTRAS_FOLDER, False) if stem else None

    @property
    def marker(self) -> Path:
        """The file that says which parts the episode was split into."""
        return self.extras_dir / PARTS_FILE

    @property
    def parts_dir(self) -> Path:
        """Where the parts go."""
        return self.audio_dir if self.bulk else self.audio_dir / PARTS_FOLDER

    def original(self) -> tuple[Path, Path] | None:
        """The episode's audio and SRT, or None if it has no pair."""
        places = [self.audio_dir, *([self.extras_dir] if self.bulk else [])]
        for place in places:
            srt = place / f"{self.stem}.srt"
            for suffix in AUDIO_SUFFIXES:
                audio = place / f"{self.stem}{suffix}"
                if is_valid_file(audio) and is_valid_file(srt):
                    return audio, srt
        return None


def current_parts(episode: Episode, limit: int | None = None) -> list[Part] | None:
    """The parts the episode was split into, or None if it has none that can be used.

    They can be used when every file is there, the original is still the one that was split,
    and (when a limit is given) every part fits it.
    """
    try:
        saved = read_saved_json(episode.marker)
    except WorkflowError:
        return None  # a damaged file: the episode is split again
    parts = []
    for item in saved.get("parts") or []:
        audio = episode.parts_dir / str(item.get("audio"))
        subtitles = episode.parts_dir / str(item.get("subtitles"))
        if not (is_valid_file(audio) and is_valid_file(subtitles)):
            return None
        parts.append(Part(str(item.get("title")), audio, subtitles))
    if not parts:
        return None
    original = episode.original()
    if original and saved.get("audio_bytes") != original[0].stat().st_size:
        return None  # the audio was downloaded again
    if limit and any(part.audio.stat().st_size > limit for part in parts):
        return None
    return parts


def parts_of(folder: Path, stems: Iterable[str]) -> dict[str, list[Part]]:
    """The parts of each split episode of a playlist or batch folder, by the episode's name."""
    bulk = (folder / BULK_FOLDER).is_dir()
    found = {}
    for stem in stems:
        if parts := current_parts(Episode.in_collection(folder, stem, bulk)):
            found[stem] = parts
    return found


def part_titles(stem: str, count: int) -> list[str]:
    """The names of an episode's parts: the name with " (1-3)" at the end, in a title that fits.

    The numbers are as wide as the largest, so the names sort in order and are as long as
    each other, and the episode's name is shortened to leave room for them.
    """
    width = len(str(count))
    endings = [f" ({number:0{width}}-{count})" for number in range(1, count + 1)]
    room = naming.MAX_NAME_BYTES - naming.byte_size(endings[0])
    if room < naming.MAX_NAME_BYTES // 2:
        raise WorkflowError(f"{count} parts are too many to name within LingQ's title limit")
    start = naming.shorten_title(stem, room)
    return [start + ending for ending in endings]


def _gaps(cues: list[Cue]) -> list[tuple[int, int]]:
    """The places the audio can be cut: (time, number of cues before it), where no cue spans."""
    gaps = []
    reach = cues[0]["end"]
    for i in range(1, len(cues)):
        if cues[i]["start"] >= reach:
            gaps.append(((reach + cues[i]["start"]) // 2, i))
        reach = max(reach, cues[i]["end"])
    return gaps


def _choose_cuts(
    gaps: list[tuple[int, int]], duration_ms: int, count: int
) -> list[tuple[int, int]] | None:
    """The cuts that make this many parts of about the same length, or None if the subtitles
    don't have enough different gaps for that."""
    cuts = {
        min(gaps, key=lambda gap: abs(gap[0] - duration_ms * number / count))
        for number in range(1, count)
    }
    return sorted(cuts) if len(cuts) == count - 1 else None


def _slice(cues: list[Cue], first: int, last: int, offset: int) -> list[Cue]:
    """The cues from first up to last, moved back by offset so they start with the part."""
    return [
        {**cue, "start": cue["start"] - offset, "end": cue["end"] - offset}
        for cue in cues[first:last]
    ]


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def _cut(source: Path, start_ms: int, end_ms: int | None, target: Path) -> None:
    """Copy the part of the audio between two times, without re-encoding it."""
    temporary = target.with_name(f"{target.stem}.partial{target.suffix}")
    command = ["ffmpeg", "-y", "-v", "error", "-ss", _seconds(start_ms), "-i", str(source)]
    if end_ms is not None:
        command += ["-t", _seconds(end_ms - start_ms)]
    command += ["-map", "0:a:0", "-c", "copy", "-map_metadata", "0", str(temporary)]
    try:
        tools.run(command)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _forget_parts(episode: Episode) -> None:
    """Delete the parts an earlier split made, and the file that lists them."""
    try:
        saved = read_saved_json(episode.marker)
    except WorkflowError:
        saved = {}
    for item in saved.get("parts") or []:
        for key in ("audio", "subtitles"):
            (episode.parts_dir / str(item.get(key))).unlink(missing_ok=True)
    episode.marker.unlink(missing_ok=True)


def _try_parts(
    audio: Path,
    cues: list[Cue],
    cuts: list[tuple[int, int]],
    duration_ms: int,
    titles: list[str],
    episode: Episode,
    limit: int,
) -> list[Part] | None:
    """Make the parts for these cuts; None (with nothing left behind) if one is too big."""
    starts = [0, *(time for time, _ in cuts)]
    ends: list[int | None] = [*(time for time, _ in cuts), None]
    firsts = [0, *(number for _, number in cuts)]
    lasts = [*firsts[1:], len(cues)]
    # The recording isn't the same size all through, but a part planned far over the limit
    # needn't be cut to find out.
    size = audio.stat().st_size
    for start, end in zip(starts, ends, strict=True):
        length = (end or duration_ms) - start
        if length > MAX_PART_MS or size * length / duration_ms > limit * 1.1:
            return None
    episode.parts_dir.mkdir(parents=True, exist_ok=True)
    made: list[Part] = []
    try:
        for title, start, end, first, last in zip(titles, starts, ends, firsts, lasts, strict=True):
            part = Part(
                title,
                episode.parts_dir / f"{title}{audio.suffix}",
                episode.parts_dir / f"{title}.srt",
            )
            made.append(part)
            _cut(audio, start, end, part.audio)
            save_text_atomic(part.subtitles, render_srt(_slice(cues, first, last, start)))
        if all(part.audio.stat().st_size <= limit for part in made):
            return made
    except BaseException:
        _discard(made)
        raise
    _discard(made)  # one is too big
    return None


def _discard(parts: list[Part]) -> None:
    """Delete the files of parts that were made."""
    for part in parts:
        part.audio.unlink(missing_ok=True)
        part.subtitles.unlink(missing_ok=True)


def _store_original(episode: Episode, audio: Path, subtitles: Path) -> None:
    """In the bulk layout, move the original out of the folder of files to import."""
    if not episode.bulk or audio.parent == episode.extras_dir:
        return
    episode.extras_dir.mkdir(parents=True, exist_ok=True)
    audio.replace(episode.extras_dir / audio.name)
    subtitles.replace(episode.extras_dir / subtitles.name)


def split_episode(
    episode: Episode, limit: int, announce: Callable[[], None] = lambda: None
) -> list[Part] | None:
    """Split an episode whose audio is over the limit. Returns the new parts, or None if
    there was nothing to do (it fits, was split already, or has no audio and SRT).

    `announce` is called once it is clear that the episode is going to be split.
    """
    original = episode.original()
    if original is None:
        return None
    audio, subtitles = original
    size = audio.stat().st_size
    if current_parts(episode, limit):
        _store_original(episode, audio, subtitles)
        return None
    _forget_parts(episode)  # any left from another split are out of date
    duration = tools.audio_duration_ms(audio)
    if size <= limit and (not duration or duration <= MAX_PART_MS):
        return None  # it fits (a length that can't be read is not a reason to split)
    if not duration:
        raise WorkflowError("the length of the audio can't be read, so it can't be split")
    cues = parse_srt(subtitles.read_text(encoding="utf-8-sig"))
    gaps = _gaps(cues)
    announce()
    count = max(2, math.ceil(size / (limit * FILL)), math.ceil(duration / (MAX_PART_MS * FILL)))
    for _ in range(EXTRA_TRIES + 1):
        cuts = _choose_cuts(gaps, duration, count) if gaps else None
        if cuts is not None:
            titles = part_titles(episode.stem, count)
            parts = _try_parts(audio, cues, cuts, duration, titles, episode, limit)
            if parts:
                episode.extras_dir.mkdir(parents=True, exist_ok=True)
                write_json(
                    episode.marker,
                    {
                        "audio": audio.name,
                        "audio_bytes": size,
                        "limit_bytes": limit,
                        "parts": [
                            {"title": p.title, "audio": p.audio.name, "subtitles": p.subtitles.name}
                            for p in parts
                        ],
                    },
                )
                _store_original(episode, audio, subtitles)
                return parts
        count += 1
    raise WorkflowError(
        f"the {size / MIB:.0f} MB audio could not be split into parts of {limit / MIB:.0f} MB "
        f"and {MAX_PART_MINUTES} minutes or less at the gaps between subtitles"
    )


@dataclass
class SplitResult:
    """What a round of splitting did, for the summary."""

    split: list[tuple[str, int]] = field(default_factory=list)  # (episode, number of parts)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (episode, why)

    def add(self, other: SplitResult) -> None:
        """Count another round's results too."""
        self.split += other.split
        self.failed += other.failed


def split_episodes(episodes: Iterable[Episode], limit: int) -> SplitResult:
    """Split every episode that needs it, saying so as it goes; a failure doesn't stop the rest."""
    result = SplitResult()
    for episode in episodes:
        try:
            parts = split_episode(
                episode, limit, lambda e=episode: print(f"Splitting {e.stem}", flush=True)
            )
        except WorkflowError as exc:
            print(f"  SPLIT FAILED: {episode.stem}: {exc}", flush=True)
            result.failed.append((episode.stem, str(exc)))
            continue
        if parts:
            print(f"  Split into {len(parts)} parts", flush=True)
            result.split.append((episode.stem, len(parts)))
    return result


def split_collection(folder: Path, stems: Iterable[str], limit: int) -> SplitResult:
    """Split the episodes of a playlist or batch folder that are over the limit."""
    bulk = (folder / BULK_FOLDER).is_dir()
    return split_episodes((Episode.in_collection(folder, s, bulk) for s in stems), limit)


def split_video_folders(folders: Iterable[Path], limit: int) -> SplitResult:
    """Split the episodes in video folders (a URL-list run) that are over the limit."""
    found = (Episode.in_video_folder(folder) for folder in folders)
    return split_episodes((episode for episode in found if episode), limit)


def print_summary(result: SplitResult) -> None:
    """Say which episodes were split, and which could not be, for a run's summary."""
    for stem, count in result.split:
        print(f"  Split: {stem} ({count} parts)")
    for stem, why in result.failed:
        print(f"  Could not split {stem}: {why}", file=sys.stderr)
