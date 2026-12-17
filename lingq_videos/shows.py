"""A show and its episodes, as a source lists them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Show:
    """A show (a playlist, or a podcast) and the episodes it lists."""

    info: dict[str, Any]  # at least "id" and "title"
    episodes: list[dict[str, str]]  # {"id", "title", "url"} in the order they are processed
    details: dict[str, dict[str, Any]] = field(default_factory=dict)  # episode url -> its info
