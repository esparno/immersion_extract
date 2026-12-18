"""What LingQ accepts, in one place, and how far under it this program keeps.

The numbers come from LingQ's website and from tests against it, so LingQ may change them.
"""

from __future__ import annotations

from .errors import WorkflowError
from .files import MIB

# Lesson titles. LingQ has cut titles at 60 bytes of UTF-8 text (a letter with an accent takes
# two bytes, a Korean letter three); a later test kept longer ones, so this is only a safe size.
MAX_TITLE_BYTES = 60

# Audio files: no more than 200 MB, and no longer than 120 minutes, however small the file is.
MAX_AUDIO_BYTES = 200 * MIB
DEFAULT_MAX_AUDIO_MB = 190  # split audio over this: room for the SRT sent in the same request
MAX_PART_MINUTES = 115  # split audio longer than this (LingQ's own limit is 120 minutes)
MAX_PART_MS = MAX_PART_MINUTES * 60_000

# Import requests: LingQ refuses ones of about 200 MiB (202 MB went through in tests, 228 MB
# did not), so requests are kept a little under that.
REQUEST_LIMIT_MB = 200
DEFAULT_REQUEST_MB = 195


def too_high_message(name: str) -> str:
    """What to say about a size limit set above what LingQ accepts."""
    return f"{name} can't be over {MAX_AUDIO_BYTES // MIB} MB: LingQ refuses larger audio files"


def limit_bytes(megabytes: float | None, name: str = "--max-mb") -> int:
    """The size over which audio is split: the setting in megabytes, or the built-in size."""
    if megabytes is None:
        return DEFAULT_MAX_AUDIO_MB * MIB
    if megabytes <= 0:
        raise WorkflowError(f"{name} must be more than 0")
    if megabytes * MIB > MAX_AUDIO_BYTES:
        raise WorkflowError(too_high_message(name))
    return int(megabytes * MIB)
