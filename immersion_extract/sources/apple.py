"""Apple Podcasts: reading its links, and asking its public lookup for a show's feed."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any
from urllib import parse

from ..errors import WorkflowError
from . import fetch

BASE_VARIABLE = "APPLE_PODCASTS_API"  # only for tests: where lookups are sent
DEFAULT_BASE = "https://itunes.apple.com"
HOSTS = ("podcasts.apple.com", "itunes.apple.com")
LISTING_LIMIT = 200  # the most episodes Apple's lookup lists, and it can't be paged


@dataclass(frozen=True)
class AppleLink:
    """What an Apple Podcasts address points to."""

    show_id: str
    episode_id: str | None  # set for a link to one episode (the ?i= part)
    country: str | None  # the store in the address, such as "mx"


def parse_link(url: str) -> AppleLink | None:
    """The show and episode an Apple Podcasts address points to, or None if it isn't one."""
    parts = parse.urlsplit(url.strip())
    if parts.hostname not in HOSTS:
        return None
    match = re.search(r"/(?:([a-z]{2})/)?podcast/(?:[^/]+/)?id(\d+)", parts.path)
    if not match:
        return None
    episode = parse.parse_qs(parts.query).get("i", [None])[0]
    return AppleLink(match.group(2), episode if episode and episode.isdigit() else None, match[1])


def _base() -> str:
    """Where lookups go: Apple, unless a test points the tool at a local server."""
    url = os.environ.get(BASE_VARIABLE, DEFAULT_BASE).rstrip("/")
    parts = parse.urlsplit(url)
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
    ):
        raise WorkflowError(f"{BASE_VARIABLE} must be an https address (or http://localhost)")
    return url


def _lookup(link: AppleLink, entity: str, limit: int | None = None) -> list[dict[str, Any]]:
    """The results of Apple's lookup for a show, trying the store in the address if needed."""
    for country in (None, link.country):
        query = {"id": link.show_id, "entity": entity}
        if limit:
            query["limit"] = str(limit)
        if country:
            query["country"] = country
        results = fetch.get_json(f"{_base()}/lookup?{parse.urlencode(query)}").get("results", [])
        if results:
            return results
    return []


def lookup_show(link: AppleLink) -> dict[str, Any]:
    """Apple's record of a show: its title, episode count and the address of its feed."""
    shows = [r for r in _lookup(link, "podcast") if r.get("collectionId")]
    if not shows:
        raise WorkflowError(f"Apple Podcasts has no show with the number {link.show_id}")
    show = shows[0]
    if not show.get("feedUrl"):
        raise WorkflowError(
            f"{show.get('collectionName') or 'This show'} has no public feed on Apple Podcasts "
            "(it may need a subscription), so it can't be used"
        )
    return show


def list_episodes(link: AppleLink) -> list[dict[str, Any]]:
    """The newest episodes Apple lists for a show (at most 200), in Apple's order."""
    results = _lookup(link, "podcastEpisode", LISTING_LIMIT)
    return [r for r in results if r.get("wrapperType") == "podcastEpisode"]
