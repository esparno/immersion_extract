"""Where episodes come from.

A source knows how to list a show, describe one episode, fetch its audio, and collect any
transcripts the source itself carries. The rest of the program asks the source for these and
doesn't care which kind it is. YouTube is the only source so far.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from . import youtube

if TYPE_CHECKING:
    from .episode import Transcripts
    from .settings import Options


@runtime_checkable
class Source(Protocol):
    """What the rest of the program needs from a place episodes come from."""

    name: str

    def get_info(self, url: str, options: Options) -> dict[str, Any]:
        """The details of one episode (at least its "id", "title" and "webpage_url")."""

    def list_show(self, url: str, options: Options) -> tuple[dict[str, Any], list[dict[str, str]]]:
        """A show's details, and its episodes as {"id", "title", "url"} in the show's order."""

    def episode_id(self, url: str) -> str | None:
        """The ID of the episode a link points to, or None if the link isn't an episode's."""

    def notices(self, info: dict[str, Any], options: Options) -> list[str]:
        """Things worth telling the user about an episode before it is processed."""

    def download_audio(self, url: str, folder: Path, filename: str, options: Options) -> Path:
        """Fetch the episode's audio into a folder as an MP3 with this file name."""

    def collect_captions(
        self,
        found: Transcripts,
        url: str,
        info: dict[str, Any],
        extras_dir: Path,
        options: Options,
    ) -> None:
        """Add the transcripts the source carries for this episode to `found`."""


class YouTubeSource:
    """Videos and playlists on YouTube, through yt-dlp."""

    name = "youtube"

    def get_info(self, url: str, options: Options) -> dict[str, Any]:
        return youtube.get_info(url, options.cookies)

    def list_show(self, url: str, options: Options) -> tuple[dict[str, Any], list[dict[str, str]]]:
        return youtube.get_playlist_info(url, options.cookies)

    def episode_id(self, url: str) -> str | None:
        return youtube.video_id_from_url(url)

    def notices(self, info: dict[str, Any], options: Options) -> list[str]:
        messages = (
            youtube.language_warning(info, options.profile),
            youtube.caption_hint(info, options.profile),
        )
        return [message for message in messages if message]

    def download_audio(self, url: str, folder: Path, filename: str, options: Options) -> Path:
        return youtube.download_mp3(url, folder, options.cookies, filename)

    def collect_captions(
        self,
        found: Transcripts,
        url: str,
        info: dict[str, Any],
        extras_dir: Path,
        options: Options,
    ) -> None:
        youtube.collect_captions(found, url, info, extras_dir, options)


YOUTUBE = YouTubeSource()


def source_for(url: str) -> Source:
    """The source a link belongs to. Every link is treated as YouTube until others exist."""
    return YOUTUBE


def episode_id(url: str) -> str | None:
    """The ID of the episode a link points to, whichever source it belongs to."""
    return source_for(url).episode_id(url)
