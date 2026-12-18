"""Giving the files of a bulk import their final, well-shortened names at the end of a run.

While a run is going, an episode is named from its own title alone, which is always short
enough to import. Once the titles of the whole set are known, the names are worked out
together, and each episode's files are renamed to match. The names that are still waiting for
this are kept in a file, so a run that was interrupted is finished by the next one.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..errors import WorkflowError
from ..files import AUDIO_SUFFIXES, REPORT_FILE, episode_dirs, read_saved_json, write_json
from .names import plan_names, tagged_name

PENDING_FILE = "pending_names.json"
MEDIA_SUFFIXES = (*AUDIO_SUFFIXES, ".srt")


def load_pending(path: Path) -> dict[str, str | None]:
    """Episodes still to be renamed: video ID to the name chosen for it, or None if not yet."""
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or not all(
            isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in value.items()
        ):
            raise ValueError("expected an object of names")
        return value
    except (ValueError, OSError) as exc:
        raise WorkflowError(f"Cannot read existing file {path}: {exc}") from exc


def _container(folder: Path, layout: str, stem: str) -> Path:
    """The folder that is named after an episode: its extras folder, or the episode folder."""
    deliver, extras = episode_dirs(folder, layout, stem)
    return extras if layout == "bulk" else deliver


def _choose(
    pending: dict[str, str | None], names: dict[str, str], folder: Path, layout: str
) -> None:
    """Choose a final name for every pending episode that has none yet, from its saved title."""
    titles = {}
    tags: dict[str, str | None] = {}
    for video_id, chosen in pending.items():
        if chosen is None and video_id in names:
            report = read_saved_json(episode_dirs(folder, layout, names[video_id])[1] / REPORT_FILE)
            if title := report.get("title"):
                titles[video_id] = str(title)
                tags[video_id] = report.get("name_tag")
    taken = {name.casefold() for name in names.values()}
    taken |= {name.casefold() for name in pending.values() if name}
    for video_id, name in plan_names(titles).items():
        others = taken - {names[video_id].casefold()}  # every name but the episode's own
        if name.casefold() in others:
            name = tagged_name(titles[video_id], [tags.get(video_id), video_id], others)
        taken.add(name.casefold())
        pending[video_id] = name


def _differs(source: Path, target: Path) -> bool:
    """True if both exist and are different files, so one can't be renamed to the other."""
    return source.exists() and target.exists() and not target.samefile(source)


def _move(source: Path, target: Path) -> None:
    """Rename a file or folder if it is there."""
    if source.exists():
        source.rename(target)


def _rename_episode(folder: Path, layout: str, old: str, new: str) -> bool:
    """Rename one episode's files; False if one is in the way. Safe to repeat if interrupted.

    A bulk episode has its pair in the bulk folder and its other files in a folder of its own
    in Extras. In the episode layout both are inside the episode's own folder. Either way,
    the folder named after the episode is renamed last.
    """
    old_box, new_box = _container(folder, layout, old), _container(folder, layout, new)
    moved = new_box.exists() and not old_box.exists()  # an earlier run got this far
    deliver, extras = episode_dirs(folder, layout, new if moved else old)
    files = [
        (directory / f"{old}{suffix}", directory / f"{new}{suffix}")
        for directory in (deliver, extras)
        for suffix in MEDIA_SUFFIXES
    ]
    if any(_differs(source, target) for source, target in files) or _differs(old_box, new_box):
        return False
    for source, target in files:
        _move(source, target)
    if report := read_saved_json(extras / REPORT_FILE):
        write_json(extras / REPORT_FILE, report | {"filename_stem": new})
    _move(old_box, new_box)
    return True


def finalize_names(
    folder: Path,
    layout: str,
    names: dict[str, str],
    names_file: Path,
    pending: dict[str, str | None],
    pending_file: Path,
) -> int:
    """Rename the files of the pending episodes to their final names; return how many changed.

    The chosen names are saved before anything is renamed, so an interrupted run carries on
    with the same names instead of choosing again.
    """
    if not pending:
        return 0
    _choose(pending, names, folder, layout)
    write_json(pending_file, pending)
    changed = 0
    for video_id, new in list(pending.items()):
        old = names.get(video_id)
        if old is None:
            del pending[video_id]  # not an episode of this folder
        elif new is None:
            continue  # no saved title yet; a later run tries again
        elif old == new or _rename_episode(folder, layout, old, new):
            names[video_id] = new
            del pending[video_id]
            changed += old != new
        else:
            print(f"    Kept the name {old!r}: {new!r} is already in use", flush=True)
            continue
        write_json(names_file, names)
        write_json(pending_file, pending)
    return changed
