"""What is known of an episode before it is fetched: from its feed entry or its Apple record."""

from __future__ import annotations

from .podcast_links import NAME

from .podcast_links import short_code

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib import parse

from . import feeds, fetch
from .. import tools
from ..errors import WorkflowError
from ..files import clean_title
from ..transcripts.languages import LanguageProfile, same_language

SRT_TYPES = ("application/srt", "application/x-subrip", "text/srt", "text/x-srt")
VTT_TYPES = ("text/vtt",)
TAG_BYTES = 256 * 1024  # how much of the start of a file is read to look for its title


def _utc(moment: datetime | None) -> datetime | None:
    """A date as an aware UTC time, so dates from different feeds can be compared."""
    if moment is None:
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def feed_info(episode: feeds.FeedEpisode, feed: feeds.Feed) -> dict[str, Any]:
    published = _utc(episode.published)
    return {
        "source": NAME,
        "id": short_code(episode.guid),
        "title": episode.title,
        "webpage_url": episode.page_url or episode.audio_url,
        "audio_url": episode.audio_url,
        "audio_type": episode.audio_type,
        "audio_size": episode.audio_size,
        "duration": episode.duration,
        "published": published.isoformat() if published else None,
        "name_tag": published.date().isoformat() if published else None,
        "language": feed.language,
        "series": feed.title,
        "transcripts": [(t.url, t.type, t.language) for t in episode.transcripts],
    }


def apple_info(record: dict[str, Any], feed: feeds.Feed) -> dict[str, Any]:
    guid = str(record.get("episodeGuid") or "")
    published = {e.guid: e for e in feed.episodes}.get(guid)  # the feed knows its transcripts
    extension = str(record.get("episodeFileExtension") or "").lower()
    millis = record.get("trackTimeMillis")
    audio_url = str(record.get("episodeUrl") or "")
    return {
        "source": NAME,
        "id": short_code(str(record.get("episodeGuid") or audio_url)),
        "title": clean_title(record.get("trackName"), "Episode"),
        "webpage_url": record.get("trackViewUrl") or audio_url,
        "audio_url": audio_url,
        "audio_type": f"audio/{'mpeg' if extension == 'mp3' else extension}" if extension else None,
        "audio_size": None,
        "duration": int(millis) // 1000 if isinstance(millis, int) else None,
        "published": record.get("releaseDate"),
        "name_tag": str(record.get("releaseDate") or "")[:10] or None,
        "language": feed.language,
        "series": feed.title,
        "transcripts": [(t.url, t.type, t.language) for t in published.transcripts]
        if published
        else [],
    }


def oldest_first(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Episodes oldest first by publish date. Feeds list newest first, so a feed whose dates
    are missing is simply turned around."""
    return sorted(reversed(details), key=lambda info: info.get("published") or "")


def choose_list(setting: str, apple_count: int, feed_count: int) -> str:
    """Which episode list to use for a show Apple also lists: "apple" or "rss".

    With "auto" it is whichever lists more episodes, and a tie goes to the feed, which carries
    more details.
    """
    if setting == "apple":
        return "apple"
    if setting == "rss":
        return "rss"
    return "apple" if apple_count > feed_count else "rss"


def feed_transcript(
    transcripts: list[tuple[str, str, str | None]], profile: LanguageProfile
) -> tuple[str, str] | None:
    """The feed's SRT (or else VTT) transcript in the run's language, as (address, "srt"|"vtt")."""
    found = {}
    for address, mime, language in transcripts:
        if language and not same_language(language, profile.code):
            continue
        mime = mime.lower().split(";")[0].strip()
        path = parse.urlsplit(address).path.lower()
        if mime in SRT_TYPES or path.endswith(".srt"):
            found.setdefault("srt", address)
        elif mime in VTT_TYPES or path.endswith(".vtt"):
            found.setdefault("vtt", address)
    form = "srt" if "srt" in found else "vtt" if "vtt" in found else None
    return (found[form], form) if form else None


def tagged_title(url: str, suffix: str) -> str | None:
    """The title in a file's own tags, found in its first bytes; None if there isn't one.

    This never fails an episode: a file that can't be read this way just keeps its file name.
    """
    try:
        start = fetch.get_start(url, TAG_BYTES)
        with tempfile.TemporaryDirectory() as directory:
            sample = Path(directory) / f"start{suffix}"
            sample.write_bytes(start)
            return tools.audio_title(sample)
    except (WorkflowError, OSError):
        return None
