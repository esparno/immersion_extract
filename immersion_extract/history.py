"""What earlier runs left in a folder, and what a run reads from it: reports and names."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import sources
from .errors import WorkflowError
from .files import (
    EXTRAS_FOLDER,
    REPORT_FILE,
    episode_dirs,
    read_saved_json,
    save_text_atomic,
    slug,
)
from .naming.names import shorten_title, tagged_name
from .run_options import Options
from .transcripts.languages import same_language

# Files that only the previous layout created. A video's title can't produce them, so they
# tell an old folder apart from a new one that happens to have a similar name.
OLD_VIDEO_MARKERS = ("youtube_url.txt",)
OLD_PLAYLIST_MARKERS = ("Reports/_playlist_config.json", "Reports/_playlist_report.json")
# Episodes used to be left out for being too big for LingQ; they are split now, so a report that
# says so is out of date. (Its reason read "the audio is 250 MiB, over LingQ's 200 MiB limit".)
OLD_TOO_BIG_REASON = "over LingQ's"


def check_language(saved: dict[str, Any], language: str, folder: Path, force: bool = False) -> None:
    """Stop before mixing two languages in one folder, unless --force says to switch.

    Codes for the same language, such as "es" and "es-mx", don't count as different.
    """
    previous = saved.get("language")
    if previous and not same_language(str(previous), language):
        if not force:
            raise WorkflowError(
                f"{folder} already contains {previous} transcripts. Use the same language, "
                f"choose a different --output-dir for {language}, or use --force to switch "
                "the folder to the new language."
            )
        print(
            f"Switching {folder.name} from {previous} to {language}; "
            "saved captions and transcripts will be redone.",
            flush=True,
        )


def folder_suffix(options: Options) -> str:
    """What a folder's name ends with when each variant of the language gets its own folder."""
    return f"__{options.profile.code}" if options.profile.separate else ""


def check_layout(folder: Path, old_markers: tuple[str, ...]) -> None:
    """Refuse to touch a folder made by the previous layout."""
    if any((folder / marker).exists() for marker in old_markers):
        raise WorkflowError(
            f"{folder} uses the old layout, so nothing was changed. "
            "Use a different --output-dir to download it again."
        )


def already_processed(
    report: dict[str, Any],
    language: str,
    retry: bool = False,
    only_complete: bool = False,
    recheck_left_out: bool = False,
) -> bool:
    """True if an earlier run finished this episode, or left it out on purpose.

    A left-out episode stays left out (nothing is asked of its host again) unless
    recheck_left_out is set.

    Failed and partly successful episodes count too, unless retry is set or only_complete says
    that just a complete one does. (Without a limit, a failed episode is tried again at once.
    With one, it is left alone, or it would use up the limit on every run.)
    """
    finished = ("complete",) if retry or only_complete else ("complete", "partial", "failed")
    if report.get("status") == "skipped" and not recheck_left_out:
        if OLD_TOO_BIG_REASON in str(report.get("skip_reason")):
            return False
        finished = ("skipped",)
    return report.get("status") in finished and same_language(
        str(report.get("language") or ""), language
    )


def already_processed_url(
    url: str,
    base_dir: Path,
    language: str,
    retry: bool,
    suffix: str = "",
    only_complete: bool = False,
    recheck_left_out: bool = False,
) -> bool:
    """True if this video's folder holds a finished report from an earlier run."""
    video_id = sources.episode_id(url)
    if not video_id:
        return False
    for folder in base_dir.glob(f"*__{slug(video_id)}{suffix}"):
        report = read_saved_json(folder / EXTRAS_FOLDER / REPORT_FILE)
        if already_processed(report, language, retry, only_complete, recheck_left_out):
            return True
    return False


def saved_episode_report(
    folder: Path, layout: str, names: dict[str, str], episode: dict[str, str]
) -> dict[str, Any]:
    """Find an episode's report from an earlier run, or return nothing."""
    video_id = episode.get("id") or sources.episode_id(episode["url"])
    stem = names.get(video_id or "")
    if not stem:
        return {}
    return read_saved_json(episode_dirs(folder, layout, stem)[1] / REPORT_FILE)


def load_episode_names(path: Path) -> dict[str, str]:
    """Load the saved video ID to filename index for a playlist."""
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected an object")
        names = {}
        for video_id, stem in value.items():
            if (
                isinstance(video_id, str)
                and re.fullmatch(r"[A-Za-z0-9_-]+", video_id)
                and isinstance(stem, str)
                and slug(stem) == stem
            ):
                names[video_id] = stem
        return names
    except (ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read existing filename index {path}: {exc}") from exc


def choose_episode_stem(
    video_id: str, title: str, names: dict[str, str], tag: str | None = None
) -> str:
    """Pick a unique file name, within LingQ's length limit, and keep it on later runs.

    An episode whose title is taken gets a suffix: `tag` (a podcast episode's date) if the
    source gives one, or else its ID.
    """
    if video_id in names:
        return names[video_id]
    desired = shorten_title(title)
    taken = {name.casefold() for name in names.values()}
    if desired.casefold() in taken:
        desired = tagged_name(title, [tag, video_id], taken)
    if desired.casefold() in taken:
        raise WorkflowError(f"Filename conflict for episode ID {video_id}")
    names[video_id] = desired
    return desired


def write_episode_list(folder: Path, entries: list[dict[str, str]]) -> None:
    """Write every episode's title and link, in playlist order.

    An episode whose link doesn't contain its ID also gets an ID line, so the upload can
    still put the episodes in order.
    """
    blocks = []
    for episode in entries:
        lines = [f"Title: {episode['title']}", f"URL: {episode['url']}"]
        if episode.get("id") and sources.episode_id(episode["url"]) != episode["id"]:
            lines.append(f"ID: {episode['id']}")
        blocks.append("\n".join(lines))
    save_text_atomic(folder / "episodes.txt", "\n\n".join(blocks) + "\n")
