"""Lets the package run with `python3 -m immersion_extract`."""

from __future__ import annotations

import sys

from .commands.cli import main


if __name__ == "__main__":
    sys.exit(main())
