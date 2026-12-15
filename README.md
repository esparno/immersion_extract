# LingQ Video Automation

Prepare YouTube videos and entire playlists for language study in [LingQ](https://www.lingq.com/) using [yt-dlp](https://github.com/yt-dlp/yt-dlp), FFmpeg and MacWhisper on macOS.

The workflow downloads audio, retrieves available YouTube captions, generates an independent MacWhisper transcript, and produces timed SRT files and plain-text backups. It is intended for learners who want to study native-language videos, podcasts and other long-form content without manually preparing each lesson.

Currently supports **Korean (`ko`) and Spanish (`es`)**. This is an independent tool; it is not affiliated with LingQ, YouTube or MacWhisper.

## Features

- Process a complete YouTube playlist or a text file containing individual video URLs.
- Save MP3 audio, without retaining video files as part of the download workflow.
- Retrieve manual and automatically generated YouTube captions separately when available in the selected language.
- Generate a third, independent transcript with MacWhisper and speaker detection, even when YouTube captions exist. Reuse cached transcription data on subsequent runs.
- Regroup short MacWhisper segments into readable timed subtitles without paraphrasing the recognized speech.
- Prepare matching MP3/SRT pairs for bulk LingQ import in playlist mode.
- Preserve source captions, original MacWhisper JSON, fine-grained timing, plain-text backups and processing reports.
- Reuse existing downloads and continue processing other videos when an episode fails.

## Requirements

| Dependency | Purpose |
| --- | --- |
| macOS and zsh | Platform and shell launcher |
| Python 3.10+ | Main script; standard library only, no pip requirements for this project |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube metadata, audio and captions |
| [FFmpeg](https://ffmpeg.org/) (`ffmpeg` and `ffprobe`) | Audio/subtitle conversion and audio duration checks |
| [Deno](https://deno.com/) and `yt-dlp-ejs` | YouTube JavaScript challenge support in current yt-dlp releases |
| [MacWhisper](https://macwhisper.com/) Pro with CLI (`mw`) | Local speech recognition and speaker detection |
| Downloaded MacWhisper model | Transcription in the selected language |
| Supported browser (optional) | YouTube authentication; Chrome is the default |

Python 3.10+ is the recommended baseline for this repository; a formal version/platform compatibility matrix has not been established. Windows and Linux are not supported by the current MacWhisper workflow.

## Installation

### 1. Get the project

Clone the repository using its GitHub clone URL, or download and extract the project. Open Terminal in the directory containing `run_lingq_videos.sh` and `lingq_videos.py`.

```bash
chmod +x run_lingq_videos.sh
```

The examples below assume you are in that directory. The launcher can also be invoked by its relative or absolute path from another directory.

### 2. Install command-line tools

If you use [Homebrew](https://brew.sh/):

```bash
brew install python yt-dlp ffmpeg deno
```

If you install yt-dlp through another package manager, ensure the JavaScript challenge solver (`yt-dlp-ejs`) is also installed and available to that installation. See the [official yt-dlp EJS setup guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Deno is detected automatically by current yt-dlp releases when available on `PATH`.

### 3. Set up MacWhisper

1. Install MacWhisper Pro.
2. Install its command-line tool (in the app, see **Settings → Advanced → Command-Line Tool**; the location may vary by version).
3. Download the model(s) you intend to use and complete any macOS permissions prompts.

The following are the model IDs configured by the script, not general recommendations for every MacWhisper version:

| Language | CLI option | Default MacWhisper model ID |
| --- | --- | --- |
| Korean (default) | `--language ko` | `qwen3-asr:qwen3-asr-1.7b` |
| Spanish | `--language es` | `parakeet-pro:nvidia_parakeet-v3` |

If your installation uses different model IDs, supply `--model MODEL_ID`. The selected model must support the requested language and the speaker detection option used by the script.

### 4. Verify your installation

```bash
python3 --version
yt-dlp --version
ffmpeg -version
ffprobe -version
deno --version
mw version
./run_lingq_videos.sh --help
```

All required executables must be on your `PATH`. Before starting a large playlist, test the workflow with a single video and verify one import in LingQ.

## Usage

### Process an entire YouTube playlist

```bash
./run_lingq_videos.sh --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --language es
```

Short aliases are also supported:

```bash
./run_lingq_videos.sh --pl 'https://www.youtube.com/playlist?list=PLAYLIST_ID' -l ko
```

Replace `PLAYLIST_ID` with a real playlist ID. The script processes accessible, unique video IDs in playlist order. Invalid or unavailable entries may be skipped or reported as failed. Completed episodes are retained if others fail.

### Process individual videos

Create a local `youtube_urls.txt` beside `lingq_videos.py` with one YouTube video URL per line. This file is intentionally ignored by Git.

```text
# Replace these placeholders with real video IDs.
https://www.youtube.com/watch?v=VIDEO_ID_1
https://www.youtube.com/watch?v=VIDEO_ID_2
```

Blank lines and lines beginning with `#` are ignored. Duplicate URL strings are skipped. A video URL containing `&list=...` still processes just that video in URL-list mode.

```bash
# Korean (default)
./run_lingq_videos.sh

# Spanish
./run_lingq_videos.sh --language es

# Use a different URL-list file
./run_lingq_videos.sh ~/Documents/my_video_urls.txt -l es
```

Playlist mode and a positional URL-list file are mutually exclusive. Quote URLs to prevent the shell from interpreting `?` or `&`. Use plain URLs, not Markdown link syntax.

### Command-line options

| Option | Description | Default |
| --- | --- | --- |
| `urls` (positional) | Path to a file of individual video URLs | `youtube_urls.txt` beside the Python script |
| `--playlist URL`, `--pl URL` | Process a YouTube playlist instead of a URL list | None |
| `--language {ko,es}`, `-l {ko,es}` | Transcript language | `ko` |
| `--output-dir PATH` | Destination directory | `~/Lingq_Videos` |
| `--model MODEL_ID` | Override the MacWhisper model | Language-specific model above |
| `--browser NAME`, `-b NAME`, `--cookies-from-browser NAME` | Browser from which yt-dlp reads cookies | `chrome` |
| `--no-browser-cookies` | Disable browser cookie extraction | Off |
| `--force` | Re-run MacWhisper instead of reusing cached JSON | Off |
| `--help`, `-h` | Show help and exit | — |

Supported browsers: `chrome`, `firefox`, `safari`, `brave`, `edge`. The browser selection and `--no-browser-cookies` options are mutually exclusive.

```bash
# Use another browser
./run_lingq_videos.sh -l es -b safari

# Use a public video list without browser cookies
./run_lingq_videos.sh -l es --no-browser-cookies

# Customize model and destination
./run_lingq_videos.sh -l es \
  --model parakeet-pro:nvidia_parakeet-v3 \
  --output-dir "$HOME/Documents/Lingq_Videos"

# Re-transcribe previously downloaded audio
./run_lingq_videos.sh -l es --force
```

### YouTube authentication

The script passes `--cookies-from-browser chrome` to yt-dlp by default for metadata, audio and subtitle requests. Use a browser profile that can access the videos; macOS may request keychain or cookie database permissions. The script does not export a cookie file. Browser login is not a guarantee that YouTube will permit a download.

The script also passes `--ignore-config`, so options in your global yt-dlp configuration do not automatically affect it. Never commit cookies, browser data, credentials or private URL lists to Git.

## Output and LingQ import

Output defaults to `~/Lingq_Videos`, outside the repository.

### Playlist mode

Files are organized by type rather than one folder per episode. Episode names use sanitized YouTube titles, with a video ID suffix when necessary to resolve collisions. A persistent index keeps filenames stable on reruns.

```text
Lingq_Videos/
└── Playlist Title__PLAYLIST_ID/
    ├── LingQ_Bulk_Import/
    │   ├── Episode One.mp3
    │   ├── Episode One.srt
    │   ├── Episode Two.mp3
    │   └── Episode Two.srt
    ├── MP3/
    ├── MacWhisper_LingQ_SRT/
    ├── MacWhisper_Original_JSON/
    ├── MacWhisper_Original_SRT/
    ├── YouTube_Manual_Original_SRT/
    ├── YouTube_Manual_LingQ_SRT/
    ├── YouTube_Auto_Original_SRT/
    ├── YouTube_Auto_LingQ_SRT/
    ├── Text_Backups/
    │   ├── MacWhisper/
    │   ├── YouTube_Manual/
    │   └── YouTube_Auto/
    ├── Reports/
    │   ├── Episode One.json
    │   ├── _playlist_config.json
    │   ├── _episode_filenames.json
    │   └── _playlist_report.json
    └── playlist_episodes.txt
```

**Use `LingQ_Bulk_Import/` for bulk import.** It contains matching MP3/SRT pairs, with identical basenames. For each successfully prepared pair, the transcript is selected in this order:

1. Usable human-created YouTube captions in the selected language.
2. Regrouped MacWhisper subtitles if manual captions are absent or fail processing.

YouTube automatic captions are archived independently, but never selected for the bulk folder. MacWhisper is still attempted even if manual captions are available; a cached JSON transcript can be reused. If neither preferred source is usable, the script does not create an import pair for that episode. Hard links are used where possible to avoid duplicating media storage; otherwise the files are copied.

To import:

1. Switch LingQ to the corresponding study language and select the desired course.
2. Open the bulk file import workflow and select matching MP3/SRT files from `LingQ_Bulk_Import/` (start with one pair).
3. Verify that audio is associated with the correct lesson, the subtitle text imports correctly, and playback is synchronized. If your LingQ interface does not pair files automatically, import the SRT and attach its matching MP3 manually.
4. Import the remaining pairs in manageable batches. `playlist_episodes.txt` records the episode titles and original video links if you want to attach the videos as well.

This tool prepares local files; it does not interact with the LingQ API or upload lessons automatically.

### Individual-video mode

Each video has its own folder, with a separate transcript subfolder for each language. A video with both caption sources available can produce:

```text
Lingq_Videos/
└── Video Title__VIDEO_ID/
    ├── audio.mp3
    ├── youtube_url.txt
    └── es/
        ├── LingQ_UPLOAD_YOUTUBE_MANUAL.srt
        ├── LingQ_BACKUP_YOUTUBE_MANUAL.txt
        ├── YouTube_MANUAL_RAW.srt
        ├── LingQ_UPLOAD_YOUTUBE_AUTO.srt
        ├── LingQ_BACKUP_YOUTUBE_AUTO.txt
        ├── YouTube_AUTO_RAW.srt
        ├── LingQ_UPLOAD_MACWHISPER.srt
        ├── LingQ_BACKUP_MACWHISPER.txt
        ├── MacWhisper_RAW.json
        ├── MacWhisper_ORIGINAL_SEGMENTS.srt
        └── PROCESSING_REPORT.json
```

The `youtube_url.txt` file contains the video's title and original URL. Korean output uses `ko/` rather than `es/`. All three sources remain independent; absent or failed sources may not have corresponding output files.

To import one video:

1. Choose one `LingQ_UPLOAD_*.srt` in the selected language folder.
2. In LingQ, import it as a subtitle file using **Import Lesson → Text Files & Ebooks**, or the equivalent file-import option in your version. Do not paste the raw SRT into a lesson text field.
3. Attach `audio.mp3` from the parent folder. Optionally use the title and original video URL from `youtube_url.txt`.
4. Check the lesson text, audio and timestamps. Avoid regenerating timestamps unless needed, since doing so may replace the imported timing.

The `LingQ_BACKUP_*.txt` files are plain-text alternatives without subtitle timing. LingQ's interface and import behavior may change, so verify a real import before processing a large batch.

## Transcript handling and quality checks

| Source | Handling |
| --- | --- |
| Manual YouTube captions | Download independently when available; preserve cue boundaries for retained spoken cues. |
| Automatic YouTube captions | Download independently; preserve for comparison, not used as the automatic bulk-import fallback. |
| MacWhisper | Attempt transcription with speaker detection; keep original JSON and a fine-grained SRT, plus regrouped SRT/TXT for study. |

Caption selection prefers the requested language and then matching regional variants (for example, `es-419` or `es-MX`). It does not translate the audio. Automatic caption tracks may contain translated or inaccurate content; inspect them before use.

MacWhisper grouping combines adjacent segments from the same speaker, preferring sentence endings, pauses and punctuation. It targets roughly five-second cues, with ordinary upper limits of eight seconds and 90 characters for Korean or 120 for Spanish. A short sentence tail can extend the duration limit by up to 1.5 seconds. A single overly long ASR segment is retained rather than divided using invented timestamps. Small timing glitches in MacWhisper output (up to two seconds out of order, or zero-length segments) are repaired without reordering any words; larger errors fail the transcript.

The script removes subtitle markup, obvious structural speaker labels and recognized standalone non-speech markers (such as `[music]`). It does not intentionally correct grammar, paraphrase, remove repeated spoken words or rewrite recognized speech. Speaker metadata is retained in the original MacWhisper JSON; the fine-grained SRT is reconstructed from the original segments with structural cleanup, not a byte-for-byte raw MacWhisper export.

The built-in checks validate cue timing, SRT round-trip consistency and SRT/TXT text equivalence. Reports can flag unusually large lessons (over an estimated 6,000 space-delimited words), unexpectedly early transcript endings or late starts, and MacWhisper cues exceeding grouping limits.

These checks validate output structure, **not transcription accuracy against the audio**. Speech recognition may omit or misrecognize words. Review important lessons manually.

## Rerunning and recovering from failures

- Rerun with the same input, language and destination to reuse existing nonempty MP3s, downloaded caption files and MacWhisper JSON. Metadata is still fetched from YouTube on reruns.
- Cached MacWhisper JSON is regrouped again without repeating speech recognition. Use `--force` to re-transcribe; it does not force audio or YouTube caption downloads.
- When changing MacWhisper models for an existing download, use `--force` to ensure the cached transcript is regenerated.
- Playlist output is language-specific. To process the same playlist in another language, choose a different `--output-dir`. The script records and checks the existing playlist language. Individual-video mode instead uses language subfolders.
- Episode-level errors do not stop the entire batch. The program returns a nonzero exit status when there are partial or failed episodes. Inspect `Reports/_playlist_report.json` (playlist mode) or `PROCESSING_REPORT.json` (individual videos).
- Older individual-video upload filenames are moved to `Previous_Version_Files/` when found. Existing legacy MP4s are left untouched.

## Troubleshooting

### `Requested format is not available`

YouTube changes can cause yt-dlp extraction to fail even when a video plays in the browser. First update your installed tools using the package manager that installed them. For Homebrew:

```bash
brew update
brew upgrade yt-dlp deno
```

Check that the JavaScript runtime and EJS solver are available; see the [yt-dlp EJS guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Test a failing video by itself, with diagnostics enabled:

```bash
yt-dlp --ignore-config --no-playlist --cookies-from-browser chrome \
  --verbose --list-formats 'https://www.youtube.com/watch?v=VIDEO_ID'
```

If audio formats are listed, test the metadata request used by the script:

```bash
yt-dlp --ignore-config --no-playlist --cookies-from-browser chrome \
  --verbose -J 'https://www.youtube.com/watch?v=VIDEO_ID' > /tmp/lingq_video_test.json
```

For a public video, repeat without `--cookies-from-browser chrome` to isolate authentication issues. If only the unauthenticated command works, try the script's `--no-browser-cookies` flag. The script suppresses some yt-dlp warnings, which is why running these diagnostic commands directly is useful.

### `Missing command` or MacWhisper fails

Confirm the dependencies in the installation section, especially `mw version`. Check the model ID, downloaded model, Pro access, speaker detection compatibility and CLI permissions. A missing or failing MacWhisper CLI is reported when transcription is attempted; the initial tool check only covers yt-dlp, ffmpeg and ffprobe.

### Missing manual or automatic captions

Not every video has captions in the requested language. Missing tracks are normal. If YouTube lists a track but the download fails, consult the episode report and rerun after resolving the underlying error. A usable MacWhisper transcript can still be selected for bulk import when manual captions are unavailable.

### Large playlists or interrupted runs

Stop with `Ctrl+C` if repeated errors occur. The current implementation processes episodes sequentially and has no playlist-size limit or automatic stop after repeated failures. Fix the issue, test one video and rerun the same playlist; existing successful artifacts can be reused.

## Development and tests

```text
.
├── lingq_videos.py          # Main workflow and CLI
├── run_lingq_videos.sh      # zsh launcher
├── tests/
│   ├── test_transcripts.py  # Caption selection, cleanup, grouping and QA
│   ├── test_single_video.py # URL-list mode, end to end
│   ├── test_playlist.py     # Playlist mode, end to end
│   ├── helpers.py           # Shared test setup
│   └── fake_tool.py         # Stand-in for yt-dlp, ffmpeg and mw
├── .github/workflows/       # Runs the tests on GitHub
├── README.md
├── LICENSE
└── .gitignore
```

`youtube_urls.txt` is a local input file, created as needed, and is not intended to be tracked.

Run the test suite from the project directory:

```bash
python3 -m unittest discover -s tests -v
```

Tests cover transcript parsing and grouping, source separation, Spanish and Korean handling, preservation of repetitions, manual-caption priority and fallback, output layout, caching, forced transcription and partial failures. External tools are simulated in the workflow tests. A passing suite does not establish compatibility with the live YouTube service, installed MacWhisper models or current LingQ import behavior; those require a local smoke test.

## Responsible use

Only download and process content you have permission to use. Respect copyright, platform terms and access restrictions. Keep downloaded media, transcripts and personal URL lists out of the repository. This project is licensed under the [MIT License](LICENSE).
