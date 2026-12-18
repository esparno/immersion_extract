"""Counting a run's episodes and deciding, for each, whether to skip it, stop, or process it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .run_options import Options


@dataclass
class Tally:
    """Running counts for a run, used for the summary at the end."""

    processed: int = 0
    skipped: int = 0
    successes: int = 0
    pairs: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)
    left_out: list[dict[str, Any]] = field(default_factory=list)  # skipped on purpose, not failed
    used_auto: list[str] = field(default_factory=list)
    touched: set[str] = field(default_factory=set)  # IDs of the episodes this run processed

    def record(self, episode: dict[str, str], result: dict[str, Any]) -> None:
        """Count one finished episode."""
        if result["status"] == "skipped":
            self.left_out.append(
                {
                    "id": episode.get("id"),
                    "title": episode["title"],
                    "reason": result.get("skip_reason", ""),
                }
            )
            return
        if result["status"] == "complete":
            self.successes += 1
        else:
            self.failures.append(
                {
                    "id": episode.get("id"),
                    "title": episode["title"],
                    "status": result["status"],
                    "errors": result.get("errors", []),
                }
            )
        if result.get("import_source"):
            self.pairs += 1
        if result.get("import_source") == "auto":
            self.used_auto.append(episode["title"])


def is_skipped(done: bool, options: Options) -> bool:
    """True if an episode an earlier run finished is skipped: --rebuild and --force redo it."""
    return done and not (options.force or options.rebuild)


def run_total(pending: int, options: Options) -> int:
    """How many episodes a run will work on: those not skipped, up to the limit."""
    return min(pending, options.limit) if options.limit else pending


def choose_action(
    tally: Tally, options: Options, done: bool, name: str, upload_status: str = ""
) -> str:
    """Decide whether to "skip" this video, "stop" the run, or "run" it.

    A video an earlier run already finished is skipped (unless --rebuild or --force); it is
    not counted and has no number. Every other video is counted as it is started, whether it
    ends up done, failed or left out. With --limit, the run stops once that many have been
    started. The skip line says how the video's upload stands when uploading is on
    ("upload complete" or "not uploaded").
    """
    if is_skipped(done, options):
        tally.skipped += 1
        status = f", {upload_status}" if upload_status else ""
        print(f"Skipped download{status}: {name}")
        return "skip"
    if options.limit and tally.processed >= options.limit:
        print(f"Reached --limit {options.limit}; run again to continue.")
        return "stop"
    return "run"
