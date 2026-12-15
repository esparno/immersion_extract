"""The `upload` and `courses` commands, which send a finished bulk folder to LingQ."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .errors import WorkflowError
from .lingq_api import find_api_key, list_courses, resolve_course
from .settings import CONFIG_FILENAME, PROJECT_DIR, Settings, language_argument, load_settings
from .upload import (
    DEFAULT_REQUEST_MB,
    MIB,
    Plan,
    folder_language,
    lingq_language,
    make_plan,
    pending_links,
    run_upload,
)


def _prog(command: str) -> str:
    """The program name for --help: the launcher's name, if it was started by one."""
    return f"{os.environ.get('LINGQ_VIDEOS_COMMAND', 'python3 -m lingq_videos')} {command}"


def build_upload_parser() -> argparse.ArgumentParser:
    """Define the options of the upload command."""
    parser = argparse.ArgumentParser(
        prog=_prog("upload"),
        description="Upload a bulk folder's MP3/SRT pairs to LingQ as the lessons of a course. "
        "The API key comes from the LINGQ_API_KEY environment variable, or api_key under "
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
        type=language_argument,
        metavar="CODE",
        help="LingQ language code (default: the language the folder was downloaded in)",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        metavar="COUNT",
        help="Upload at most COUNT lessons this run; run it again for the next ones, which go "
        "to the same course. 0 means no limit (default: upload under [limits] in "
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


def _find_folder(name: Path, output_dir: Path) -> Path:
    """The folder to upload: the path as given, else a folder of that name in the output folder."""
    folder = name.expanduser()
    if not folder.is_dir():
        folder = output_dir.expanduser() / name
    if not folder.is_dir():
        raise WorkflowError(f"Folder not found: {name}")
    return folder.resolve()


def _choose_course(args: argparse.Namespace, folder: Path, settings: Settings) -> int | None:
    """The course number from --course, which may be given as a number or as a title."""
    if args.course is None:
        return None
    if args.course.strip().isdigit():
        return int(args.course)
    language = folder_language(folder, args.language)
    course = resolve_course(args.course, find_api_key(settings.lingq_api_key), language)
    print(f"Course {args.course!r} is number {course}")
    return course


def _describe_plan(plan: Plan, record: dict, folder: Path) -> list[str]:
    """Print what the plan will do; return the titles that will be given a YouTube link."""
    count = sum(len(request) for request in plan.requests)
    target = (
        f"course {plan.course_id}" if plan.course_id else f"a new course, {plan.course_title!r}"
    )
    print(f"{folder.name}: {count} lessons to upload to {target} ({plan.language})")
    if plan.already_sent:
        print(f"  {plan.already_sent} already uploaded, skipped")
    if plan.left_for_later:
        print(f"  {plan.left_for_later} more left for the next run (limit)")
    for note in plan.notes:
        print(f"  Note: {note}")
    linking = pending_links(plan, record, plan.course_id)
    if linking:
        print(f"  YouTube links to add to {len(linking)} lessons")
    unlinked = [
        lesson
        for request in plan.requests
        for _, lesson in request
        if lesson.title not in plan.links
    ]
    if unlinked:
        print(f"  No YouTube link found for {len(unlinked)} of the lessons to upload")
    return linking


def _print_requests(plan: Plan) -> None:
    """Print each request of a plan with its lessons, for a dry run."""
    for number, request in enumerate(plan.requests, 1):
        total = sum(lesson.size for _, lesson in request) / MIB
        print(f"  Request {number}: {len(request)} lessons, {total:.0f} MB")
        for position, lesson in request:
            print(f"    {position:>3}. {lesson.title}  ({lesson.size / MIB:.1f} MB)")


def upload_command(argv: list[str]) -> int:
    """Run the upload command; return the exit status."""
    args = build_upload_parser().parse_args(argv)
    try:
        if args.course and args.title:
            raise WorkflowError("--title names a new course; it can't be used with --course")
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        folder = _find_folder(args.folder, args.output_dir or settings.output_dir)
        limit = args.limit if args.limit is not None else settings.upload_limit
        megabytes = args.request_mb if args.request_mb is not None else settings.upload_request_mb
        plan, record = make_plan(
            folder,
            language=args.language,
            course=_choose_course(args, folder, settings),
            title=args.title,
            limit=limit if limit and limit > 0 else None,
            request_bytes=int((megabytes or DEFAULT_REQUEST_MB) * MIB),
        )
        linking = _describe_plan(plan, record, folder)
        if args.dry_run:
            _print_requests(plan)
            print("Dry run: nothing was sent.")
            return 0
        if not plan.requests and not linking:
            print("Nothing to upload.")
            return 0
        status = run_upload(folder, plan, record, find_api_key(settings.lingq_api_key))
        print("Finished." if not status else "Finished, but some lessons were not uploaded.")
        return status
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130


def courses_command(argv: list[str]) -> int:
    """Run the courses command, which lists your LingQ courses with their numbers."""
    parser = argparse.ArgumentParser(
        prog=_prog("courses"),
        description="List your LingQ courses and their numbers, for the upload command's "
        "--course. The API key comes from LINGQ_API_KEY or [lingq] in config.ini.",
    )
    parser.add_argument("search", nargs="?", help="Only courses whose title contains this")
    parser.add_argument(
        "--language",
        "-l",
        type=language_argument,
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
        found = str(len(courses)) if courses else "No"
        print(f"{found} {language} course{'' if len(courses) == 1 else 's'} found.")
        return 0
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
