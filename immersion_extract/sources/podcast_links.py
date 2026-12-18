"""Telling what kind of link a podcast address is, and giving each episode a short code."""

from __future__ import annotations

import hashlib
from urllib import parse

from . import apple, feeds

NAME = "podcast"
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def short_code(text: str) -> str:
    """A short, stable, file-name-safe code for a long ID or address."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def _is_youtube(host: str) -> bool:
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def kind_of(url: str) -> str | None:
    """What a link is: "apple-show", "apple-episode", "apple-other", "audio" or "other".

    None means a YouTube link (or something that isn't a web address). Any other address is a
    podcast one: "audio" if it ends in .mp3, else "other", which is a feed when given as a show
    (--playlist) and a link to an episode's audio when given as an episode (a URL list).
    """
    parts = parse.urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or _is_youtube(host):
        return None
    if link := apple.parse_link(url):
        return "apple-episode" if link.episode_id else "apple-show"
    if host in apple.HOSTS:
        return "apple-other"
    if parts.path.lower().endswith((".mp3", ".m4a")):
        return "audio"
    return "other"


def clean_audio_link(url: str) -> str:
    """An audio address without tracking parameters, for telling episodes apart."""
    return feeds.clean_link(url) or url
