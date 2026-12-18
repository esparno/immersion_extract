"""The command line."""

from __future__ import annotations

from .command_line import build_parser

import argparse
import sys

from ..transcripts import macwhisper
from .. import sources
from ..errors import WorkflowError
from ..transcripts.languages import TESTED_LANGUAGES, resolve_profile
from ..lingq.api import find_api_key
from ..runs import process_playlist, process_url_batch
from ..url_runs import process_url_list
from ..config_ini import (
    CONFIG_FILENAME,
    PROJECT_DIR,
    Settings,
    SourceSettings,
    load_settings,
)
from ..run_options import Options, SplitChoices, UploadChoices, source_choices
from .split_cli import split_command
from ..limits import limit_bytes
from ..tools import ensure_tools
from .urls import default_urls_file, read_url_entries
from .upload_cli import courses_command, upload_command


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


def _split_choices(args: argparse.Namespace, settings: Settings, layout: str) -> SplitChoices:
    """Decide whether this run splits episodes that are too big for LingQ."""
    by_setting = settings.split_bulk if layout == "bulk" else settings.split_episode
    return SplitChoices(
        enabled=by_setting if args.split is None else args.split,
        max_bytes=limit_bytes(settings.max_audio_mb, "max_audio_mb"),
    )


def main(argv: list[str] | None = None) -> int:
    """Run the command line: a download, or the upload or courses command (see upload_cli)."""
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "split":
        return split_command(argv[1:])
    if argv and argv[0] == "upload":
        return upload_command(argv[1:])
    if argv and argv[0] == "courses":
        return courses_command(argv[1:])
    args = build_parser().parse_args(argv)
    try:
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
        entries = [] if args.playlist else read_url_entries(args.urls or default_urls_file())
        urls = [link for link, _ in entries]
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
            source_choices=source_choices(settings, args.macwhisper, args.priority),
            transcript_format=settings.transcript_format,
            layout=layout,
            limit=limit,
            retry=args.retry,
            rebuild=args.rebuild,
            any_language=args.any_language,
            allow_short_audio=args.allow_short_audio,
            episode_list=args.episode_list
            or settings.sources.get("podcast", SourceSettings()).episode_list
            or "auto",
            url_titles={link: title for link, title in entries if title},
            reverse=reverse,
            upload=_upload_choices(
                args, settings, layout, has_group=bool(args.playlist) or layout == "bulk"
            ),
            split=_split_choices(args, settings, layout),
        )
        links = urls or [args.playlist]
        ensure_tools(sources.tools_needed(links, options.split.enabled))
        kinds = {sources.source_for(link).name for link in links}
        macwhisper.check_installed(options.source_choices[kind].macwhisper for kind in kinds)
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
