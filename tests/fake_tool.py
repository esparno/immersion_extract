#!/usr/bin/env python3
"""Stand-in for yt-dlp, ffmpeg, ffprobe and MacWhisper (mw) in end-to-end tests.

The tests install a copy of this file under each tool's name, and the script picks
its behavior from the name it was called by. Every call is appended to
FAKE_TOOL_LOG so tests can check what was run.

Environment switches for simulating failures:
    FAKE_MANUAL_FAIL               manual caption downloads fail
    FAKE_MW_FAIL_IF_PATH_CONTAINS  transcription fails for matching audio paths
    FAKE_MW_NO_PRO                 JSON export is refused, as without MacWhisper Pro
"""

import json
import os
import pathlib
import sys

VIDEO_KINDS = ("both", "manual", "auto", "missing")  # which captions a video has
VIDEO_TITLE = "Mi Historia / 오늘의 이야기"
PLAYLIST = {
    "_type": "playlist",
    "id": "PLTEST123",
    "title": "Korean conversations / 일상",
    "entries": [
        {"id": "both", "title": "Lesson one: Coffee"},
        {"id": "auto", "title": "Lesson two: Travel"},
        {"id": "missing", "title": "Lesson three: Office"},
    ],
}
MACWHISPER_SEGMENTS = [
    {"start": 0, "end": 2200, "text": "Um... I mean, I... I think so.", "speaker": "Speaker 1"},
    {"start": 2300, "end": 4600, "text": "Yes, yes.", "speaker": "Speaker 2"},
]


def value_after(args, flag):
    """Return the argument that follows a command-line flag."""
    return args[args.index(flag) + 1]


def video_metadata(url):
    """Build yt-dlp's JSON for a fake video, based on the ID in its URL."""
    kind = next((k for k in VIDEO_KINDS if f"v={k}" in url), "missing")
    vtt = [{"ext": "vtt"}]
    return {
        "id": f"abc{kind}",
        "title": VIDEO_TITLE,
        "webpage_url": url,
        "subtitles": {"ko": vtt, "es-419": vtt} if kind in ("both", "manual") else {},
        "automatic_captions": {"ko": vtt, "es": vtt} if kind in ("both", "auto") else {},
    }


def download_captions(args):
    """Write a small caption file, as yt-dlp would."""
    is_auto = "--write-auto-subs" in args
    # Each download must explicitly disable the other caption type.
    if ("--no-write-subs" if is_auto else "--no-write-auto-subs") not in args:
        sys.exit(9)
    if not is_auto and os.environ.get("FAKE_MANUAL_FAIL"):
        sys.exit(90)

    speech = "AUTOMATIC: Eh, eh, sigo..." if is_auto else "MANUAL: Hola, pues..."
    path = value_after(args, "--output").replace(
        "%(ext)s", value_after(args, "--sub-langs") + ".srt"
    )
    pathlib.Path(path).write_text(
        f"1\n00:00:01,000 --> 00:00:03,000\n{speech}\n\n"
        "2\n00:00:03,100 --> 00:00:04,400\nSí, sí.\n",
        encoding="utf-8",
    )


def download_audio(args):
    """Write a placeholder MP3 after checking the requested options."""
    if "--audio-format" not in args or value_after(args, "--audio-format") != "mp3":
        sys.exit(15)
    if "-f" not in args or value_after(args, "-f") != "bestaudio/best":
        sys.exit(16)
    path = value_after(args, "--output").replace("%(ext)s", "mp3")
    pathlib.Path(path).write_bytes(b"FAKE MP3")


def yt_dlp(args):
    """Act as yt-dlp for metadata, caption and audio requests."""
    if "-J" in args:
        print(json.dumps(PLAYLIST if "--flat-playlist" in args else video_metadata(args[-1])))
    elif "--skip-download" in args:
        download_captions(args)
    elif "--extract-audio" in args:
        download_audio(args)
    else:
        print("Unexpected yt-dlp video download!", file=sys.stderr)
        sys.exit(17)


def macwhisper(args):
    """Act as `mw transcribe`, or fail if a test asks for that."""
    if "transcribe" not in args:
        sys.exit(3)
    failing = os.environ.get("FAKE_MW_FAIL_IF_PATH_CONTAINS")
    if failing and failing in value_after(args, "transcribe"):
        print("Simulated MacWhisper failure", file=sys.stderr)
        sys.exit(99)
    if os.environ.get("FAKE_MW_NO_PRO") and value_after(args, "--format") == "json":
        print("Error: this format requires a MacWhisper Pro license.", file=sys.stderr)
        sys.exit(1)
    if value_after(args, "--format") == "json":
        content = json.dumps({"segments": MACWHISPER_SEGMENTS})
    else:
        first, second = (segment["text"] for segment in MACWHISPER_SEGMENTS)
        content = (
            f"1\n00:00:00,000 --> 00:00:02,200\n{first}\n\n"
            f"2\n00:00:02,300 --> 00:00:04,600\n{second}\n"
        )
    pathlib.Path(value_after(args, "--output")).write_text(content, encoding="utf-8")


def main():
    """Log the call, then behave like the tool named on the command line."""
    name = pathlib.Path(sys.argv[0]).name
    args = sys.argv[1:]
    log = os.environ.get("FAKE_TOOL_LOG")
    if log:
        with open(log, "a") as handle:
            handle.write(json.dumps([name, *args]) + "\n")

    if name == "yt-dlp":
        yt_dlp(args)
    elif name == "mw":
        macwhisper(args)
    elif name == "ffprobe":
        print("4.8")
    elif name == "ffmpeg":
        pathlib.Path(args[-1]).write_bytes(b"FAKE MP3")
    else:
        print(f"UNKNOWN TOOL {name}", file=sys.stderr)
        sys.exit(4)


if __name__ == "__main__":
    main()
