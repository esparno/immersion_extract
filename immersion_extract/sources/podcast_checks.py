"""What makes a podcast episode usable or not: its audio type, length, content and language."""

from __future__ import annotations

from typing import TYPE_CHECKING

import re
from typing import Any

from ..errors import WorkflowError
from ..files import MIB
from ..transcripts.languages import LanguageProfile, same_language

MP3_TYPES = ("audio/mpeg", "audio/mp3", "audio/x-mpeg", "audio/mpeg3", "audio/x-mp3")
M4A_TYPES = ("audio/x-m4a", "audio/m4a", "audio/mp4")  # audio-only MP4 is M4A
SUPPORTED_TYPES = MP3_TYPES + M4A_TYPES
UNSUPPORTED_MESSAGE = "its audio is {kind}; only MP3 and M4A are supported for now"
SHORT_RATIO = 0.5  # audio under this share of the size or length the feed gives is "too short"
SHORT_AUDIO_MESSAGE = "the audio is much shorter than the feed says"
PREVIEW_WORDS = ("preview", "trailer", "teaser", "suscriptor", "subscriber", "premium")
_LANGUAGE_CODE = re.compile(r"[a-z]{2}(-[a-z0-9]+)*")  # es, en-us, pt-br, zh-hans-cn

if TYPE_CHECKING:
    from ..run_options import Options


def refuse_markup(start: bytes) -> None:
    """Refuse a file that begins like a web page, a feed or JSON: audio never does.

    The file's own first bytes are trusted over the server's idea of its content type, which
    some hosts get wrong for real audio.
    """
    if start.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"<", b"{"):
        raise WorkflowError(
            "this address is a web page or a feed, not an audio file "
            "(for a whole show, use --playlist)"
        )


def size_text(size: float) -> str:
    return f"{size / MIB:.1f} MB" if size >= 100_000 else f"{size / 1024:.0f} KB"


def clock(seconds: float) -> str:
    """A length as 3:10 or 1:02:00."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def declared_language(value: object) -> str | None:
    """A feed's language as a code like "es-mx", or None if it isn't one.

    Feeds are written by hand: they say "Spanish", "spa" or "es_MX" as often as "es-MX". Only
    what is clearly a two-letter code, with an optional region, is trusted enough to stop a
    show over; anything else counts as unknown.
    """
    code = str(value or "").strip().lower().replace("_", "-")
    return code if _LANGUAGE_CODE.fullmatch(code) else None


def wrong_language(info: dict[str, Any], profile: LanguageProfile) -> str | None:
    """A message if the episode's language is known and is not the one asked for."""
    spoken = declared_language(info.get("language"))
    if spoken and not same_language(spoken, profile.code):
        return f'seems to be in {spoken}, not "{profile.code}"'
    return None


def check_show_language(language: str | None, options: Options) -> None:
    """Stop before a show is processed if the feed says it is in another language."""
    mismatch = wrong_language({"language": language}, options.profile)
    if not mismatch:
        return
    if not options.any_language:
        raise WorkflowError(
            f"This show {mismatch}. Use --any-language to process it anyway, or --language "
            "to name its language."
        )
    print(f"Note: this show {mismatch}; processing it anyway (--any-language).", flush=True)
