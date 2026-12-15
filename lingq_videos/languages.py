"""What differs from one language to the next, worked out from config.ini.

A language is named by a code such as "ko", "es" or "pt-BR". Nothing about a language is built
into the program except fallback subtitle lengths; everything else (cleanup lists, which
languages are written without spaces, which caption variant to prefer) comes from config.ini,
and config.example.ini shows the values to start from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .subtitles import NO_CLEANUP, Cleanup

LANGUAGE_RE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,8})*")
TESTED_LANGUAGES = ("ko", "es")  # the languages that have been checked on real videos
# Codes people often type for a language, which are not valid codes.
COMMON_MISTAKES = {
    "jp": "ja", "kr": "ko", "cn": "zh", "gr": "el", "dk": "da",
    "cz": "cs", "ua": "uk", "vn": "vi", "ir": "fa",
}  # fmt: skip

# Subtitle limits for a language with no setting of its own.
DEFAULT_TARGET_SECONDS = 5.0
DEFAULT_MAX_SECONDS = 8.0
DEFAULT_MAX_CHARS = 120
BUILT_IN_MAX_CHARS = {"ko": 90, "es": 120}

# What each section of config.ini may set, for every language and for one.
SHARED_KEYS = {
    "max_chars", "target_seconds", "max_seconds", "remove_markers", "speaker_labels",
    "prefer_original", "save_both", "no_space_languages", "separate_variants",
}  # fmt: skip
LANGUAGE_KEYS = {
    "max_chars", "target_seconds", "max_seconds", "remove_markers", "speaker_labels",
    "prefer_original", "save_both", "caption_variants", "youtube_code", "macwhisper_code",
}  # fmt: skip


def language_code(value: str) -> str:
    """A language as a lowercase code such as "ko" or "pt-br"; ValueError if it isn't one."""
    code = value.strip().lower()
    if code in COMMON_MISTAKES:
        meant = COMMON_MISTAKES[code]
        raise ValueError(f'"{value}" is not a language code; did you mean "{meant}"?')
    if not LANGUAGE_RE.fullmatch(code):
        raise ValueError(f'"{value}" is not a language code such as ko, es, fr or pt-BR')
    return code


def base_language(code: str) -> str:
    """The language without its region or script: "pt-br" and "pt-pt" are both "pt"."""
    return code.lower().split("-")[0]


def same_language(first: str, second: str) -> bool:
    """True if two codes are for the same language, such as "es" and "es-mx"."""
    return base_language(first) == base_language(second)


@dataclass(frozen=True)
class LanguageSettings:
    """The language settings in config.ini, as read."""

    shared: Mapping[str, Any] = field(default_factory=dict)  # [languages]
    by_code: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # [languages.<code>]
    no_space: tuple[str, ...] = ()
    separate: tuple[str, ...] = ()


@dataclass(frozen=True)
class LanguageProfile:
    """Everything that depends on the language of a run."""

    code: str
    base: str
    target_ms: int
    max_ms: int
    max_chars: int
    join_with_space: bool
    cleanup: Cleanup
    caption_variants: tuple[str, ...]
    prefer_original: bool
    save_both: bool
    youtube_code: str  # what to look for among YouTube's caption tracks
    macwhisper_code: str  # what MacWhisper is told
    separate: bool  # a variant of this language gets a folder of its own
    has_markers: bool = False

    @property
    def joiner(self) -> str:
        """What goes between two pieces of text that are joined into one subtitle."""
        return " " if self.join_with_space else ""


def _words(value: str) -> list[str]:
    """Split a comma-separated (or one-per-line) setting."""
    return [word.strip() for word in re.split(r"[,\n]", value) if word.strip()]


def _lines(value: str) -> list[str]:
    """Split a setting with one entry per line."""
    return [line.strip() for line in value.splitlines() if line.strip()]


def _yes_no(key: str, value: str) -> bool:
    if value.strip().lower() not in ("yes", "no", "true", "false"):
        raise ValueError(f"{key} must be yes or no")
    return value.strip().lower() in ("yes", "true")


def _number(key: str, value: str, kind: type) -> Any:
    try:
        number = kind(value.strip())
    except ValueError:
        raise ValueError(f"{key} must be a number") from None
    if number <= 0:
        raise ValueError(f"{key} must be more than zero")
    return number


def _parse_entry(key: str, value: str, base: str | None) -> Any:
    """Check and convert one language setting; `base` is the language its section is for."""
    if key == "max_chars":
        return _number(key, value, int)
    if key in ("target_seconds", "max_seconds"):
        return _number(key, value, float)
    if key == "remove_markers":
        return tuple(_lines(value))
    if key == "speaker_labels":
        return tuple(_words(value))
    if key in ("prefer_original", "save_both"):
        return _yes_no(key, value)
    if key in ("no_space_languages", "separate_variants"):
        return tuple(language_code(word) for word in _words(value))
    if key == "caption_variants":
        codes = tuple(language_code(line) for line in _lines(value))
        if base and any(base_language(code) != base for code in codes):
            raise ValueError(f"caption_variants for {base} may only list {base} codes")
        return codes
    # youtube_code and macwhisper_code
    return language_code(value)


def parse_language_sections(sections: Mapping[str, Mapping[str, str]]) -> LanguageSettings:
    """Check the [languages] and [languages.<code>] sections; raise ValueError for a mistake.

    `sections` maps a section's name ("languages", "languages.es") to its settings.
    """
    shared: dict[str, Any] = {}
    by_code: dict[str, dict[str, Any]] = {}
    for name, entries in sections.items():
        code = None if name == "languages" else language_code(name.removeprefix("languages."))
        allowed = SHARED_KEYS if code is None else LANGUAGE_KEYS
        parsed: dict[str, Any] = {}
        for key, value in entries.items():
            if key not in allowed:
                raise ValueError(f"unknown setting '{key}' under [{name}]")
            try:
                parsed[key] = _parse_entry(key, value, base_language(code) if code else None)
            except ValueError as exc:
                raise ValueError(f"{exc} (under [{name}])") from None
        if code is None:
            shared = parsed
        else:
            by_code[code] = parsed
    return LanguageSettings(
        shared=shared,
        by_code=by_code,
        no_space=shared.get("no_space_languages", ()),
        separate=shared.get("separate_variants", ()),
    )


def _pick(sections: list[Mapping[str, Any]], key: str, default: Any) -> Any:
    """The first section's value for a setting; a language's own settings come first."""
    return next((section[key] for section in sections if key in section), default)


def _joined(sections: list[Mapping[str, Any]], key: str) -> tuple[str, ...]:
    """A list setting from every section, shared first, without repeats."""
    seen: dict[str, None] = {}
    for section in reversed(sections):
        for entry in section.get(key, ()):
            seen.setdefault(entry, None)
    return tuple(seen)


def _speaker_pattern(labels: tuple[str, ...]) -> re.Pattern[str] | None:
    """A pattern for a line that starts with a label such as "Speaker 1:"."""
    if not labels:
        return None
    names = "|".join(re.escape(label) for label in labels)
    return re.compile(
        rf"^\s*(?:[-–—]\s*)?(?:{names})\s*(?:#?\s*\d+|[A-Z])\s*[:：-]\s*", re.IGNORECASE
    )


def resolve_profile(code: str, settings: LanguageSettings | None = None) -> LanguageProfile:
    """Work out the settings for one language from config.ini and the fallbacks.

    ValueError for settings that don't make sense together.
    """
    settings = settings or LanguageSettings()
    code = code.lower()
    base = base_language(code)
    own = [settings.by_code[key] for key in dict.fromkeys((code, base)) if key in settings.by_code]
    sections = [*own, settings.shared]
    target = _pick(sections, "target_seconds", DEFAULT_TARGET_SECONDS)
    maximum = _pick(sections, "max_seconds", DEFAULT_MAX_SECONDS)
    if maximum < target:
        raise ValueError(f"max_seconds ({maximum:g}) is less than target_seconds ({target:g})")
    markers = _joined(sections, "remove_markers")
    labels = _joined(sections, "speaker_labels")
    no_space = {base_language(entry) for entry in settings.no_space}
    return LanguageProfile(
        code=code,
        base=base,
        target_ms=round(target * 1000),
        max_ms=round(maximum * 1000),
        max_chars=_pick(sections, "max_chars", BUILT_IN_MAX_CHARS.get(base, DEFAULT_MAX_CHARS)),
        join_with_space=base not in no_space,
        cleanup=Cleanup(frozenset(m.casefold() for m in markers), _speaker_pattern(labels))
        if markers or labels
        else NO_CLEANUP,
        caption_variants=_pick(own, "caption_variants", ()),
        prefer_original=_pick(sections, "prefer_original", True),
        save_both=_pick(sections, "save_both", False),
        youtube_code=_pick(own, "youtube_code", code),
        macwhisper_code=_pick(own, "macwhisper_code", base),
        separate=base in {base_language(entry) for entry in settings.separate},
        has_markers=bool(markers),
    )


def default_profile(code: str) -> LanguageProfile:
    """A language with no settings from config.ini."""
    return resolve_profile(code)
