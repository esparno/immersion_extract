"""Processing a whole run: one playlist, one batch of URLs, or a list of videos."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .lingq import autoupload, reading
from . import splitting
from . import sources
from .episode import process_episode
from .errors import ProRequiredError, WorkflowError
from .files import (
    BULK_FOLDER,
    EXTRAS_FOLDER,
    REPORT_FILE,
    UNTITLED_VIDEO,
    clean_title,
    episode_dirs,
    read_saved_json,
    save_text_atomic,
    slug,
    utc_now,
    write_json,
)
from .transcripts.languages import same_language
from .naming.renaming import PENDING_FILE, finalize_names, load_pending
from .run_options import Options
from .counting import Tally, choose_action, is_skipped, run_total
from .history import (
    OLD_PLAYLIST_MARKERS,
    already_processed,
    check_language,
    check_layout,
    choose_episode_stem,
    folder_suffix,
    load_episode_names,
    saved_episode_report,
    write_episode_list,
)


def _split_titles(folder: Path, options: Options, stem: str | None) -> list[str] | None:
    """The titles of the parts an episode was split into, or None if it wasn't split."""
    if not stem:
        return None
    episode = splitting.Episode.in_collection(folder, stem, options.layout == "bulk")
    parts = splitting.current_parts(episode)
    return [part.title for part in parts] if parts else None


def _split_big(folder: Path, names: dict[str, str], options: Options) -> splitting.SplitResult:
    """Split the episodes of the folder that are too big for LingQ, if the run is to."""
    if not options.split.enabled:
        return splitting.SplitResult()
    return splitting.split_collection(folder, names.values(), options.split.max_bytes)


def _is_done(saved: dict[str, Any], options: Options) -> bool:
    """True if an earlier run finished (or left out) the episode with this saved report."""
    return already_processed(
        saved,
        options.language,
        options.retry,
        only_complete=not options.limit,
        recheck_left_out=options.recheck_left_out,
    )


def _episodes_to_do(
    episodes: list[dict[str, str]], folder: Path, names: dict[str, str], options: Options
) -> int:
    """How many episodes of a playlist or batch this run will start, before any limit."""
    saved = (saved_episode_report(folder, options.layout, names, e) for e in episodes)
    return sum(1 for report in saved if not is_skipped(_is_done(report, options), options))


def _check_episode(
    episode: dict[str, str],
    folder: Path,
    names: dict[str, str],
    options: Options,
    tally: Tally,
    contents: autoupload.CourseContents | None = None,
) -> str:
    """Decide what to do with an episode of a playlist or batch (see choose_action)."""
    saved = saved_episode_report(folder, options.layout, names, episode)
    done = _is_done(saved, options)
    video_id = episode.get("id") or sources.episode_id(episode["url"])
    stem = names.get(video_id or "")
    split_into = _split_titles(folder, options, stem)
    status = autoupload.upload_status(contents, video_id, stem, split_into)
    name = str(saved.get("title") or episode["title"])
    if saved.get("status") == "skipped":
        name += f" (left out earlier: {saved.get('skip_reason')})"
    action = choose_action(tally, options, done, name, status)
    if action == "skip":
        # Keep the title and link we already know, rather than the placeholders.
        episode["title"] = str(saved.get("title") or episode["title"])
        episode["url"] = str(saved.get("url") or episode["url"])
    return action


def _process_one(
    episode: dict[str, str],
    folder: Path,
    names: dict[str, str],
    names_file: Path,
    known_info: dict[str, dict[str, Any]],
    pending: dict[str, str | None],
    pending_file: Path,
    options: Options,
) -> dict[str, Any]:
    """Process one episode of a collection, turning an unexpected error into a failed result."""
    try:
        info = known_info.get(episode["url"]) or sources.source_for(episode["url"]).get_info(
            episode["url"], options
        )
        episode.setdefault("id", str(info["id"]))
        # Favor the exact full video title over possible flat-list placeholders.
        episode["title"] = clean_title(info.get("title"), episode["title"])
        episode["url"] = str(info.get("webpage_url") or episode["url"])
        is_new = episode["id"] not in names
        stem = choose_episode_stem(episode["id"], episode["title"], names, info.get("name_tag"))
        write_json(names_file, names)  # persist after every completed title lookup
        if is_new and options.layout == "bulk":
            pending[episode["id"]] = None  # renamed with the other episodes at the end
            write_json(pending_file, pending)
        deliver_dir, extras_dir = episode_dirs(folder, options.layout, stem)
        info_dir = extras_dir if options.layout == "bulk" else deliver_dir
        info_dir.mkdir(parents=True, exist_ok=True)
        save_text_atomic(
            info_dir / "info.txt", f"Title: {episode['title']}\nURL: {episode['url']}\n"
        )
        return process_episode(
            episode["url"],
            info,
            stem,
            deliver_dir,
            extras_dir,
            options,
            pairs_only=options.layout == "bulk",
        )
    except ProRequiredError:
        raise
    except Exception as exc:
        print(f"    FAILED: {exc}", file=sys.stderr)
        return {"status": "failed", "errors": [str(exc)]}


def _save_report(
    folder: Path,
    title: str,
    total: int,
    options: Options,
    report_extra: dict[str, Any],
    tally: Tally,
) -> None:
    """Write the run's report."""
    write_json(
        folder / REPORT_FILE,
        {
            "title": title,
            **report_extra,
            "language": options.language,
            "total": total,
            "processed": tally.processed,
            "skipped_already_processed": tally.skipped,
            "complete": tally.successes,
            "partial_or_failed": len(tally.failures),
            "failures": tally.failures,
            "left_out": tally.left_out,
            "used_automatic_captions": tally.used_auto,
            "updated_utc": utc_now(),
        },
    )


def _print_run_summary(
    folder: Path, options: Options, tally: Tally, split: splitting.SplitResult
) -> None:
    """Print how the downloads went. (The upload's part follows it, under the same heading.)"""
    where = folder / BULK_FOLDER if options.layout == "bulk" else folder
    skipped = f"; {tally.skipped} downloads skipped" if tally.skipped else ""
    skipped += f"; {len(tally.left_out)} left out" if tally.left_out else ""
    pairs = "downloaded in this run" if options.upload.enabled else "ready to import"
    print(
        f"\nRun summary:\nFinished: {tally.successes} fully complete; "
        f"{len(tally.failures)} partial/failed{skipped}."
        f"\nAudio/SRT pairs {pairs}: {tally.pairs}, in {where}"
    )
    if tally.used_auto:
        print(f"Episodes using automatic captions (see report.json): {len(tally.used_auto)}")
    for left_out in tally.left_out:
        print(f"  Left out: {left_out['title']}: {left_out['reason']}")
    splitting.print_summary(split)
    for failure in tally.failures:
        print(f"  {failure['title']}: {'; '.join(failure['errors'])}", file=sys.stderr)


def process_collection(
    folder: Path,
    title: str,
    episodes: list[dict[str, str]],
    options: Options,
    report_extra: dict[str, Any],
    known_info: dict[str, dict[str, Any]] | None = None,
    source: str = "",
) -> int:
    """Process a group of videos into one folder (a playlist, or a batch of URLs).

    In the bulk layout, each episode is first named from its own title. At the end, the names
    of all the episodes not yet renamed are worked out together, so that a series' shared
    name is shortened and each episode keeps what tells it apart; the files are renamed.

    With uploading on, the course is found before anything is downloaded, and the episodes
    this run processed are uploaded at the end (--upload-all also uploads the earlier ones
    first). `source` says what is being imported, for the first line.

    Returns the exit status: 0 if all episodes completed, otherwise 1.
    """
    target = autoupload.begin(options, source or title, default_name=title)
    extras = folder / EXTRAS_FOLDER
    state_file = extras / "folder.json"
    saved_state = read_saved_json(state_file)
    check_language(saved_state, options.language, folder, options.force)
    extras.mkdir(parents=True, exist_ok=True)
    if options.layout == "bulk":
        (folder / BULK_FOLDER).mkdir(exist_ok=True)
    # Written before processing, so an interrupted run still records its language.
    # A folder keeps the code it was made with when the new one is for the same language.
    kept = saved_state.get("language")
    same = kept and same_language(str(kept), options.language)
    write_json(state_file, {"language": kept if same else options.language})
    names_file = extras / "filenames.json"
    names = load_episode_names(names_file)
    pending_file = extras / PENDING_FILE
    pending = load_pending(pending_file)
    write_episode_list(folder, episodes)
    print(f"{title} | {len(episodes)} episodes | {folder}", flush=True)
    upload_failed = False
    split = splitting.SplitResult()
    if target and options.upload.upload_all:  # episodes from earlier runs go first
        if options.layout == "bulk":
            finalize_names(folder, options.layout, names, names_file, pending, pending_file)
        split.add(_split_big(folder, names, options))
        upload_failed = autoupload.upload_collection(
            options, target, folder, names, None, earlier=True
        ).failed
    contents = autoupload.course_contents(options, target)
    tally = Tally()
    # The list written for you stays in playlist order; only the processing order changes.
    ordered = episodes[::-1] if options.reverse else episodes
    total = run_total(_episodes_to_do(episodes, folder, names, options), options)
    for episode in ordered:
        action = _check_episode(episode, folder, names, options, tally, contents)
        if action == "skip":
            continue
        if action == "stop":
            break
        tally.processed += 1
        print(f"[{tally.processed}/{total}] {episode['title']}", flush=True)
        result = _process_one(
            episode, folder, names, names_file, known_info or {}, pending, pending_file, options
        )
        tally.record(episode, result)
        if episode.get("id"):
            tally.touched.add(episode["id"])
        # Keep the title and link list up to date even if a later episode fails.
        write_episode_list(folder, episodes)
    write_episode_list(folder, episodes)
    if options.layout == "bulk":
        finalize_names(folder, options.layout, names, names_file, pending, pending_file)
    split.add(_split_big(folder, names, options))
    _save_report(folder, title, len(episodes), options, report_extra, tally)
    upload_run = autoupload.UploadRun()
    if target:
        upload_run = autoupload.upload_collection(options, target, folder, names, tally.touched)
    _print_run_summary(folder, options, tally, split)
    with_video = set(reading.find_links(folder, set(names.values())))  # only YouTube lessons
    for parts in splitting.parts_of(folder, with_video).values():
        with_video |= {part.title for part in parts}
    autoupload.print_closing(options, target, upload_run, with_video)
    failed = tally.failures or upload_failed or upload_run.failed or split.failed
    return 1 if failed else 0


def process_playlist(playlist_url: str, base_dir: Path, options: Options) -> int:
    """Process every video in a playlist into a folder named after it."""
    show = sources.source_for(playlist_url).list_show(playlist_url, options)
    info, episodes = show.info, show.episodes
    playlist_id = slug(str(info.get("id") or "playlist"))
    title = clean_title(info.get("title"), "Playlist")
    # Reuse an existing playlist folder by ID even if YouTube renamed the playlist.
    # The ID suffix prevents collisions between identically named playlists.
    suffix = folder_suffix(options)
    existing = sorted(p for p in base_dir.glob(f"*__{playlist_id}{suffix}") if p.is_dir())
    folder = existing[0] if existing else base_dir / f"{slug(title)}__{playlist_id}{suffix}"
    check_layout(folder, OLD_PLAYLIST_MARKERS)
    extra = {"playlist_id": playlist_id, "playlist_url": playlist_url}
    return process_collection(
        folder, title, episodes, options, extra, show.details, source=playlist_url
    )


def process_url_batch(
    urls: list[str], base_dir: Path, options: Options, batch_name: str | None
) -> int:
    """Process a list of URLs into one folder, like a playlist.

    The folder is named by batch_name, or after the first video.
    """
    known_info = {}
    if batch_name:
        name = slug(batch_name)
    else:
        print(f"\nChecking: {urls[0]}", flush=True)
        try:
            known_info[urls[0]] = sources.source_for(urls[0]).get_info(urls[0], options)
        except WorkflowError as exc:
            raise WorkflowError(
                f"Cannot name the folder after the first episode ({exc}); use --batch-name"
            ) from exc
        name = slug(clean_title(known_info[urls[0]].get("title"), UNTITLED_VIDEO))
    episodes = []
    for url in urls:
        episode = {"url": url, "title": url}
        if video_id := sources.episode_id(url):
            episode["id"] = video_id
        episodes.append(episode)
    return process_collection(
        base_dir / f"{name}{folder_suffix(options)}",
        name,
        episodes,
        options,
        {},
        known_info,
        source=f"{len(urls)} URLs",
    )
