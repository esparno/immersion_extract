"""The choices that apply to one run: the options, built from config.ini and the command line."""

from __future__ import annotations

from .config_ini import (
    DEFAULT_MACWHISPER,
    PODCAST_MACWHISPER_MODES,
    SOURCE_SECTIONS,
    Settings,
    SourceSettings,
)

from dataclasses import dataclass, field, replace

from .files import MIB
from .transcripts.languages import (
    LanguageProfile,
    default_profile,
)
from .limits import DEFAULT_MAX_AUDIO_MB


@dataclass(frozen=True)
class SourceChoices:
    """The transcription choices that apply to one kind of source in a run."""

    macwhisper: str
    priority: tuple[str, ...]


@dataclass(frozen=True)
class UploadChoices:
    """Whether a download run also uploads to LingQ, and how."""

    enabled: bool = False
    layout: str = "bulk"  # which layout's setting turns it on, named in the "not saved" message
    key: str | None = None  # the LingQ API key
    course_id: int | None = None  # --course-id
    course_name: str | None = None  # --course-name; else the playlist or batch name
    upload_all: bool = False  # also upload episodes from earlier runs, first
    request_mb: float | None = None  # largest upload request; None is the built-in size
    limit: int | None = None  # most lessons to upload in a run; None is all


@dataclass(frozen=True)
class SplitChoices:
    """Whether a download run also splits episodes too big for LingQ, and over what size."""

    enabled: bool = False
    max_bytes: int = DEFAULT_MAX_AUDIO_MB * MIB


@dataclass(frozen=True)
class Options:
    """Choices that apply to every episode in a run."""

    language: str
    cookies: list[str]
    force: bool
    model: str | None  # None uses the model selected in the MacWhisper app
    macwhisper: str
    priority: tuple[str, ...]
    transcript_format: str
    layout: str
    limit: int | None = None
    retry: bool = False
    any_language: bool = False  # process episodes that seem to be in another language
    allow_short_audio: bool = False  # keep audio that is much shorter than its feed says
    rebuild: bool = False  # process videos an earlier run finished again, using what is saved
    episode_list: str = "auto"  # where a podcast's episode list comes from: auto, apple or rss
    source_choices: dict[str, SourceChoices] = field(default_factory=dict)  # by source name
    url_titles: dict[str, str] = field(default_factory=dict)  # titles given with links in a list
    reverse: bool = False  # process the videos last to first
    profile: LanguageProfile = None  # type: ignore[assignment]  # set from the language
    upload: UploadChoices = UploadChoices()
    split: SplitChoices = SplitChoices()

    def __post_init__(self) -> None:
        if self.profile is None:
            object.__setattr__(self, "profile", default_profile(self.language))

    @property
    def recheck_left_out(self) -> bool:
        """True if episodes an earlier run left out are to be looked at again.

        That is when asked for (--retry), and when an option that can change the decision is
        given. Otherwise they stay as they were, with no requests made for them.
        """
        return self.retry or self.any_language or self.allow_short_audio

    def for_source(self, name: str) -> Options:
        """These options with the transcription choices for one kind of source."""
        choices = self.source_choices.get(name)
        if choices is None:
            return self
        return replace(self, macwhisper=choices.macwhisper, priority=choices.priority)


def source_choices(
    settings: Settings, macwhisper: str | None, priority: tuple[str, ...] | None
) -> dict[str, SourceChoices]:
    """Each source's transcription choices: a command-line option, else its own section's
    setting, else the general one."""
    choices = {}
    for section in SOURCE_SECTIONS:
        name = section.removeprefix("sources.")
        own = settings.sources.get(name, SourceSettings())
        mode = macwhisper or own.macwhisper or settings.macwhisper
        if name == "podcast" and mode not in PODCAST_MACWHISPER_MODES:
            mode = DEFAULT_MACWHISPER  # missing_any, given for every source, means this here
        choices[name] = SourceChoices(mode, priority or own.priority or settings.priority)
    return choices
