"""Processing a whole run: one playlist, one batch of URLs, or a list of videos."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lingq import autoupload, splitting, upload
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
from .naming.names import shorten_title, tagged_name
from .naming.renaming import PENDING_FILE, finalize_names, load_pending
from .settings import Options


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


def _split_videos(folders: list[Path], options: Options) -> splitting.SplitResult:
    """Split the videos in these folders that are too big for LingQ, if the run is to."""
    if not options.split.enabled:
        return splitting.SplitResult()
    return splitting.split_video_folders(folders, options.split.max_bytes)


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
    with_video = set(upload.find_links(folder, set(names.values())))  # only YouTube lessons
    for parts in splitting.parts_of(folder, with_video).values():
        with_video |= {part.title for part in parts}
    autoupload.print_closing(options, target, upload_run, with_video)
    failed = tally.failures or upload_failed or upload_run.failed or split.failed
    return 1 if failed else 0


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
