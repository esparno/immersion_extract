"""The `upload` and `courses` commands, which send a finished folder's lessons to LingQ."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .. import limits
from ..config_ini import CONFIG_FILENAME, PROJECT_DIR, load_settings
from ..errors import WorkflowError
from ..files import MIB
from ..lingq import api, course_target, models, planning, reading, upload
from ..lingq.api import find_api_key
from ..lingq.upload import Target
from .common import command_name, language_argument


def _prog(command: str) -> str:
    """The program name for --help: the launcher's name, if it was started by one."""
    return f"{command_name()} {command}"


def build_upload_parser() -> argparse.ArgumentParser:
    """Define the options of the upload command."""
    prog = _prog("upload")
    parser = argparse.ArgumentParser(
        prog=prog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Upload the audio/SRT pairs of a finished playlist or batch folder to LingQ\n"
        "as the lessons of a course, each with its YouTube video or source link. An episode\n"
        "that was split (see the split command) is sent as its parts. Lessons already in the\n"
        "course are skipped, so it is safe to run again.\n\n"
        "The API key comes from the LINGQ_API_KEY environment variable, or api_key under\n"
        f"[lingq] in {CONFIG_FILENAME}.",
        epilog=f"""examples:
  # see what would be sent, without sending anything
  {prog} 'My Playlist__PLAYLIST_ID' --dry-run

  # upload to a course named like the folder (made if you don't have one)
  {prog} 'My Playlist__PLAYLIST_ID'

  # add the next 10 lessons to a course you already have
  {prog} 'My Playlist__PLAYLIST_ID' --course-id 123456 -n 10

Find a course's number with: {command_name()} courses""",
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="The folder of a playlist or batch run, or its name in the output folder",
    )
    parser.add_argument(
        "--course-name",
        help="The course to upload to, by name: added to if you have one with exactly this "
        "name, made if not (default: the folder's name, shortened to fit)",
    )
    parser.add_argument(
        "--course-id",
        type=int,
        metavar="ID",
        help="The course to upload to, by number (the courses command lists them)",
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
        f"else {limits.DEFAULT_REQUEST_MB})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help=f"Where to look for a folder given by name (default: {CONFIG_FILENAME} setting)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be uploaded without sending anything (with an API key, the "
        "course is checked so lessons already in it are shown as skipped)",
    )
    return parser


def find_folder(name: Path, output_dir: Path) -> Path:
    """The folder to upload: the path as given, else a folder of that name in the output folder."""
    folder = name.expanduser()
    if not folder.is_dir():
        folder = output_dir.expanduser() / name
    if not folder.is_dir():
        raise WorkflowError(f"Folder not found: {name}")
    return folder.resolve()


def _print_requests(plan: models.UploadPlan) -> None:
    """Print what a dry run would send, request by request."""
    for title, why in plan.skipped:
        print(f"  Skipped ({why}): {title}")
    if plan.left_for_later:
        print(f"  {plan.left_for_later} more would be left for the next run (limit)")
    for number, request in enumerate(plan.requests, 1):
        total = sum(lesson.size for lesson in request) / MIB
        print(f"  Request {number}: {len(request)} lessons, {total:.0f} MB")
        for lesson in request:
            print(f"    {lesson.title}  ({lesson.size / MIB:.1f} MB)")
    lessons = [lesson for request in plan.requests for lesson in request]
    missing = [lesson for lesson in lessons if not (lesson.link or lesson.source_url)]
    if missing:
        print(f"  No source link found for {len(missing)} of these lessons")


def upload_command(argv: list[str]) -> int:
    """Run the upload command; return the exit status."""
    args = build_upload_parser().parse_args(argv)
    try:
        if args.course_name and args.course_id is not None:
            raise WorkflowError("Use either --course-name or --course-id, not both")
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        folder = find_folder(args.folder, args.output_dir or settings.output_dir)
        lessons, notes = reading.find_lessons(folder)
        language = course_target.folder_language(folder, args.language)
        limit = args.limit if args.limit is not None else settings.upload_limit
        limit = limit if limit and limit > 0 else None  # 0 or less means no limit
        megabytes = args.request_mb if args.request_mb is not None else settings.upload_request_mb
        request_bytes = int((megabytes or limits.DEFAULT_REQUEST_MB) * MIB)
        name = args.course_name or course_target.default_course_title(folder)
        # A dry run with no key can still list what is in the folder, without checking the course.
        if args.dry_run and not os.environ.get(api.API_KEY_VARIABLE) and not settings.lingq_api_key:
            key, target = "", Target(language, None, course_target.course_title(name))
            print(f"{folder.name}: {len(lessons)} lessons (no API key: the course isn't checked)")
        else:
            key = find_api_key(settings.lingq_api_key)
            target = course_target.resolve_target(
                key, language, course_id=args.course_id, course_name=name
            )
            print(f"{folder.name} — {target.describe()}")
        for note in notes:
            print(f"  Note: {note}")
        if args.dry_run:
            in_course = (
                api.list_course_lessons(key, language, target.course_id)
                if target.course_id is not None
                else []
            )
            _print_requests(planning.make_plan(lessons, in_course, request_bytes, limit))
            print("Dry run: nothing was sent.")
            return 0
        result = upload.run_upload(key, target, lessons, request_bytes=request_bytes, limit=limit)
        upload.print_summary(result, target)
        return 1 if result.has_problems else 0
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.", file=sys.stderr)
        return 130


def build_courses_parser() -> argparse.ArgumentParser:
    """Define the options of the courses command."""
    prog = _prog("courses")
    parser = argparse.ArgumentParser(
        prog=prog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="List your LingQ courses and their numbers, for the --course-id option.\n\n"
        f"The API key comes from the LINGQ_API_KEY environment variable, or api_key under "
        f"[lingq] in {CONFIG_FILENAME}.",
        epilog=f"""examples:
  # all your courses in the default language
  {prog}

  # the Spanish courses with "spanish" in the title
  {prog} spanish -l es""",
    )
    parser.add_argument("search", nargs="?", help="Only courses whose title contains this")
    parser.add_argument(
        "--language",
        "-l",
        type=language_argument,
        metavar="CODE",
        help=f"LingQ language code (default: the language setting in {CONFIG_FILENAME})",
    )
    return parser


def courses_command(argv: list[str]) -> int:
    """Run the courses command, which lists your LingQ courses with their numbers."""
    args = build_courses_parser().parse_args(argv)
    try:
        settings = load_settings(PROJECT_DIR / CONFIG_FILENAME)
        language = args.language or settings.language
        if not language:
            raise WorkflowError(
                f"No language set. Pass --language es, or set 'language' in {CONFIG_FILENAME}."
            )
        language = course_target.lingq_language(language)
        courses = api.list_courses(find_api_key(settings.lingq_api_key), language)
        if args.search:
            courses = [c for c in courses if args.search.casefold() in c[1].casefold()]
        for course_id, title in courses:
            print(f"{course_id}  {title}")
        found = str(len(courses)) if courses else "No"
        print(f"{found} {language} course{'' if len(courses) == 1 else 's'} found.")
        return 0
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
