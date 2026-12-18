#!/usr/bin/env python3
"""Stand-in for yt-dlp, ffmpeg, ffprobe and MacWhisper (mw) in end-to-end tests.

The tests install a copy of this file under each tool's name, and the script picks
its behavior from the name it was called by. Every call is appended to
FAKE_TOOL_LOG so tests can check what was run.

Environment switches for simulating failures:
    FAKE_MANUAL_FAIL               manual caption downloads fail
    FAKE_CAPTION_FAIL              downloads of the caption track with this code fail
    FAKE_MW_FAIL_IF_PATH_CONTAINS  transcription fails for matching audio paths
    FAKE_HANG                      video details take 30 seconds, for testing Ctrl+C
    FAKE_INFO                      JSON of details that replace or add to a video's metadata
    FAKE_LONG_TITLES               videos have long titles of the form "Series. Episode"
    FAKE_METADATA_FAIL             video details fail for links containing this text
    FAKE_AUDIO_FAIL                audio downloads fail for links containing this text
    FAKE_MW_LONG                   MacWhisper returns one overlong segment
    FAKE_MW_NO_PRO                 JSON export is refused, as without MacWhisper Pro
    FAKE_AUDIO_TITLE               the title tag every audio file has
"""

import json
import os
import pathlib
import sys
import time

VIDEO_KINDS = ("both", "manual", "auto", "missing")  # which captions a video has
VIDEO_TITLE = "Mi Historia / 오늘의 이야기"
SERIES = "Podcast de Historia y Cultura de México y el Mundo: Temporada uno"
LONG_TITLES = {
    "both": f"{SERIES}. La conquista de Tenochtitlan",
    "auto": f"{SERIES}. El virreinato de la Nueva España",
    "missing": f"{SERIES}. La independencia y sus héroes",
}


def title_of(kind):
    """A video's title: long and different for each when asked, otherwise the same for all."""
    return LONG_TITLES[kind] if os.environ.get("FAKE_LONG_TITLES") else VIDEO_TITLE


PLAYLIST = {
    "_type": "playlist",
    "id": "PLTEST123",
    "title": "Korean conversations / 일상",
    "entries": [{"id": kind, "title": title_of(kind)} for kind in ("both", "auto", "missing")],
}
LONG_SEGMENTS = [{"start": 0, "end": 13000, "text": "Una frase muy larga."}]
MACWHISPER_SEGMENTS = [
    {"start": 0, "end": 2200, "text": "Um... I mean, I... I think so.", "speaker": "Speaker 1"},
    {"start": 2300, "end": 4600, "text": "Yes, yes.", "speaker": "Speaker 2"},
]


def srt_time(ms):
    """Format milliseconds as an SRT timestamp, for clips under an hour."""
    seconds, milli = divmod(ms, 1000)
    return f"00:{seconds // 60:02}:{seconds % 60:02},{milli:03}"


def value_after(args, flag):
    """Return the argument that follows a command-line flag."""
    return args[args.index(flag) + 1]


def apple_episode(url):
    """yt-dlp's JSON for an Apple Podcasts episode link; a test says where its audio is."""
    return {
        "id": int(url.split("i=")[1].split("&")[0]),
        "title": os.environ.get("FAKE_APPLE_TITLE", "Episodio de Apple"),
        "ext": "mp3",
        "duration": 5,
        "series": "Mi Podcast",
        "url": os.environ["FAKE_APPLE_AUDIO"],
        "webpage_url": url,
    }


def video_metadata(url):
    """Build yt-dlp's JSON for a fake video, based on the ID in its URL."""
    kind = next((k for k in VIDEO_KINDS if f"v={k}" in url), "missing")
    vtt = [{"ext": "vtt"}]
    info = {
        "id": kind,
        "title": title_of(kind),
        "webpage_url": url,
        "subtitles": {"ko": vtt, "es-419": vtt} if kind in ("both", "manual") else {},
        "automatic_captions": {"ko": vtt, "es": vtt} if kind in ("both", "auto") else {},
    }
    # A test can replace or add any of the video's details, such as its caption tracks.
    return info | json.loads(os.environ.get("FAKE_INFO", "{}"))


def download_captions(args):
    """Write a small caption file, as yt-dlp would."""
    is_auto = "--write-auto-subs" in args
    # Each download must explicitly disable the other caption type.
    if ("--no-write-subs" if is_auto else "--no-write-auto-subs") not in args:
        sys.exit(9)
    if not is_auto and os.environ.get("FAKE_MANUAL_FAIL"):
        sys.exit(90)
    if os.environ.get("FAKE_CAPTION_FAIL") == value_after(args, "--sub-langs"):
        sys.exit(91)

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
    failing = os.environ.get("FAKE_AUDIO_FAIL")
    if failing and failing in args[-1]:
        print("ERROR: Requested format is not available", file=sys.stderr)
        sys.exit(1)
    """Write a placeholder MP3 after checking the requested options."""
    if "--audio-format" not in args or value_after(args, "--audio-format") != "mp3":
        sys.exit(15)
    wanted = "bestaudio[format_note*=original]/bestaudio/best"
    if "-f" not in args or value_after(args, "-f") != wanted:
        sys.exit(16)
    path = value_after(args, "--output").replace("%(ext)s", "mp3")
    pathlib.Path(path).write_bytes(b"FAKE MP3")


def yt_dlp(args):
    """Act as yt-dlp for metadata, caption and audio requests."""
    failing = os.environ.get("FAKE_METADATA_FAIL")
    if "-J" in args and "--flat-playlist" not in args and failing and failing in args[-1]:
        print("ERROR: Video unavailable", file=sys.stderr)
        sys.exit(1)
    if os.environ.get("FAKE_HANG") and "-J" in args:
        time.sleep(30)
    if "-J" in args and "podcasts.apple.com" in args[-1]:
        print(json.dumps(apple_episode(args[-1])))
    elif "-J" in args:
        is_playlist = "--flat-playlist" in args and "list=" in args[-1]
        print(json.dumps(PLAYLIST if is_playlist else video_metadata(args[-1])))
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
    segments = LONG_SEGMENTS if os.environ.get("FAKE_MW_LONG") else MACWHISPER_SEGMENTS
    if value_after(args, "--format") == "json":
        content = json.dumps({"segments": segments})
    else:
        blocks = [
            f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}"
            for i, s in enumerate(segments, 1)
        ]
        content = "\n\n".join(blocks) + "\n"
    pathlib.Path(value_after(args, "--output")).write_text(content, encoding="utf-8")


def ffmpeg(args):
    """Act as ffmpeg: a cut (-ss) is as big as its share of the source's 4.8 seconds."""
    target = pathlib.Path(args[-1])
    if "-ss" not in args:
        target.write_bytes(b"FAKE MP3")
        return
    source = pathlib.Path(value_after(args, "-i")).read_bytes()
    start = float(value_after(args, "-ss"))
    length = float(value_after(args, "-t")) if "-t" in args else 4.8 - start
    target.write_bytes(source[: max(1, round(len(source) * length / 4.8))])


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
        if "format_tags=title" in args:
            print(os.environ.get("FAKE_AUDIO_TITLE", ""))  # the tag of the file, if a test sets one
        else:
            print("4.8")
    elif name == "ffmpeg":
        ffmpeg(args)
    else:
        print(f"UNKNOWN TOOL {name}", file=sys.stderr)
        sys.exit(4)


if __name__ == "__main__":
    main()
