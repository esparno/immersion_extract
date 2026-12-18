"""Where episodes come from.

A source knows how to list a show, describe one episode, fetch its audio, and collect any
transcripts the source itself carries. The rest of the program asks the source for these and
doesn't care which kind it is. The sources are YouTube and podcasts.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from . import youtube, podcast, podcast_links
from .shows import Show

if TYPE_CHECKING:
    from ..episode import Transcripts
    from ..run_options import Options


@runtime_checkable
class Source(Protocol):
    """What the rest of the program needs from a place episodes come from."""

    name: str

    def get_info(self, url: str, options: Options) -> dict[str, Any]:
        """The details of one episode (at least its "id", "title" and "webpage_url")."""

    def list_show(self, url: str, options: Options) -> Show:
        """A show's details and episodes, in the order they should be processed."""

    def tools_needed(self, url: str) -> set[str]:
        """The programs that must be installed to process a link (an episode, or a show)."""

    def episode_id(self, url: str) -> str | None:
        """The ID of the episode a link points to, or None if the link isn't an episode's."""

    def notices(self, info: dict[str, Any], options: Options) -> list[str]:
        """Things worth telling the user about an episode before it is processed."""

    def skip_reason(self, info: dict[str, Any], options: Options) -> str | None:
        """Why this episode should be left out before its audio is fetched, or None."""

    def audio_suffix(self, info: dict[str, Any]) -> str:
        """The file extension of the episode's audio: ".mp3", or ".m4a" for M4A."""

    def download_audio(
        self, url: str, info: dict[str, Any], folder: Path, filename: str, options: Options
    ) -> Path:
        """Fetch the episode's audio into a folder with this file name (see audio_suffix)."""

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

    def list_show(self, url: str, options: Options) -> Show:
        info, episodes = youtube.get_playlist_info(url, options.cookies)
        return Show(info, episodes)

    def episode_id(self, url: str) -> str | None:
        return youtube.video_id_from_url(url)

    def tools_needed(self, url: str) -> set[str]:
        return {"yt-dlp", "ffmpeg", "ffprobe"}  # yt-dlp finds the video; ffmpeg makes the MP3

    def notices(self, info: dict[str, Any], options: Options) -> list[str]:
        # The wrong language is only worth a note when the video is processed anyway.
        warning = youtube.language_warning(info, options.profile) if options.any_language else None
        messages = (warning, youtube.caption_hint(info, options.profile))
        return [message for message in messages if message]

    def audio_suffix(self, info: dict[str, Any]) -> str:
        return ".mp3"  # yt-dlp is asked for MP3

    def skip_reason(self, info: dict[str, Any], options: Options) -> str | None:
        if options.any_language:
            return None
        if mismatch := youtube.language_mismatch(info, options.profile):
            return f"it {mismatch} (--any-language processes it anyway)"
        return None

    def download_audio(
        self, url: str, info: dict[str, Any], folder: Path, filename: str, options: Options
    ) -> Path:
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
    """The source a link belongs to: a podcast link, or else YouTube, as ever."""
    return podcast.PODCAST if podcast_links.kind_of(url) else YOUTUBE


def source_for_info(info: dict[str, Any], url: str) -> Source:
    """The source an episode came from, which its own details say (its link may be a web page)."""
    return podcast.PODCAST if info.get("source") == podcast.NAME else source_for(url)


def tools_needed(urls: Iterable[str], split: bool) -> set[str]:
    """The programs a run needs: what each link's source needs, and ffmpeg to split."""
    needed = {tool for url in urls for tool in source_for(url).tools_needed(url)}
    return needed | {"ffmpeg", "ffprobe"} if split else needed


def episode_id(url: str) -> str | None:
    """The ID of the episode a link points to, whichever source it belongs to."""
    return source_for(url).episode_id(url)
