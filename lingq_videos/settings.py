"""Settings from config.ini, and the choices that apply to one run."""

from __future__ import annotations

import argparse
import configparser
import os
from dataclasses import dataclass
from pathlib import Path

from .errors import WorkflowError
from .languages import (
    LANGUAGE_RE,
    LanguageProfile,
    LanguageSettings,
    default_profile,
    language_code,
    parse_language_sections,
)


# The folder holding config.ini and youtube_urls.txt.
PROJECT_DIR = Path(__file__).resolve().parent.parent
# Optional settings file in the project folder; see config.example.ini.
CONFIG_FILENAME = "config.ini"
DEFAULT_OUTPUT_DIR = "~/Lingq_Videos"
# What MacWhisper saves. JSON needs Pro and is the only one used with speaker detection.
TRANSCRIPT_FORMATS = ("json", "srt")
DEFAULT_FORMAT = "srt"
# Bulk: one folder of MP3/SRT pairs. Episode: one folder per video.
LAYOUTS = ("bulk", "episode")
DEFAULT_PLAYLIST_LAYOUT = "bulk"
DEFAULT_URLS_LAYOUT = "episode"
# When to run MacWhisper, and which transcript becomes the episode's SRT.
MACWHISPER_MODES = ("always", "no_manual", "missing_any", "never")
DEFAULT_MACWHISPER = "no_manual"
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
}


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
    lingq_api_key: str | None  # [lingq] api_key; the LINGQ_API_KEY variable is used first
    upload_bulk: bool  # upload to LingQ after a download in the bulk layout
    upload_episode: bool  # the same for the episode layout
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
    rebuild: bool = False  # process videos an earlier run finished again, using what is saved
    reverse: bool = False  # process the videos last to first
    profile: LanguageProfile = None  # type: ignore[assignment]  # set from the language
    upload: UploadChoices = UploadChoices()

    def __post_init__(self) -> None:
        if self.profile is None:
            object.__setattr__(self, "profile", default_profile(self.language))


def command_name() -> str:
    """The name the program is run as, for help messages: the installed command's name."""
    return os.environ.get("LINGQ_VIDEOS_COMMAND", "python3 -m lingq_videos")


def language_argument(value: str) -> str:
    """Read a --language option, so that a mistake is explained."""
    try:
        return language_code(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _read_values(
    config_file: Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]]:
    """Read every setting in the file, rejecting unknown sections and settings.

    Returns the settings, the MacWhisper models (set by language code) and the
    [languages] sections, which have their own checks.
    """
    config = configparser.ConfigParser(interpolation=None)
    values: dict[str, str] = {}
    models: dict[str, str] = {}
    languages: dict[str, dict[str, str]] = {}
    try:
        if config_file.is_file():
            config.read_string(config_file.read_text(encoding="utf-8-sig"))
        for name in config.sections():
            section = name.lower()
            if section == "languages" or section.startswith("languages."):
                languages[section] = dict(config.items(name))  # checked in languages.py
                continue
            for key, value in config.items(name):
                is_model = section == "models" and (
                    key == "default" or LANGUAGE_RE.fullmatch(key.lower())
                )
                if key not in CONFIG_KEYS.get(section, ()) and not is_model:
                    raise ValueError(f"unknown setting '{key}' under [{name}]")
                value = value.strip().strip("\"'")
                # A blank limit means no limit.
                if not value and section != "limits":
                    raise ValueError(f"'{key}' is empty")
                (models if section == "models" else values)[key.lower()] = value
    except (configparser.Error, ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read {config_file}: {exc}") from exc
    return values, models, languages


def _choice(values: dict[str, str], key: str, allowed: tuple[str, ...], default: str) -> str:
    """Return a setting that must be one of a few words, ignoring capitals."""
    value = values.get(key, default).lower()
    if value not in allowed:
        raise ValueError(f"{key} must be one of: {', '.join(allowed)}")
    return value


def _priority(value: str | None) -> tuple[str, ...]:
    """Parse the comma-separated order of transcript sources."""
    if value is None:
        return DEFAULT_PRIORITY
    names = tuple(name.strip().lower() for name in value.split(",") if name.strip())
    if not names or set(names) - set(TRANSCRIPT_SOURCES) or len(set(names)) != len(names):
        raise ValueError(f"priority must list some of: {', '.join(TRANSCRIPT_SOURCES)}")
    return names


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


def load_settings(config_file: Path) -> Settings:
    """Read the config file, using defaults for anything it doesn't set.

    A relative output directory is measured from the config file's folder.
    """
    values, models, language_sections = _read_values(config_file)
    try:
        settings = {
            "macwhisper": _choice(values, "macwhisper", MACWHISPER_MODES, DEFAULT_MACWHISPER),
            "priority": _priority(values.get("priority")),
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
            "lingq_api_key": values.get("api_key"),
            "upload_bulk": _yes_no(values, "upload_bulk"),
            "upload_episode": _yes_no(values, "upload_episode"),
        }
    except ValueError as exc:
        raise WorkflowError(f"Cannot read {config_file}: {exc}") from exc
    directory = Path(values.get("directory", DEFAULT_OUTPUT_DIR)).expanduser()
    return Settings(output_dir=config_file.parent / directory, models=models, **settings)
