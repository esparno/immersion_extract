"""What the commands share: the program's name for help messages, and argument readers."""

from __future__ import annotations

from ..config_ini import parse_priority

import argparse
import os
from ..transcripts.languages import language_code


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
