"""Reading a podcast's RSS feed."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib import parse

from ..errors import WorkflowError
from ..files import clean_title

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
PODCAST = "{https://podcastindex.org/namespace/1.0}"


@dataclass(frozen=True)
class Transcript:
    """A transcript a feed publishes for an episode."""

    url: str
    type: str  # such as "application/srt" or "text/vtt"
    language: str | None


@dataclass(frozen=True)
class FeedEpisode:
    """One episode of a feed."""

    guid: str
    title: str
    published: datetime | None
    page_url: str | None  # the episode's web page
    audio_url: str
    audio_type: str | None  # such as "audio/mpeg"
    audio_size: int | None  # in bytes, as the feed says
    duration: int | None  # in seconds, as the feed says
    transcripts: tuple[Transcript, ...]


@dataclass(frozen=True)
class Feed:
    """A podcast feed: the show, and its episodes in the feed's own order."""

    title: str
    language: str | None
    link: str | None
    episodes: tuple[FeedEpisode, ...]


def clean_link(url: str | None) -> str | None:
    """A web page address without the utm_ tracking parameters feeds tend to add."""
    if not url or not url.strip():
        return None
    parts = parse.urlsplit(url.strip())
    query = [(k, v) for k, v in parse.parse_qsl(parts.query) if not k.lower().startswith("utm_")]
    return parse.urlunsplit(parts._replace(query=parse.urlencode(query)))


def parse_duration(text: str | None) -> int | None:
    """Seconds from "1:02:03", "12:30" or "754"; None if it isn't one of those."""
    if not text or not re.fullmatch(r"\s*\d+(:\d+){0,2}(\.\d+)?\s*", text):
        return None
    seconds = 0.0
    for part in text.strip().split(":"):
        seconds = seconds * 60 + float(part)
    return int(seconds)


def parse_date(text: str | None) -> datetime | None:
    """A feed's publish date, or None if it is missing or unreadable."""
    try:
        return parsedate_to_datetime(text) if text else None
    except (TypeError, ValueError):
        return None


def _text(element: ET.Element, path: str) -> str | None:
    found = element.find(path)
    return found.text.strip() if found is not None and found.text and found.text.strip() else None


def _episode(item: ET.Element, number: int) -> FeedEpisode | None:
    enclosure = item.find("enclosure")
    audio_url = (enclosure.get("url") or "").strip() if enclosure is not None else ""
    if not audio_url:
        return None  # an entry with no audio is not an episode
    size = (enclosure.get("length") or "").strip()
    transcripts = tuple(
        Transcript(t.get("url", "").strip(), t.get("type", ""), t.get("language"))
        for t in item.findall(f"{PODCAST}transcript")
        if t.get("url")
    )
    return FeedEpisode(
        guid=_text(item, "guid") or audio_url,
        title=clean_title(_text(item, "title"), f"Episode {number}"),
        published=parse_date(_text(item, "pubDate")),
        page_url=clean_link(_text(item, "link")),
        audio_url=audio_url,
        audio_type=enclosure.get("type"),
        audio_size=int(size) if size.isdigit() and int(size) > 0 else None,
        duration=parse_duration(_text(item, f"{ITUNES}duration")),
        transcripts=transcripts,
    )


def parse_feed(data: bytes) -> Feed:
    """Read a feed's show details and its episodes (repeated episodes are dropped)."""
    try:
        channel = ET.fromstring(data).find("channel")
    except ET.ParseError as exc:
        raise WorkflowError("That address is not a podcast feed (it is not valid XML)") from exc
    if channel is None:
        raise WorkflowError("That address is not a podcast feed (it has no channel)")
    episodes: dict[str, FeedEpisode] = {}
    for number, item in enumerate(channel.findall("item"), 1):
        episode = _episode(item, number)
        if episode:
            episodes.setdefault(episode.guid, episode)
    return Feed(
        title=clean_title(_text(channel, "title"), "Podcast"),
        language=_text(channel, "language"),
        link=clean_link(_text(channel, "link")),
        episodes=tuple(episodes.values()),
    )
