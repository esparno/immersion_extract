"""What the download command accepts: its options and their help text."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..config_ini import (
    CONFIG_FILENAME,
    DEFAULT_MACWHISPER,
    DEFAULT_OUTPUT_DIR,
    EPISODE_LISTS,
    LAYOUTS,
    MACWHISPER_MODES,
)
from .common import command_name, language_argument, priority_argument
from .urls import URLS_FILE


def build_parser() -> argparse.ArgumentParser:
    """Define the command-line options."""
    prog = command_name()
    parser = argparse.ArgumentParser(
        prog=prog,
        usage=f"""{prog} [options] [URL_FILE]
       {prog} --playlist PLAYLIST_URL [options]
       {prog} split FOLDER [options]
       {prog} upload FOLDER [options]
       {prog} courses [TEXT] [options]""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="YouTube and podcasts → audio + timed SRT for LingQ "
        "(audio only, no video download).\n"
        "Each episode becomes an audio file and an SRT (from the captions or transcript the\n"
        "source has, or transcribed with MacWhisper) that can be imported into LingQ, or\n"
        "uploaded to a LingQ course for you.",
        epilog=f"""commands (add --help after any of them for its options):
  {prog} split FOLDER       split episodes that are too big for LingQ into parts
  {prog} upload FOLDER      send a finished playlist or batch folder to a LingQ course
  {prog} courses [TEXT]     list your LingQ courses and their numbers

examples:
  # a whole playlist, with Spanish transcripts
  {prog} --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --language es

  # the same, then upload it to a LingQ course named like the playlist
  {prog} --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --upload

  # the same, but split the episodes LingQ would refuse for their size or length, then upload
  {prog} --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --split --upload

  # a podcast show, from its Apple Podcasts link or its feed address
  {prog} --playlist 'https://podcasts.apple.com/us/podcast/radio-ambulante/id527614348' -l es

  # the episodes listed in a text file (YouTube, Apple Podcasts and audio links), one folder each
  {prog} my_urls.txt --layout episode

Defaults come from {CONFIG_FILENAME} (see config.example.ini); an option given here
overrides it for one run. The LingQ API key comes from the LINGQ_API_KEY environment
variable, or api_key under [lingq] in {CONFIG_FILENAME}.""",
    )
    what = parser.add_argument_group("what to process")
    what.add_argument(
        "urls",
        nargs="?",
        type=Path,
        default=None,
        help=f"A text file with one episode link per line: YouTube videos, Apple Podcasts "
        "episodes or links to audio files (any other address), mixed if you like; a link to "
        "audio can be followed by ' | A title' to name it "
        f"(default: {URLS_FILE} beside this script). Not used with --playlist",
    )
    what.add_argument(
        "--playlist",
        "--pl",
        metavar="SHOW_URL",
        help="Process every episode of this show instead of a URL file: a YouTube playlist, "
        "an Apple Podcasts show link, or a podcast feed address (any other address is read "
        "as a feed)",
    )
    what.add_argument(
        "-n",
        "--limit",
        type=int,
        metavar="COUNT",
        help="Process at most COUNT new episodes this run, so the next run continues where this "
        "one stopped (episodes an earlier run finished are skipped and don't count; an episode "
        "that is left out does count). "
        f"0 means no limit (default: {CONFIG_FILENAME} setting, else no limit)",
    )
    what.add_argument(
        "--reverse",
        action=argparse.BooleanOptionalAction,
        help=f"Process the episodes last to first (--no-reverse turns off a {CONFIG_FILENAME} "
        "setting). With --limit, the limit then counts from the end of the list",
    )
    what.add_argument(
        "--episode-list",
        choices=EPISODE_LISTS,
        help="For an Apple Podcasts show: where the list of episodes comes from. auto uses "
        "whichever lists more (the feed if they tie), apple or rss always uses that one "
        f"(default: the episode_list setting in {CONFIG_FILENAME}, else auto)",
    )
    what.add_argument(
        "--retry",
        action="store_true",
        help="With --limit, don't skip episodes that failed or only partly worked earlier. "
        "Also looks again at episodes an earlier run left out",
    )
    what.add_argument(
        "--allow-short-audio",
        action="store_true",
        help="Don't leave out a podcast episode whose audio is much shorter than its feed "
        "says (use it when the feed's numbers are wrong)",
    )
    what.add_argument(
        "--rebuild",
        action="store_true",
        help="Process episodes an earlier run finished again, reusing the downloads and "
        "transcripts already saved, so changed settings such as priority or caption_variants "
        "apply to them. Without it, finished episodes are skipped",
    )
    transcription = parser.add_argument_group("language and transcription")
    transcription.add_argument(
        "--language",
        "-l",
        type=language_argument,
        metavar="CODE",
        help="Transcript language code, as YouTube names it: ko, es, fr, ja, pt-BR... "
        f"(default: the language setting in {CONFIG_FILENAME}). Only ko and es are tested; "
        "other languages are experimental.",
    )
    transcription.add_argument(
        "--macwhisper",
        choices=MACWHISPER_MODES,
        help="When to transcribe with MacWhisper: always = every episode; no_manual = unless "
        "it has manual captions (YouTube) or a transcript in its feed (podcasts); "
        "missing_any = unless it has both manual and automatic captions (YouTube only: "
        "podcasts use no_manual instead); never. "
        "Applies to every source in the run (default: the "
        f"source's setting in {CONFIG_FILENAME}, else the [transcription] setting, else "
        f"{DEFAULT_MACWHISPER})",
    )
    transcription.add_argument(
        "--priority",
        type=priority_argument,
        metavar="SOURCES",
        help="Which transcript becomes the SRT, as a comma-separated list in order of "
        "preference from manual, macwhisper and auto, such as manual,macwhisper. For a "
        "podcast, manual means a transcript published in its feed, and auto is ignored "
        "(default: the source's setting in "
        f"{CONFIG_FILENAME}, else the [import] setting)",
    )
    transcription.add_argument(
        "--any-language",
        action="store_true",
        help="Process videos, episodes and shows that seem to be in another language than "
        "--language, with a warning, instead of leaving them out",
    )
    transcription.add_argument("--model", help="Use this MacWhisper model ID for this run")
    transcription.add_argument(
        "--force",
        action="store_true",
        help="Re-run MacWhisper even if a saved transcript exists, process finished episodes "
        "again (like --rebuild), and allow switching a folder to a different language",
    )
    output = parser.add_argument_group("where the files go")
    output.add_argument(
        "--output-dir",
        type=Path,
        help=f"Folder the downloads go in (default: {CONFIG_FILENAME} setting, else "
        f"{DEFAULT_OUTPUT_DIR})",
    )
    output.add_argument(
        "--layout",
        choices=LAYOUTS,
        help="bulk: one folder of audio/SRT pairs, ready for LingQ's bulk import; episode: a "
        f"folder per episode (default: {CONFIG_FILENAME} setting, else bulk for playlists and "
        "episode for URL lists)",
    )
    output.add_argument(
        "--batch-name",
        help="Name for the folder of a URL-list run with the bulk layout "
        "(default: the first episode's title)",
    )
    youtube = parser.add_argument_group("YouTube access")
    auth = youtube.add_mutually_exclusive_group()
    auth.add_argument(
        "-b",
        "--browser",
        "--cookies-from-browser",
        dest="browser",
        choices=("chrome", "firefox", "safari", "brave", "edge"),
        default="chrome",
        help="Use the cookies of this browser, which YouTube may need to allow downloads "
        "(default: chrome; no flag needed)",
    )
    auth.add_argument(
        "--no-browser-cookies",
        action="store_true",
        help="Do not pass browser cookies (for public YouTube videos that work without login)",
    )
    splitting = parser.add_argument_group("split long episodes")
    splitting.add_argument(
        "--split",
        action=argparse.BooleanOptionalAction,
        help="Split episodes whose audio is over LingQ's size or length limit into parts after "
        f"downloading, or not (--no-split). Default: split_bulk or split_episode under [split] in "
        f"{CONFIG_FILENAME}, whichever matches the layout, else no. With upload on too, the "
        "parts are what gets uploaded",
    )
    lingq = parser.add_argument_group("upload to LingQ (needs a LingQ API key)")
    lingq.add_argument(
        "--upload",
        action=argparse.BooleanOptionalAction,
        help="Upload the episodes to LingQ after downloading, or not (--no-upload). "
        f"Default: upload_bulk or upload_episode under [lingq] in {CONFIG_FILENAME}, "
        "whichever matches the layout, else no",
    )
    lingq.add_argument(
        "--upload-all",
        action="store_true",
        help="Also upload episodes from earlier runs that are not in the course yet, before "
        "this run's downloads (implies --upload)",
    )
    lingq.add_argument(
        "--course-name",
        help="The course to upload to, by name: added to if you have one with exactly this "
        "name, made if not (default: the playlist or batch name; required for a URL list in "
        "the episode layout)",
    )
    lingq.add_argument(
        "--course-id",
        type=int,
        metavar="ID",
        help="The course to upload to, by number (the courses command lists them)",
    )
    return parser
