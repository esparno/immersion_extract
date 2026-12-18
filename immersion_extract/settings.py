"""Settings from config.ini, and the choices that apply to one run."""

from __future__ import annotations

import argparse
import configparser
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from .errors import WorkflowError
from .files import MIB
from .transcripts.languages import (
    LANGUAGE_RE,
    LanguageProfile,
    LanguageSettings,
    default_profile,
    language_code,
    parse_language_sections,
)
from .limits import DEFAULT_MAX_AUDIO_MB, limit_bytes

# The folder holding config.ini and episode_urls.txt.
PROJECT_DIR = Path(__file__).resolve().parent.parent
# Optional settings file in the project folder; see config.example.ini.
CONFIG_FILENAME = "config.ini"
DEFAULT_OUTPUT_DIR = "~/Lingq_Videos"
# What MacWhisper saves. JSON needs Pro and is the only one used with speaker detection.
TRANSCRIPT_FORMATS = ("json", "srt")
DEFAULT_FORMAT = "srt"
# Bulk: one folder of audio/SRT pairs. Episode: one folder per video.
LAYOUTS = ("bulk", "episode")
DEFAULT_PLAYLIST_LAYOUT = "bulk"
DEFAULT_URLS_LAYOUT = "episode"
# When to run MacWhisper, and which transcript becomes the episode's SRT.
MACWHISPER_MODES = ("always", "no_manual", "missing_any", "never")
DEFAULT_MACWHISPER = "no_manual"
# A podcast never has automatic captions, so "unless it has both kinds" would always mean "always".
PODCAST_MACWHISPER_MODES = tuple(mode for mode in MACWHISPER_MODES if mode != "missing_any")
TRANSCRIPT_SOURCES = ("manual", "macwhisper", "auto")
DEFAULT_PRIORITY = ("manual", "macwhisper", "auto")
CONFIG_KEYS = {
    "output": {"directory", "language", "playlist_layout", "urls_layout"},
    "transcription": {"macwhisper", "format"},
    "models": {"default"},  # and one setting for each language code
    "limits": {"playlist", "urls", "upload", "upload_request_mb"},
    "order": {"reverse_playlist", "reverse_urls"},
    "import": {"priority"},
    "lingq": {"api_key", "upload_bulk", "upload_episode"},
    "split": {"split_bulk", "split_episode", "max_audio_mb"},
}
# Settings for the episodes from one kind of source, which win over [transcription] and
# [import]. Apple Podcasts and RSS feeds share the podcast group.
SOURCE_SECTIONS = {
    "sources.youtube": {"macwhisper", "priority"},
    "sources.podcast": {"macwhisper", "priority", "episode_list"},
}
EPISODE_LISTS = ("auto", "apple", "rss")


@dataclass(frozen=True)
class SourceSettings:
    """What one kind of source overrides; None means the general setting applies."""

    macwhisper: str | None = None
    priority: tuple[str, ...] | None = None
    episode_list: str | None = None


@dataclass(frozen=True)
class SourceChoices:
    """The transcription choices that apply to one kind of source in a run."""

    macwhisper: str
    priority: tuple[str, ...]


@dataclass(frozen=True)
class Settings:
    """Values from config.ini, or the defaults."""

    output_dir: Path
    macwhisper: str
    priority: tuple[str, ...]
    transcript_format: str
    models: dict[str, str]
    language: str | None
    languages: LanguageSettings
    sources: dict[str, SourceSettings]  # by source name: "youtube" or "podcast"
    lingq_api_key: str | None  # [lingq] api_key; the LINGQ_API_KEY variable is used first
    upload_bulk: bool  # upload to LingQ after a download in the bulk layout
    upload_episode: bool  # the same for the episode layout
    split_bulk: (
        bool  # split episodes that are too big for LingQ after a download in the bulk layout
    )
    split_episode: bool  # the same for the episode layout
    max_audio_mb: float | None  # the size over which audio is split (None: the built-in size)
    playlist_layout: str
    urls_layout: str
    playlist_limit: int | None
    urls_limit: int | None
    upload_limit: int | None  # most lessons per upload run (None: all)
    upload_request_mb: float | None  # largest upload request in MB (None: the built-in size)
    playlist_reverse: bool
    urls_reverse: bool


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


def command_name() -> str:
    """The name the program is run as, for help messages: the installed command's name."""
    return os.environ.get("IMMERSION_EXTRACT_COMMAND", "python3 -m immersion_extract")


def language_argument(value: str) -> str:
    """Read a --language option, so that a mistake is explained."""
    try:
        return language_code(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def priority_argument(value: str) -> tuple[str, ...]:
    """Read a --priority option, so that a mistake is explained."""
    try:
        return parse_priority(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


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


def _read_values(
    config_file: Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Read every setting in the file, rejecting unknown sections and settings.

    Returns the settings, the MacWhisper models (set by language code), the
    [languages] sections, which have their own checks, and the [sources.*] sections.
    """
    config = configparser.ConfigParser(interpolation=None)
    values: dict[str, str] = {}
    models: dict[str, str] = {}
    languages: dict[str, dict[str, str]] = {}
    source_sections: dict[str, dict[str, str]] = {}
    try:
        if config_file.is_file():
            config.read_string(config_file.read_text(encoding="utf-8-sig"))
        for name in config.sections():
            section = name.lower()
            if section == "languages" or section.startswith("languages."):
                languages[section] = dict(config.items(name))  # checked in languages.py
                continue
            if section in SOURCE_SECTIONS:
                source_sections[section] = {}
            for key, value in config.items(name):
                is_model = section == "models" and (
                    key == "default" or LANGUAGE_RE.fullmatch(key.lower())
                )
                known = CONFIG_KEYS.get(section) or SOURCE_SECTIONS.get(section, ())
                if key not in known and not is_model:
                    raise ValueError(f"unknown setting '{key}' under [{name}]")
                value = value.strip().strip("\"'")
                # A blank limit means no limit.
                if not value and section != "limits":
                    raise ValueError(f"'{key}' is empty")
                if section in SOURCE_SECTIONS:
                    source_sections[section][key.lower()] = value
                else:
                    (models if section == "models" else values)[key.lower()] = value
    except (configparser.Error, ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read {config_file}: {exc}") from exc
    return values, models, languages, source_sections


def _choice(values: dict[str, str], key: str, allowed: tuple[str, ...], default: str) -> str:
    """Return a setting that must be one of a few words, ignoring capitals."""
    value = values.get(key, default).lower()
    if value not in allowed:
        raise ValueError(f"{key} must be one of: {', '.join(allowed)}")
    return value


def parse_priority(value: str | None) -> tuple[str, ...]:
    """Parse the comma-separated order of transcript sources."""
    if value is None:
        return DEFAULT_PRIORITY
    names = tuple(name.strip().lower() for name in value.split(",") if name.strip())
    if not names or set(names) - set(TRANSCRIPT_SOURCES) or len(set(names)) != len(names):
        raise ValueError(f"priority must list some of: {', '.join(TRANSCRIPT_SOURCES)}")
    return names


def _modes_for(section: str) -> tuple[str, ...]:
    """The macwhisper values a [sources.*] section accepts."""
    return PODCAST_MACWHISPER_MODES if section == "sources.podcast" else MACWHISPER_MODES


def _source_settings(sections: dict[str, dict[str, str]]) -> dict[str, SourceSettings]:
    """Read the [sources.youtube] and [sources.podcast] sections."""
    found = {}
    for section, values in sections.items():
        if not values:
            continue  # a section with every setting commented out
        found[section.removeprefix("sources.")] = SourceSettings(
            macwhisper=(
                _choice(values, "macwhisper", _modes_for(section), "")
                if "macwhisper" in values
                else None
            ),
            priority=parse_priority(values["priority"]) if "priority" in values else None,
            episode_list=(
                _choice(values, "episode_list", EPISODE_LISTS, "")
                if "episode_list" in values
                else None
            ),
        )
    return found


def _yes_no(values: dict[str, str], key: str) -> bool:
    """Parse a yes/no setting, which is no when left out."""
    value = values.get(key, "no").lower()
    if value not in ("yes", "no", "true", "false"):
        raise ValueError(f"{key} must be yes or no")
    return value in ("yes", "true")


def _limit(key: str, value: str | None) -> int | None:
    """Parse a limit; blank, 0 or negative means no limit."""
    try:
        number = int(value or 0)
    except ValueError:
        raise ValueError(f"{key} under [limits] must be a whole number") from None
    return number if number > 0 else None


def _megabytes(key: str, value: str | None) -> float | None:
    """Parse a size in megabytes; blank or 0 means the built-in size."""
    try:
        number = float(value or 0)
    except ValueError:
        raise ValueError(f"{key} under [limits] must be a number of megabytes") from None
    if number < 0:
        raise ValueError(f"{key} under [limits] can't be negative")
    return number or None


def _audio_megabytes(value: str | None) -> float | None:
    """Parse the size over which audio is split, which can't be more than LingQ accepts."""
    try:
        number = float(value) if value else None
    except ValueError:
        raise ValueError("max_audio_mb under [split] must be a number of megabytes") from None
    if number is not None:
        try:
            limit_bytes(number, "max_audio_mb under [split]")
        except WorkflowError as exc:
            raise ValueError(str(exc)) from None
    return number


def load_settings(config_file: Path) -> Settings:
    """Read the config file, using defaults for anything it doesn't set.

    A relative output directory is measured from the config file's folder.
    """
    values, models, language_sections, source_sections = _read_values(config_file)
    try:
        settings = {
            "macwhisper": _choice(values, "macwhisper", MACWHISPER_MODES, DEFAULT_MACWHISPER),
            "priority": parse_priority(values.get("priority")),
            "transcript_format": _choice(values, "format", TRANSCRIPT_FORMATS, DEFAULT_FORMAT),
            "playlist_layout": _choice(values, "playlist_layout", LAYOUTS, DEFAULT_PLAYLIST_LAYOUT),
            "urls_layout": _choice(values, "urls_layout", LAYOUTS, DEFAULT_URLS_LAYOUT),
            "playlist_limit": _limit("playlist", values.get("playlist")),
            "urls_limit": _limit("urls", values.get("urls")),
            "upload_limit": _limit("upload", values.get("upload")),
            "upload_request_mb": _megabytes("upload_request_mb", values.get("upload_request_mb")),
            "playlist_reverse": _yes_no(values, "reverse_playlist"),
            "urls_reverse": _yes_no(values, "reverse_urls"),
            "language": language_code(values["language"]) if "language" in values else None,
            "languages": parse_language_sections(language_sections),
            "sources": _source_settings(source_sections),
            "lingq_api_key": values.get("api_key"),
            "upload_bulk": _yes_no(values, "upload_bulk"),
            "upload_episode": _yes_no(values, "upload_episode"),
            "split_bulk": _yes_no(values, "split_bulk"),
            "split_episode": _yes_no(values, "split_episode"),
            "max_audio_mb": _audio_megabytes(values.get("max_audio_mb")),
        }
    except ValueError as exc:
        raise WorkflowError(f"Cannot read {config_file}: {exc}") from exc
    directory = Path(values.get("directory", DEFAULT_OUTPUT_DIR)).expanduser()
    return Settings(output_dir=config_file.parent / directory, models=models, **settings)
