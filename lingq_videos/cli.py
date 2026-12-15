"""The command line."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .errors import WorkflowError
from .runs import process_playlist, process_url_batch, process_url_list
from .languages import TESTED_LANGUAGES, language_code, resolve_profile
from .settings import (
    CONFIG_FILENAME,
    DEFAULT_MACWHISPER,
    DEFAULT_OUTPUT_DIR,
    LAYOUTS,
    MACWHISPER_MODES,
    Options,
    load_settings,
)
from .tools import ensure_tools
from .upload import (
    DEFAULT_REQUEST_MB,
    MIB,
    find_api_key,
    folder_language,
    lingq_language,
    list_courses,
    make_plan,
    pending_links,
    resolve_course,
    run_upload,
)


# The folder holding config.ini and youtube_urls.txt.
PROJECT_DIR = Path(__file__).resolve().parent.parent


def _language_argument(value: str) -> str:
    """Read --language, so that a mistake is explained."""
    try:
        return language_code(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    """Define the command-line options."""
    parser = argparse.ArgumentParser(
        prog=os.environ.get("LINGQ_VIDEOS_COMMAND", "python3 -m lingq_videos"),
        description="YouTube → MP3 + timed SRT for LingQ (audio only, no video download). "
        "Run '... upload --help' for the command that sends a finished bulk folder to LingQ, "
        "and '... courses' to list your LingQ courses and their numbers.",
    )
    parser.add_argument(
        "urls",
        nargs="?",
        type=Path,
        default=None,
        help="Optional URL list (default: youtube_urls.txt beside this script)",
    )
    parser.add_argument(
        "--playlist",
        "--pl",
        metavar="YOUTUBE_PLAYLIST_URL",
        help="Process an entire playlist",
    )
    parser.add_argument(
        "--language",
        "-l",
        type=_language_argument,
        metavar="CODE",
        help="Transcript language code, as YouTube names it: ko, es, fr, ja, pt-BR... "
        f"(default: the language setting in {CONFIG_FILENAME}). Only ko and es are tested; "
        "other languages are experimental.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help=f"Destination (default: {CONFIG_FILENAME} setting, else {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--layout",
        choices=LAYOUTS,
        help="bulk: one folder of MP3/SRT pairs; episode: a folder per video "
        f"(default: {CONFIG_FILENAME} setting, else bulk for playlists and episode for URL lists)",
    )
    parser.add_argument(
        "--batch-name",
        help="Name for the folder of a URL-list run with the bulk layout "
        "(default: the first video's title)",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        metavar="COUNT",
        help="Process at most COUNT videos this run, skipping any that an earlier run "
        "already processed, so the next run continues where this one stopped. "
        f"0 means no limit (default: {CONFIG_FILENAME} setting, else no limit)",
    )
    parser.add_argument(
        "--reverse",
        action=argparse.BooleanOptionalAction,
        help="Process the videos last to first (--no-reverse turns off a config.ini setting). "
        "With --limit, the limit then counts from the end of the list",
    )
    parser.add_argument(
        "--retry",
        action="store_true",
        help="With --limit, don't skip videos that failed or only partly worked earlier",
    )
    parser.add_argument("--model", help="Override the MacWhisper model ID for this run")
    parser.add_argument(
        "--macwhisper",
        choices=MACWHISPER_MODES,
        help=f"When to transcribe (default: {CONFIG_FILENAME} setting, else {DEFAULT_MACWHISPER})",
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "-b",
        "--browser",
        "--cookies-from-browser",
        dest="browser",
        choices=("chrome", "firefox", "safari", "brave", "edge"),
        default="chrome",
        help="Use cookies from this browser (default: chrome; no flag needed)",
    )
    auth.add_argument(
        "--no-browser-cookies",
        action="store_true",
        help="Do not pass browser cookies (for public videos that work without login)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run MacWhisper even if a saved transcript exists, and allow switching a "
        "folder to a different language",
    )
    return parser


def read_url_file(path: Path) -> list[str]:
    """Return the unique video URLs in a file, ignoring blank lines and # comments."""
    if not path.is_file():
        raise WorkflowError(f"URLs file not found: {path}")
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith(("https://", "http://")):
            raise WorkflowError(f"Expected a video URL, got: {line[:100]}")
        if line not in urls:
            urls.append(line)
    if not urls:
        raise WorkflowError("The URLs file has no video links")
    return urls


def build_upload_parser() -> argparse.ArgumentParser:
    """Define the options of the upload command."""
    command = os.environ.get("LINGQ_VIDEOS_COMMAND", "python3 -m lingq_videos")
    parser = argparse.ArgumentParser(
        prog=f"{command} upload",
        description="Upload a bulk folder's MP3/SRT pairs to LingQ as the lessons of a course. "
        f"The API key comes from the LINGQ_API_KEY environment variable, or api_key under "
        f"[lingq] in {CONFIG_FILENAME}.",
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="The bulk folder (one with LingQ_Bulk_Import in it), or its name in the output folder",
    )
    parser.add_argument(
        "--course",
        metavar="ID_OR_NAME",
        help="Add the lessons to this existing course instead of making a new one: its number "
        "(in its LingQ address, or from the courses command) or its title",
    )
    parser.add_argument(
        "--title",
        help="Name for a new course (default: the folder's name, shortened to fit)",
    )
    parser.add_argument(
        "--language",
        "-l",
        type=_language_argument,
        metavar="CODE",
        help="LingQ language code (default: the language the folder was downloaded in)",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        metavar="COUNT",
        help="Upload at most COUNT lessons this run; run it again for the next ones, which go "
        f"to the same course. 0 means no limit (default: upload under [limits] in "
        f"{CONFIG_FILENAME}, else no limit)",
    )
    parser.add_argument(
        "--request-mb",
        type=float,
        metavar="MB",
        help="Largest request to send, in megabytes; lessons are grouped into requests up to "
        f"this size (default: upload_request_mb under [limits] in {CONFIG_FILENAME}, "
        f"else {DEFAULT_REQUEST_MB})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help=f"Where to look for a folder given by name (default: {CONFIG_FILENAME} setting)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be uploaded without sending anything",
    )
    return parser


def upload_command(argv: list[str]) -> int:
    """Run the upload command."""
    args = build_upload_parser().parse_args(argv)
    try:
        if args.course and args.title:
            raise WorkflowError("--title names a new course; it can't be used with --course")
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        folder = args.folder.expanduser()
        if not folder.is_dir():
            folder = (args.output_dir or settings.output_dir).expanduser() / args.folder
        if not folder.is_dir():
            raise WorkflowError(f"Folder not found: {args.folder}")
        limit = args.limit if args.limit is not None else settings.upload_limit
        megabytes = args.request_mb if args.request_mb is not None else settings.upload_request_mb
        course = None
        if args.course is not None:
            if args.course.strip().isdigit():
                course = int(args.course)
            else:  # a title: look the number up
                language = folder_language(folder.resolve(), args.language)
                course = resolve_course(
                    args.course, find_api_key(settings.lingq_api_key), language
                )
                print(f"Course {args.course!r} is number {course}")
        plan, record = make_plan(
            folder.resolve(),
            language=args.language,
            course=course,
            title=args.title,
            limit=limit if limit and limit > 0 else None,
            request_bytes=int((megabytes or DEFAULT_REQUEST_MB) * MIB),
        )
        count = sum(len(batch) for batch in plan.batches)
        target = (
            f"course {plan.course_id}" if plan.course_id else f"a new course, {plan.course_title!r}"
        )
        print(f"{folder.name}: {count} lessons to upload to {target} ({plan.language})")
        if plan.already_uploaded:
            print(f"  {plan.already_uploaded} already uploaded, skipped")
        if plan.remaining:
            print(f"  {plan.remaining} more left for the next run (limit)")
        for note in plan.skipped:
            print(f"  Note: {note}")
        links = pending_links(plan, record, plan.course_id)
        if links:
            print(f"  YouTube links to add to {len(links)} lessons")
        missing = [
            lesson.title
            for batch in plan.batches
            for _, lesson in batch
            if lesson.title not in plan.links
        ]
        if missing:
            print(f"  No YouTube link found for {len(missing)} of the lessons to upload")
        if args.dry_run:
            for number, batch in enumerate(plan.batches, 1):
                total = sum(lesson.size for _, lesson in batch) / MIB
                print(f"  Request {number}: {len(batch)} lessons, {total:.0f} MB")
                for position, lesson in batch:
                    print(f"    {position:>3}. {lesson.title}  ({lesson.size / MIB:.1f} MB)")
            print("Dry run: nothing was sent.")
            return 0
        if not count and not links:
            print("Nothing to upload.")
            return 0
        key = find_api_key(settings.lingq_api_key)
        status = run_upload(folder.resolve(), plan, record, key)
        print("Finished." if not status else "Finished, but some lessons were not uploaded.")
        return status
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130


def courses_command(argv: list[str]) -> int:
    """List your LingQ courses with their numbers."""
    command = os.environ.get("LINGQ_VIDEOS_COMMAND", "python3 -m lingq_videos")
    parser = argparse.ArgumentParser(
        prog=f"{command} courses",
        description="List your LingQ courses and their numbers, for the upload command's "
        "--course. The API key comes from LINGQ_API_KEY or [lingq] in config.ini.",
    )
    parser.add_argument("search", nargs="?", help="Only courses whose title contains this")
    parser.add_argument(
        "--language",
        "-l",
        type=_language_argument,
        metavar="CODE",
        help=f"LingQ language code (default: the language setting in {CONFIG_FILENAME})",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        language = args.language or settings.language
        if not language:
            raise WorkflowError(
                f"No language set. Pass --language es, or set 'language' in {CONFIG_FILENAME}."
            )
        language = lingq_language(language)
        courses = list_courses(find_api_key(settings.lingq_api_key), language, args.search)
        for course_id, title in courses:
            print(f"{course_id}  {title}")
        found = "No" if not courses else str(len(courses))
        print(f"{found} {language} course{'' if len(courses) == 1 else 's'} found.")
        return 0
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def main(argv: list[str] | None = None) -> int:
    """Run the command line: a playlist or file of video URLs, or the upload or courses command."""
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "upload":
        return upload_command(argv[1:])
    if argv and argv[0] == "courses":
        return courses_command(argv[1:])
    args = build_parser().parse_args(argv)
    try:
        ensure_tools()
        if args.playlist and args.urls is not None:
            raise WorkflowError("Use either a URL-list file or --playlist/--pl, not both")
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        language = args.language or settings.language
        if not language:
            raise WorkflowError(
                "No language set. Add a line such as 'language = es' under [output] in "
                f"{CONFIG_FILENAME}, or pass --language es."
            )
        try:
            profile = resolve_profile(language, settings.languages)
        except ValueError as exc:
            raise WorkflowError(f"Cannot use the settings for {language}: {exc}") from exc
        layout = args.layout or (
            settings.playlist_layout if args.playlist else settings.urls_layout
        )
        limit = (
            args.limit
            if args.limit is not None
            else (settings.playlist_limit if args.playlist else settings.urls_limit)
        )
        limit = limit if limit and limit > 0 else None  # below 1 means no limit
        reverse = (
            args.reverse
            if args.reverse is not None
            else (settings.playlist_reverse if args.playlist else settings.urls_reverse)
        )
        if args.batch_name and (args.playlist or layout != "bulk"):
            raise WorkflowError("--batch-name only applies to a URL list with the bulk layout")
        # Read the inputs before creating anything, so a bad file fails cleanly.
        urls = [] if args.playlist else read_url_file(args.urls or PROJECT_DIR / "youtube_urls.txt")
        options = Options(
            language=language,
            profile=profile,
            cookies=[] if args.no_browser_cookies else ["--cookies-from-browser", args.browser],
            force=args.force,
            model=args.model
            or settings.models.get(language)
            or settings.models.get(profile.base)
            or settings.models.get("default"),
            macwhisper=args.macwhisper or settings.macwhisper,
            priority=settings.priority,
            transcript_format=settings.transcript_format,
            layout=layout,
            limit=limit,
            retry=args.retry,
            reverse=reverse,
        )
        if profile.base not in TESTED_LANGUAGES:
            print(
                f"Note: only {' and '.join(TESTED_LANGUAGES)} have been tested; "
                f"{language} is experimental. Check the first results before a long run."
            )
        if not profile.has_markers:
            print(f"Note: no remove_markers set in {CONFIG_FILENAME}; see config.example.ini.")
        base_dir = (args.output_dir or settings.output_dir).expanduser().resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        if args.playlist:
            return process_playlist(args.playlist, base_dir, options)
        auth = "disabled" if args.no_browser_cookies else f"browser: {args.browser}"
        print(f"Found {len(urls)} URLs | language={language} | folder={base_dir} | cookies={auth}")
        if layout == "bulk":
            return process_url_batch(urls, base_dir, options, args.batch_name)
        return process_url_list(urls, base_dir, options)
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130  # the usual exit status for Ctrl+C
