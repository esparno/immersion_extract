"""Podcasts: shows and episodes from Apple Podcasts links, RSS feeds and direct audio links.

A show is given as an Apple Podcasts link or a feed address, and its episodes are processed
oldest first. A single episode is given as an Apple Podcasts episode link or a direct link to
an MP3 or M4A file. Only MP3 and M4A audio is supported for now.
"""

from __future__ import annotations

from .podcast_checks import (
    M4A_TYPES,
    PREVIEW_WORDS,
    SHORT_AUDIO_MESSAGE,
    SHORT_RATIO,
    SUPPORTED_TYPES,
    UNSUPPORTED_MESSAGE,
    check_show_language,
    clock,
    refuse_markup,
    size_text,
)
from .podcast_info import (
    apple_info,
    choose_list,
    feed_info,
    feed_transcript,
    oldest_first,
    tagged_title,
)
from .podcast_links import NAME, clean_audio_link, kind_of, short_code

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib import parse

from . import apple, feeds, fetch
from .. import tools
from ..errors import SkipEpisode, WorkflowError
from ..files import clean_title, is_valid_file, save_text_atomic
from ..transcripts.subtitles import parse_srt, vtt_to_srt
from .shows import Show

if TYPE_CHECKING:
    from ..episode import Transcripts
    from ..run_options import Options


class PodcastSource:
    """Podcast shows and episodes, read from Apple Podcasts and RSS feeds."""

    name = NAME

    def _read_feed(self, address: str) -> feeds.Feed:
        return feeds.parse_feed(fetch.get_bytes(address))

    def _entries(self, details: list[dict[str, Any]]) -> Show:
        """A show's episodes as the run lists them, with what is already known of each."""
        episodes = [
            {"id": info["id"], "title": info["title"], "url": info["audio_url"]} for info in details
        ]
        return Show({}, episodes, {info["audio_url"]: info for info in details})

    def list_show(self, url: str, options: Options) -> Show:
        kind = kind_of(url)
        if kind == "other":
            feed = self._read_feed(url)
            check_show_language(feed.language, options)
            show = self._entries(oldest_first([feed_info(e, feed) for e in feed.episodes]))
            show.info = {"id": short_code(url), "title": feed.title, "language": feed.language}
        elif kind == "apple-show":
            show = self._apple_show(url, options)
        elif kind in ("apple-episode", "audio"):
            raise WorkflowError(f"That link is one episode, not a show: {url}")
        else:
            raise WorkflowError(f"That is not a podcast show I know how to read: {url}")
        if not show.episodes:
            raise WorkflowError("The podcast has no episodes with audio")
        return show

    def _apple_show(self, url: str, options: Options) -> Show:
        link = apple.parse_link(url)
        record = apple.lookup_show(link)
        feed = self._read_feed(record["feedUrl"])
        check_show_language(feed.language, options)
        feed_count = len(feed.episodes)
        listed = apple.list_episodes(link) if options.episode_list != "rss" else []
        choice = choose_list(options.episode_list, len(listed), feed_count)
        if options.episode_list == "auto":
            print(
                f"Apple lists {len(listed)} episodes, the feed has {feed_count}; "
                f"using the {'Apple list' if choice == 'apple' else 'feed'}",
                flush=True,
            )
        else:
            print(
                f"Using the {'Apple list' if choice == 'apple' else 'feed'}, as asked", flush=True
            )
        if choice == "apple":
            details = [apple_info(r, feed) for r in listed if r.get("episodeUrl")]
        else:
            details = [feed_info(e, feed) for e in feed.episodes]
        shown = len(details)
        reported = record.get("trackCount")
        if isinstance(reported, int) and shown < reported:
            print(
                f"Note: Apple reports {reported} episodes for this show, but only {shown} "
                "could be listed.",
                flush=True,
            )
        show = self._entries(oldest_first(details))
        show.info = {"id": link.show_id, "title": feed.title, "language": feed.language}
        return show

    def tools_needed(self, url: str) -> set[str]:
        # Feeds and audio links need no yt-dlp or ffmpeg: only an Apple episode page is read by
        # yt-dlp, and the audio is kept as it comes. ffprobe measures every episode.
        return {"ffprobe", "yt-dlp"} if kind_of(url) == "apple-episode" else {"ffprobe"}

    def get_info(self, url: str, options: Options) -> dict[str, Any]:
        kind = kind_of(url)
        if kind == "apple-episode":
            return self._apple_episode_info(url)
        if kind in ("audio", "other"):
            return self._audio_info(url, options)
        raise WorkflowError(f"That link is not a podcast episode: {url}")

    def _apple_episode_info(self, url: str) -> dict[str, Any]:
        """An Apple Podcasts episode link, read by yt-dlp from Apple's page."""
        raw = tools.run(
            ["yt-dlp", "--ignore-config", "--no-playlist", "--no-warnings", "-J", url],
            capture=True,
        )
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WorkflowError("yt-dlp returned invalid episode metadata JSON") from exc
        audio_url = data.get("url")
        if not data.get("id") or not audio_url:
            raise WorkflowError(f"Could not find the audio of this Apple Podcasts episode: {url}")
        extension = str(data.get("ext") or "").lower()
        duration = data.get("duration")
        return {
            "source": NAME,
            "id": str(data["id"]),
            "title": clean_title(data.get("title"), "Episode"),
            "webpage_url": data.get("webpage_url") or url,
            "audio_url": audio_url,
            "audio_type": f"audio/{'mpeg' if extension == 'mp3' else extension}"
            if extension
            else None,
            "audio_size": None,
            "duration": int(duration) if isinstance(duration, (int, float)) else None,
            "published": None,
            "language": None,
            "series": data.get("series"),
            "transcripts": [],
        }

    def _audio_info(self, url: str, options: Options) -> dict[str, Any]:
        """A direct link to an audio file. Its title is the one given with the link in the URL
        list, else the one in the file's own tags, else the file's name."""
        url_path = parse.unquote(parse.urlsplit(url).path)
        suffix = ".m4a" if url_path.lower().endswith(".m4a") else ".mp3"
        title = options.url_titles.get(url) or tagged_title(url, suffix)
        return {
            "source": NAME,
            "id": short_code(clean_audio_link(url)),
            "title": clean_title(title or Path(url_path).stem.replace("_", " "), "Episode"),
            "webpage_url": url,
            "audio_url": url,
            "audio_type": "audio/x-m4a" if url_path.lower().endswith(".m4a") else "audio/mpeg",
            "audio_size": None,
            "duration": None,
            "published": None,
            "language": None,
            "series": None,
            "transcripts": [],
        }

    def episode_id(self, url: str) -> str | None:
        kind = kind_of(url)
        if kind == "apple-episode":
            return apple.parse_link(url).episode_id
        if kind in ("audio", "other"):
            return short_code(clean_audio_link(url))
        return None

    def audio_suffix(self, info: dict[str, Any]) -> str:
        return ".m4a" if str(info.get("audio_type") or "").lower() in M4A_TYPES else ".mp3"

    def notices(self, info: dict[str, Any], options: Options) -> list[str]:
        messages = []
        title = str(info.get("title") or "").casefold()
        if any(word in title for word in PREVIEW_WORDS):
            messages.append("Note: the title looks like a preview or a subscribers-only episode.")
        return messages

    def skip_reason(self, info: dict[str, Any], options: Options) -> str | None:
        kind = info.get("audio_type")
        if kind and kind.lower() not in SUPPORTED_TYPES:
            return UNSUPPORTED_MESSAGE.format(kind=kind)
        # Size isn't checked: audio too big for LingQ is split later. The language is checked
        # once for the whole show (check_show_language).
        return None

    def download_audio(
        self, url: str, info: dict[str, Any], folder: Path, filename: str, options: Options
    ) -> Path:
        audio_url = info["audio_url"]
        declared = info.get("audio_size")

        def check(served: int | None, content_type: str) -> None:
            """Refuse before any audio comes in: not audio, or much shorter than the feed says."""
            kind = content_type.split(";")[0].strip().lower()
            if kind.startswith("audio/") and kind not in SUPPORTED_TYPES:
                raise SkipEpisode(UNSUPPORTED_MESSAGE.format(kind=kind))
            if (
                not options.allow_short_audio
                and served
                and declared
                and served < declared * SHORT_RATIO
            ):
                raise SkipEpisode(
                    f"{SHORT_AUDIO_MESSAGE}: the server sends {size_text(served)}, "
                    f"the feed says {size_text(declared)}"
                )

        folder.mkdir(parents=True, exist_ok=True)
        target = folder / filename
        print(f"    Downloading the audio from {parse.urlsplit(audio_url).hostname}", flush=True)
        try:
            fetch.download(audio_url, target, check, refuse_markup)
        except fetch.AccessDeniedError as exc:
            raise SkipEpisode(
                "the audio needs a login (a subscribers-only episode?), which isn't supported"
            ) from exc
        seconds = info.get("duration")
        actual = tools.audio_duration_ms(target)
        if (
            not options.allow_short_audio
            and seconds
            and actual is not None
            and actual < seconds * 1000 * SHORT_RATIO
        ):
            target.unlink()
            raise SkipEpisode(
                f"{SHORT_AUDIO_MESSAGE}: it lasts {clock(actual / 1000)}, "
                f"the feed says {clock(seconds)}"
            )
        return target

    def collect_captions(
        self,
        found: Transcripts,
        url: str,
        info: dict[str, Any],
        extras_dir: Path,
        options: Options,
    ) -> None:
        found.sources["auto"] = {"status": "not_available"}  # a podcast has none
        saved = extras_dir / "manual.srt"
        wanted = feed_transcript(info.get("transcripts") or [], options.profile)
        if wanted is None and not is_valid_file(saved):
            found.sources["manual"] = {"status": "not_available"}
            return
        try:
            cleanup = options.profile.cleanup
            track_file = saved.with_suffix(".track")
            address, form = wanted or ("", "")
            if wanted and not (
                is_valid_file(saved)
                and track_file.is_file()
                and track_file.read_text(encoding="utf-8") == address
            ):
                text = fetch.get_bytes(address).decode("utf-8-sig", errors="replace")
                text = vtt_to_srt(text) if form == "vtt" else text
                cues = parse_srt(text, cleanup=cleanup)  # nothing is saved unless it reads
                save_text_atomic(saved, text)
                save_text_atomic(track_file, address)
            else:
                cues = parse_srt(saved.read_text(encoding="utf-8-sig"), cleanup=cleanup)
            if wanted:
                print(f"    Transcript from the feed [manual]: {form.upper()}", flush=True)
            found.add("manual", cues)
        except Exception as exc:
            found.fail("manual", exc)


PODCAST = PodcastSource()
