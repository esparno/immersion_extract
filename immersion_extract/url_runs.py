"""Processing a list of episode links, each into its own folder (the URL-list mode)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .lingq import autoupload
from . import splitting
from . import sources
from .episode import process_episode
from .errors import ProRequiredError, WorkflowError
from .files import (
    EXTRAS_FOLDER,
    REPORT_FILE,
    UNTITLED_VIDEO,
    clean_title,
    read_saved_json,
    save_text_atomic,
    slug,
)
from .naming.names import shorten_title
from .run_options import Options
from .counting import Tally, choose_action, is_skipped, run_total
from .history import (
    OLD_VIDEO_MARKERS,
    already_processed_url,
    check_language,
    check_layout,
    folder_suffix,
)


def process_video(url: str, base_dir: Path, options: Options) -> dict[str, Any]:
    """Process one video into its own folder (URL-list mode)."""
    print(f"\nChecking: {url}", flush=True)
    info = sources.source_for(url).get_info(url, options)
    video_id = slug(str(info["id"]))
    title = clean_title(info.get("title"), UNTITLED_VIDEO)
    # The ID suffix finds the same folder again even if the video is renamed.
    suffix = folder_suffix(options)
    existing = sorted(f for f in base_dir.glob(f"*__{video_id}{suffix}") if f.is_dir())
    folder = existing[0] if existing else base_dir / f"{slug(title)}__{video_id}{suffix}"
    check_layout(folder, OLD_VIDEO_MARKERS)
    saved = read_saved_json(folder / EXTRAS_FOLDER / REPORT_FILE)
    check_language(saved, options.language, folder, options.force)
    stem = str(saved.get("filename_stem") or shorten_title(title))
    folder.mkdir(parents=True, exist_ok=True)
    video_url = str(info.get("webpage_url") or url)
    save_text_atomic(folder / "info.txt", f"Title: {title}\nURL: {video_url}\n")
    result = process_episode(
        video_url, info, stem, folder, folder / EXTRAS_FOLDER, options, pairs_only=False
    )
    return result | {"folder": str(folder)}


def video_folders(url: str, base_dir: Path, suffix: str) -> list[Path]:
    """The folders an earlier run made for this video (a URL-list run's folder for each video)."""
    video_id = sources.episode_id(url)
    return sorted(base_dir.glob(f"*__{slug(video_id)}{suffix}")) if video_id else []


def process_url_list(urls: list[str], base_dir: Path, options: Options) -> int:
    """Process each video into its own folder, continuing past failures.

    With uploading on, the course is found before anything is downloaded, and the videos
    this run finished are uploaded at the end (--upload-all uploads the earlier ones first).

    Returns the exit status.
    """
    target = autoupload.begin(options, f"{len(urls)} URLs", default_name=None)
    upload_failed = False
    split = splitting.SplitResult()
    if target and options.upload.upload_all:
        before = [f for url in urls for f in video_folders(url, base_dir, folder_suffix(options))]
        split.add(_split_videos(before, options))
        upload_failed = autoupload.upload_videos(options, target, before, earlier=True).failed
    contents = autoupload.course_contents(options, target)
    finished: dict[int, Path] = {}  # a finished video's place in the list: its folder
    tally = Tally()
    failures = []
    left_out: list[tuple[str, str]] = []
    ordered = urls[::-1] if options.reverse else urls

    def is_done(url: str) -> bool:
        return already_processed_url(
            url,
            base_dir,
            options.language,
            options.retry,
            folder_suffix(options),
            only_complete=not options.limit,
            recheck_left_out=options.recheck_left_out,
        )

    total = run_total(sum(1 for u in urls if not is_skipped(is_done(u), options)), options)
    for url in ordered:
        status = autoupload.upload_status(contents, sources.episode_id(url), None)
        action = choose_action(tally, options, is_done(url), url, status)
        if action == "skip":
            continue
        if action == "stop":
            break
        tally.processed += 1
        print(f"[{tally.processed}/{total}]", flush=True)
        try:
            result = process_video(url, base_dir, options)
            if result["status"] == "skipped":
                left_out.append((url, result.get("skip_reason", "")))
                continue
            if result["status"] != "complete":
                raise WorkflowError("; ".join(result["errors"]))
            tally.successes += 1
            finished[urls.index(url)] = Path(result["folder"])
        except ProRequiredError:
            raise
        except Exception as exc:
            failures.append((url, str(exc)))
            print(f"  FAILED: {exc}", file=sys.stderr, flush=True)
    done = [finished[i] for i in sorted(finished)]
    split.add(_split_videos(done, options))
    upload_run = autoupload.UploadRun()
    if target:
        upload_run = autoupload.upload_videos(options, target, done)
    skipped = f"; {tally.skipped} downloads skipped" if tally.skipped else ""
    skipped += f"; {len(left_out)} left out" if left_out else ""
    print(
        f"\nRun summary:\nFinished: {tally.successes} succeeded; {len(failures)} failed{skipped}."
    )
    for url, reason in left_out:
        print(f"  Left out: {url}: {reason}")
    splitting.print_summary(split)
    for url, reason in failures:
        print(f"  {url}: {reason}", file=sys.stderr)
    if tally.successes:
        print("Each episode folder has matching audio and SRT files to import into LingQ.")
    if target:
        folders = (f for url in urls for f in video_folders(url, base_dir, folder_suffix(options)))
        lessons = [lesson for f in folders for lesson in autoupload.video_folder_lessons(f)]
        autoupload.print_closing(options, target, upload_run, {x.title for x in lessons if x.link})
    return 1 if failures or upload_failed or upload_run.failed or split.failed else 0


def _split_videos(folders: list[Path], options: Options) -> splitting.SplitResult:
    """Split the videos in these folders that are too big for LingQ, if the run is to."""
    if not options.split.enabled:
        return splitting.SplitResult()
    return splitting.split_video_folders(folders, options.split.max_bytes)
