"""Podcasts: shows and episodes from Apple Podcasts links, RSS feeds and direct audio links.

A show is given as an Apple Podcasts link or a feed address, and its episodes are processed
oldest first. A single episode is given as an Apple Podcasts episode link or a direct link to
an MP3 or M4A file. Only MP3 and M4A audio is supported for now.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib import parse

from . import apple, feeds, fetch
from .. import tools
from ..errors import SkipEpisode, WorkflowError
from ..files import MIB, clean_title, is_valid_file, save_text_atomic
from ..transcripts.languages import LanguageProfile, same_language
from ..transcripts.subtitles import parse_srt, vtt_to_srt
from .shows import Show

if TYPE_CHECKING:
    from ..episode import Transcripts
    from ..settings import Options

NAME = "podcast"
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
MP3_TYPES = ("audio/mpeg", "audio/mp3", "audio/x-mpeg", "audio/mpeg3", "audio/x-mp3")
M4A_TYPES = ("audio/x-m4a", "audio/m4a", "audio/mp4")  # audio-only MP4 is M4A
SUPPORTED_TYPES = MP3_TYPES + M4A_TYPES
UNSUPPORTED_MESSAGE = "its audio is {kind}; only MP3 and M4A are supported for now"
SHORT_RATIO = 0.5  # audio under this share of the size or length the feed gives is "too short"
SHORT_AUDIO_MESSAGE = "the audio is much shorter than the feed says"
PREVIEW_WORDS = ("preview", "trailer", "teaser", "suscriptor", "subscriber", "premium")
SRT_TYPES = ("application/srt", "application/x-subrip", "text/srt", "text/x-srt")
VTT_TYPES = ("text/vtt",)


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


def _utc(moment: datetime | None) -> datetime | None:
    """A date as an aware UTC time, so dates from different feeds can be compared."""
    if moment is None:
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _clean_audio_link(url: str) -> str:
    """An audio address without tracking parameters, for telling episodes apart."""
    return feeds.clean_link(url) or url


def _feed_info(episode: feeds.FeedEpisode, feed: feeds.Feed) -> dict[str, Any]:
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


def _apple_info(record: dict[str, Any], feed: feeds.Feed) -> dict[str, Any]:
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


def _oldest_first(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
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


def _feed_transcript(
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


TAG_BYTES = 256 * 1024  # how much of the start of a file is read to look for its title


def _tagged_title(url: str, suffix: str) -> str | None:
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


def _refuse_markup(start: bytes) -> None:
    """Refuse a file that begins like a web page, a feed or JSON: audio never does.

    The file's own first bytes are trusted over the server's idea of its content type, which
    some hosts get wrong for real audio.
    """
    if start.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"<", b"{"):
        raise WorkflowError(
            "this address is a web page or a feed, not an audio file "
            "(for a whole show, use --playlist)"
        )


def _size_text(size: float) -> str:
    return f"{size / MIB:.1f} MB" if size >= 100_000 else f"{size / 1024:.0f} KB"


def _clock(seconds: float) -> str:
    """A length as 3:10 or 1:02:00."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


_LANGUAGE_CODE = re.compile(r"[a-z]{2}(-[a-z0-9]+)*")  # es, en-us, pt-br, zh-hans-cn


def _declared_language(value: object) -> str | None:
    """A feed's language as a code like "es-mx", or None if it isn't one.

    Feeds are written by hand: they say "Spanish", "spa" or "es_MX" as often as "es-MX". Only
    what is clearly a two-letter code, with an optional region, is trusted enough to stop a
    show over; anything else counts as unknown.
    """
    code = str(value or "").strip().lower().replace("_", "-")
    return code if _LANGUAGE_CODE.fullmatch(code) else None


def _wrong_language(info: dict[str, Any], profile: LanguageProfile) -> str | None:
    """A message if the episode's language is known and is not the one asked for."""
    spoken = _declared_language(info.get("language"))
    if spoken and not same_language(spoken, profile.code):
        return f'seems to be in {spoken}, not "{profile.code}"'
    return None


def check_show_language(language: str | None, options: Options) -> None:
    """Stop before a show is processed if the feed says it is in another language."""
    mismatch = _wrong_language({"language": language}, options.profile)
    if not mismatch:
        return
    if not options.any_language:
        raise WorkflowError(
            f"This show {mismatch}. Use --any-language to process it anyway, or --language "
            "to name its language."
        )
    print(f"Note: this show {mismatch}; processing it anyway (--any-language).", flush=True)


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
            show = self._entries(_oldest_first([_feed_info(e, feed) for e in feed.episodes]))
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
            details = [_apple_info(r, feed) for r in listed if r.get("episodeUrl")]
        else:
            details = [_feed_info(e, feed) for e in feed.episodes]
        shown = len(details)
        reported = record.get("trackCount")
        if isinstance(reported, int) and shown < reported:
            print(
                f"Note: Apple reports {reported} episodes for this show, but only {shown} "
                "could be listed.",
                flush=True,
            )
        show = self._entries(_oldest_first(details))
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
        title = options.url_titles.get(url) or _tagged_title(url, suffix)
        return {
            "source": NAME,
            "id": short_code(_clean_audio_link(url)),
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
            return short_code(_clean_audio_link(url))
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
                    f"{SHORT_AUDIO_MESSAGE}: the server sends {_size_text(served)}, "
                    f"the feed says {_size_text(declared)}"
                )

        folder.mkdir(parents=True, exist_ok=True)
        target = folder / filename
        print(f"    Downloading the audio from {parse.urlsplit(audio_url).hostname}", flush=True)
        try:
            fetch.download(audio_url, target, check, _refuse_markup)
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
                f"{SHORT_AUDIO_MESSAGE}: it lasts {_clock(actual / 1000)}, "
                f"the feed says {_clock(seconds)}"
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
        wanted = _feed_transcript(info.get("transcripts") or [], options.profile)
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
