"""The list of episode links that a download reads: episode_urls.txt."""

from __future__ import annotations

from pathlib import Path

from ..config_ini import PROJECT_DIR
from ..errors import WorkflowError

URLS_FILE = "episode_urls.txt"
OLD_URLS_FILE = "youtube_urls.txt"  # what the list was called before podcasts


def default_urls_file() -> Path:
    """The list read when no file is given: episode_urls.txt, or the old name if that is
    the one that exists (with a note about the new name)."""
    current, old = PROJECT_DIR / URLS_FILE, PROJECT_DIR / OLD_URLS_FILE
    if not current.is_file() and old.is_file():
        print(f"Note: reading {OLD_URLS_FILE}, which is now called {URLS_FILE}.", flush=True)
        return old
    return current


def read_url_entries(path: Path) -> list[tuple[str, str | None]]:
    """Return the unique links in a file, each with the title given after " | " (or None),
    ignoring blank lines and # comments."""
    if not path.is_file():
        raise WorkflowError(f"URLs file not found: {path}")
    entries: list[tuple[str, str | None]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        link, _, title = line.partition(" |")
        link = link.strip()
        if not link.startswith(("https://", "http://")):
            raise WorkflowError(f"Expected a web link to an episode, got: {line[:100]}")
        if link not in [known for known, _ in entries]:
            entries.append((link, " ".join(title.split()) or None))
    if not entries:
        raise WorkflowError("The URLs file has no links")
    return entries
