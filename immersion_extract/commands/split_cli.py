"""The `split` command, which cuts episodes that are too big for LingQ into parts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .. import limits
from .. import splitting
from ..errors import WorkflowError
from ..files import EXTRAS_FOLDER, MIB, read_saved_json
from ..naming.renaming import PENDING_FILE, load_pending
from ..config_ini import CONFIG_FILENAME, PROJECT_DIR, load_settings
from .common import command_name
from ..tools import ensure_tools
from .upload_cli import find_folder


def build_split_parser() -> argparse.ArgumentParser:
    """Define the options of the split command."""
    prog = f"{command_name()} split"
    parser = argparse.ArgumentParser(
        prog=prog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Split the episodes of a finished folder whose audio is too big for LingQ "
        "(which refuses audio files over 200 MB or 120 minutes) into the fewest equal parts "
        "that fit, each with its own SRT. The cuts are made in the gaps between subtitles and "
        "the audio is copied, not re-encoded. The upload then sends the parts instead of the "
        "episode. Episodes already split, and episodes that fit, are left alone, so it is safe "
        "to run again.",
        epilog=f"""examples:
  # split what is too big in a playlist or batch folder
  {prog} 'My Playlist__PLAYLIST_ID'

  # split anything over 100 MB
  {prog} 'My Playlist__PLAYLIST_ID' --max-mb 100""",
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="The folder of a playlist or batch run, the folder of one episode from a URL-list "
        "run, or its name in the output folder",
    )
    parser.add_argument(
        "--max-mb",
        type=float,
        metavar="MB",
        help="Split audio over this size, in megabytes; at most 200, which LingQ accepts "
        f"(default: max_audio_mb under [split] in {CONFIG_FILENAME}, else "
        f"{limits.DEFAULT_MAX_AUDIO_MB})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help=f"Where to look for a folder given by name (default: {CONFIG_FILENAME} setting)",
    )
    return parser


def _split_folder(folder: Path, limit: int) -> splitting.SplitResult:
    """Split what is too big in a playlist or batch folder, or in one episode's folder."""
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    if names:
        if load_pending(folder / EXTRAS_FOLDER / PENDING_FILE):
            raise WorkflowError(
                "Some files in this folder have not been given their final names yet. "
                "Run the same download command again to finish, then split."
            )
        return splitting.split_collection(folder, names.values(), limit)
    if episode := splitting.Episode.in_video_folder(folder):
        return splitting.split_episodes([episode], limit)
    raise WorkflowError(f"{folder} is not a folder made by a playlist, batch or URL-list run.")


def split_command(argv: list[str]) -> int:
    """Run the split command; return the exit status."""
    args = build_split_parser().parse_args(argv)
    try:
        ensure_tools(("ffmpeg", "ffprobe"))
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        folder = find_folder(args.folder, args.output_dir or settings.output_dir)
        megabytes = args.max_mb if args.max_mb is not None else settings.max_audio_mb
        limit = limits.limit_bytes(
            megabytes, "--max-mb" if args.max_mb is not None else "max_audio_mb"
        )
        print(f"{folder.name}: splitting audio over {limit / MIB:g} MB")
        result = _split_folder(folder, limit)
        if result.split:
            parts = sum(count for _, count in result.split)
            print(f"Split {len(result.split)} episodes into {parts} parts.")
        elif not result.failed:
            print("Nothing to split.")
        if result.failed:
            print(f"Could not split {len(result.failed)} (listed above).", file=sys.stderr)
        return 1 if result.failed else 0
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130
