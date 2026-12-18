"""Reading a finished folder into lessons: its audio/SRT pairs, in order, with their links."""

from __future__ import annotations

import re
from pathlib import Path

from .. import splitting
from .. import sources
from ..naming import names as naming
from ..sources import youtube
from .. import limits
from ..errors import WorkflowError
from ..files import (
    AUDIO_SUFFIXES,
    BULK_FOLDER,
    EXTRAS_FOLDER,
    MIB,
    read_saved_json,
    safe_name,
)
from ..naming.renaming import PENDING_FILE, load_pending
from .models import Lesson


def _episodes_in_order(folder: Path) -> list[tuple[str, str]]:
    """Each episode's (ID, link) in the order episodes.txt lists them.

    The ID is the line the run wrote for an episode whose link doesn't contain it, or else
    the one in the link.
    """
    path = folder / "episodes.txt"
    if not path.is_file():
        return []
    found: dict[str, str] = {}
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        url = fields.get("URL", "")
        if episode_id := fields.get("ID") or sources.episode_id(url):
            found.setdefault(episode_id, url)
    return list(found.items())


def watch_url(url: str) -> str | None:
    """A YouTube link in the plain form LingQ shows, or None if it has no video ID."""
    video_id = youtube.video_id_from_url(url)
    return youtube.watch_link(video_id) if video_id else None


def web_link(url: str | None) -> str | None:
    """The address to show as a non-YouTube lesson's source: any web link that isn't a video."""
    url = (url or "").strip()
    if url.startswith(("http://", "https://")) and not youtube.video_id_from_url(url):
        return url
    return None


def find_source_links(folder: Path, titles: set[str]) -> dict[str, str]:
    """The page each podcast lesson came from, from the folder's episode list."""
    links: dict[str, str] = {}
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    for episode_id, url in _episodes_in_order(folder):
        if names.get(episode_id) in titles and (link := web_link(url)):
            links[names[episode_id]] = link
    return links


def find_links(folder: Path, titles: set[str]) -> dict[str, str]:
    """The YouTube link of each lesson, from the folder's episode list.

    A folder made by this tool has episodes.txt (each video's link) and filenames.json (which
    video each name belongs to). Older folders have playlist_episodes.txt, whose titles are
    the names without the characters a file name can't hold, and rename_map.json, which says
    how long ones were shortened.
    """
    links: dict[str, str] = {}
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    for episode_id, url in _episodes_in_order(folder):
        # Only a YouTube video has a video link; a podcast's page link comes from find_source_links.
        if names.get(episode_id) in titles and youtube.video_id_from_url(url) == episode_id:
            links[names[episode_id]] = youtube.watch_link(episode_id)
    older_list = folder / "playlist_episodes.txt"
    if older_list.is_file():
        renamed = read_saved_json(folder / "rename_map.json").get("original_to_new", {})
        for line in older_list.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s*\d+\.\s*(.+?)\s*\|\s*(https?://\S+)\s*$", line)
            if not match:
                continue
            name = safe_name(match.group(1))
            name = renamed.get(name, name)
            link = watch_url(match.group(2))
            if name in titles and link:
                links.setdefault(name, link)
    return links


def _pairs_in(folder: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """The audio and SRT files of a folder, by name: from its bulk folder, or one folder each."""
    bulk = folder / BULK_FOLDER
    if bulk.is_dir():
        return (
            {p.stem: p for p in sorted(bulk.iterdir()) if p.suffix in AUDIO_SUFFIXES},
            {p.stem: p for p in sorted(bulk.glob("*.srt"))},
        )
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    if not names:
        raise WorkflowError(f"{folder} is not a folder made by a playlist or batch run.")
    audio: dict[str, Path] = {}
    subtitles: dict[str, Path] = {}
    for stem in names.values():
        for files, suffixes in ((audio, AUDIO_SUFFIXES), (subtitles, (".srt",))):
            for suffix in suffixes:
                if (folder / stem / f"{stem}{suffix}").is_file():
                    files[stem] = folder / stem / f"{stem}{suffix}"
                    break
    return audio, subtitles


def find_lessons(folder: Path) -> tuple[list[Lesson], list[str]]:
    """The audio/SRT pairs of a playlist or batch folder, in order, and notes on files left out."""
    if load_pending(folder / EXTRAS_FOLDER / PENDING_FILE):
        raise WorkflowError(
            "Some files in this folder have not been given their final names yet. "
            "Run the same download command again to finish, then upload."
        )
    audio, subtitles = _pairs_in(folder)
    notes = [f"{stem}: no subtitles, left out" for stem in audio if stem not in subtitles]
    notes += [f"{stem}: no audio, left out" for stem in subtitles if stem not in audio]
    # Playlist order, from episodes.txt; files it doesn't list come last, alphabetically.
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    order = [episode_id for episode_id, _ in _episodes_in_order(folder)]
    rank = {names.get(episode_id): i for i, episode_id in enumerate(order)}
    # An episode that was split is uploaded as its parts, in order, each with the episode's link.
    split = splitting.parts_of(folder, names.values())
    whole: dict[str, str] = {}  # a part's title: the episode it is a part of
    place: dict[str, int] = {}  # a part's title: its number
    for stem, parts in split.items():
        audio.pop(stem, None)
        subtitles.pop(stem, None)
        for number, part in enumerate(parts):
            audio[part.title], subtitles[part.title] = part.audio, part.subtitles
            whole[part.title], place[part.title] = stem, number
    stems = sorted(
        (s for s in audio if s in subtitles),
        key=lambda s: (rank.get(whole.get(s, s), len(rank)), place.get(s, 0), s),
    )
    episodes = {whole.get(stem, stem) for stem in stems}
    links = find_links(folder, episodes)
    pages = find_source_links(folder, episodes)
    return _lessons(stems, audio, subtitles, links, pages, whole, notes), notes


def _lessons(
    stems: list[str],
    audio: dict[str, Path],
    subtitles: dict[str, Path],
    links: dict[str, str],
    pages: dict[str, str],
    whole: dict[str, str],
    notes: list[str],
) -> list[Lesson]:
    """The lessons for these names, in order; a note says why any is left out."""
    lessons = []
    for stem in stems:
        episode = whole.get(stem, stem)
        if audio[stem].stat().st_size > limits.MAX_AUDIO_BYTES:
            notes.append(
                f"{stem}: audio is over {limits.MAX_AUDIO_BYTES // MIB} MB, which LingQ "
                "does not accept (the split command makes it into parts)"
            )
        elif naming.byte_size(stem) > limits.MAX_TITLE_BYTES:
            notes.append(f"{stem}: name is over {limits.MAX_TITLE_BYTES} bytes, left out")
        else:
            lessons.append(
                Lesson(stem, audio[stem], subtitles[stem], links.get(episode), pages.get(episode))
            )
    return lessons
