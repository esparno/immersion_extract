"""The command line."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .errors import WorkflowError
from .runs import process_playlist, process_url_batch, process_url_list
from .languages import TESTED_LANGUAGES, resolve_profile
from .settings import (
    CONFIG_FILENAME,
    DEFAULT_MACWHISPER,
    DEFAULT_OUTPUT_DIR,
    LAYOUTS,
    MACWHISPER_MODES,
    PROJECT_DIR,
    Options,
    language_argument,
    load_settings,
)
from .lingq_api import find_api_key
from .settings import Settings, UploadChoices
from .tools import ensure_tools
from .upload_cli import courses_command, upload_command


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
        type=language_argument,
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
    parser.add_argument(
        "--upload",
        action=argparse.BooleanOptionalAction,
        help="Upload the episodes to LingQ after downloading, or not (--no-upload). "
        f"Default: upload_bulk or upload_episode under [lingq] in {CONFIG_FILENAME}, "
        "whichever matches the layout, else no. Needs a LingQ API key",
    )
    parser.add_argument(
        "--upload-all",
        action="store_true",
        help="Also upload episodes from earlier runs that are not in the course yet, before "
        "this run's downloads (implies --upload)",
    )
    parser.add_argument(
        "--course-name",
        help="The LingQ course to upload to, by name: added to if it exists, made if not "
        "(default: the playlist or batch name; required for a URL list in the episode layout)",
    )
    parser.add_argument(
        "--course-id",
        type=int,
        metavar="ID",
        help="The LingQ course to upload to, by number (see the courses command)",
    )
    return parser


def _upload_choices(
    args: argparse.Namespace, settings: Settings, layout: str, has_group: bool
) -> UploadChoices:
    """Decide whether this run uploads to LingQ, and check what uploading needs.

    has_group is True when the run has a folder with a name of its own to use as the
    course name: a playlist, or a URL list in the bulk layout.
    """
    if args.upload_all and args.upload is False:
        raise WorkflowError("--upload-all can't be used with --no-upload")
    if args.course_name and args.course_id is not None:
        raise WorkflowError("Use either --course-name or --course-id, not both")
    by_setting = settings.upload_bulk if layout == "bulk" else settings.upload_episode
    enabled = args.upload_all or (by_setting if args.upload is None else args.upload)
    key = None
    if enabled:
        if not has_group and not args.course_name and args.course_id is None:
            raise WorkflowError(
                "Uploading a URL list in the episode layout needs --course-name or "
                "--course-id. Or pass --no-upload to skip uploading."
            )
        try:
            key = find_api_key(settings.lingq_api_key)
        except WorkflowError as exc:
            raise WorkflowError(f"{exc} Or pass --no-upload to skip uploading.") from exc
    return UploadChoices(
        enabled=enabled,
        layout=layout,
        key=key,
        course_id=args.course_id,
        course_name=args.course_name,
        upload_all=args.upload_all,
        request_mb=settings.upload_request_mb,
        limit=settings.upload_limit,
    )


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


def main(argv: list[str] | None = None) -> int:
    """Run the command line: a download, or the upload or courses command (see upload_cli)."""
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
            upload=_upload_choices(
                args, settings, layout, has_group=bool(args.playlist) or layout == "bulk"
            ),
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
