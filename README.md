# Immersion Extract

Prepare YouTube videos, playlists and podcasts for language study in [LingQ](https://www.lingq.com/) using [yt-dlp](https://github.com/yt-dlp/yt-dlp), FFmpeg and MacWhisper on macOS.

It downloads an episode's audio (a YouTube video's, or a podcast episode's), collects the captions or transcript the source already has, transcribes the audio with MacWhisper, and produces timed SRT files to study from. It works with any language that MacWhisper can transcribe, and for YouTube any language it has captions for: you give the language's code, such as `ko`, `es`, `fr`, `ja` or `pt-BR`. **Korean and Spanish are tested; every other language is experimental** (see [Languages](docs/languages.md#languages)).

This is an independent tool; it is not affiliated with LingQ, YouTube or MacWhisper.

## Quick start

You need macOS and [MacWhisper](https://macwhisper.com/) (free or Pro) with its command-line tool (`mw`) and a downloaded model ([setup](#3-set-up-macwhisper)). Then, from the project folder:

```bash
brew install python yt-dlp ffmpeg deno
bash install.sh
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --language es
```

Import the audio and SRT pairs from `LingQ_Bulk_Import/`, inside the playlist's folder in `~/Lingq_Videos`, into LingQ.

## Features

- Process a YouTube playlist, a podcast show (Apple Podcasts or an RSS feed), or a list of episode links that can mix all of these.
- One audio file and one SRT per episode, with matching names: in one folder for bulk import, or a folder per episode.
- Use the captions or transcript a source already has, or transcribe with MacWhisper (free or Pro): choose when it runs, which transcript is preferred and the model for each language.
- Readable timed subtitles from MacWhisper's output, without paraphrasing the speech.
- Work through long lists in steps (`--limit`), keep what is downloaded so reruns don't repeat work, and carry on when an episode fails.
- Split episodes that are too big for LingQ into parts, and upload to a LingQ course (`--split`, `--upload`, or the `split` and `upload` commands).
- Set your defaults in a `config.ini` file.

## More documentation

- [Podcasts](docs/podcasts.md): shows, feeds, Apple Podcasts, and the episodes that are left out
- [Settings](docs/settings.md) and [languages](docs/languages.md): `config.ini`, per-source settings and per-language subtitle settings
- [Output and importing by hand](docs/output.md): the two folder layouts, file names and the manual import
- [Splitting long episodes](docs/splitting.md): the `split` command and `--split`
- [Uploading to LingQ](docs/uploading.md): the `upload` and `courses` commands and `--upload`
- [Transcripts and quality checks](docs/transcripts.md): how subtitles are made and checked
- [Rerunning and troubleshooting](docs/troubleshooting.md)
- [Development and tests](docs/development.md): how the code is organized, and running the tests

## Requirements

| Dependency | Purpose |
| --- | --- |
| macOS | Platform. The launcher script works in bash or zsh |
| Python 3.10+ | Main script; standard library only, no pip requirements for this project |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube videos and playlists, and Apple Podcasts episode links. Not needed for podcast shows or direct audio links |
| [FFmpeg](https://ffmpeg.org/) (`ffmpeg` and `ffprobe`) | `ffprobe` measures every episode's length. `ffmpeg` makes the audio of YouTube videos and splits long episodes. Both come in one package |
| [Deno](https://deno.com/) and `yt-dlp-ejs` | YouTube only: JavaScript challenge support in current yt-dlp releases |
| [MacWhisper](https://macwhisper.com/) with CLI (`mw`), free or Pro | Local speech recognition, for episodes with no captions or transcript of their own. Not needed with `macwhisper = never` |
| Downloaded MacWhisper model | Transcription in the selected language |
| Supported browser (optional) | YouTube authentication; Chrome is the default |

The run checks the tools it needs before it starts, and says which are missing. The `upload` and `courses` commands need none of them; `split` needs `ffmpeg` and `ffprobe`.

Windows and Linux are not supported by the current MacWhisper workflow.

## Installation

### 1. Install the command

Open Terminal in the project folder and run:

```bash
bash install.sh
```

This adds a command named `immersion-extract` that works from any folder. It is a link to this project, so changes you make to the code apply the next time you run it, with nothing to reinstall. If you move or delete the project folder, run `bash install.sh` again from its new location.

- The command goes in `~/.local/bin`. If that folder isn't on your `PATH`, the script tells you the line to add.
- `bash install.sh --dir FOLDER` puts the command in a different folder.
- **Tab completion (zsh and bash).** The script also links the completion file for the shell you use, so Tab completes the options, the `split`, `upload` and `courses` commands, and fixed choices such as `--layout`. Open a new terminal window after installing. For zsh it goes in oh-my-zsh's `custom/completions` or in `~/.zsh/completions` (the script says if `~/.zshrc` needs a line added); for bash it goes in `~/.local/share/bash-completion/completions` (on a Mac, `brew install bash-completion@2` makes bash load it). `bash install.sh --help` lists the options for other folders and shells.
- `bash install.sh --uninstall` removes the command and its tab completion (pass the same `--...-completions-dir` if you used one).

You can also skip this step and run `./run_immersion_extract.sh` from the project folder instead of `immersion-extract`.

### 2. Install command-line tools

If you use [Homebrew](https://brew.sh/):

```bash
brew install python yt-dlp ffmpeg deno
```

For podcasts only, `brew install python ffmpeg` is enough: no yt-dlp or Deno.

If you install yt-dlp through another package manager, ensure the JavaScript challenge solver (`yt-dlp-ejs`) is also installed and available to that installation. See the [official yt-dlp EJS setup guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Deno is detected automatically by current yt-dlp releases when available on `PATH`.

### 3. Set up MacWhisper

1. Install MacWhisper.
2. Install its command-line tool (in the app, see **Settings → Advanced → Command-Line Tool**; the location may vary by version).
3. Download the model(s) you intend to use and complete any macOS permissions prompts.

Run `mw models list` to see your model IDs. To choose one per language, see [Settings](docs/settings.md#settings); otherwise the model selected in the app is used. The default `format = srt` works without Pro; set `format = json` if you have Pro and want speaker detection. With `json` and no Pro, the run stops with an error. The example config suggests `whisperkit:openai_whisper-small`. MacWhisper doesn't publish which models are free, so check that it works with your version, or change the line.

### 4. Verify your installation

```bash
python3 --version
yt-dlp --version
ffmpeg -version
ffprobe -version
deno --version
mw version
immersion-extract --help
```

All required executables must be on your `PATH`. Before starting a large playlist, test the workflow with a single video and verify one import in LingQ.

## Usage

### Process an entire YouTube playlist

```bash
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --language es
```

Replace `PLAYLIST_ID` with a real playlist ID. Videos are processed in playlist order; invalid or unavailable entries may be skipped or reported as failed, and completed episodes are kept if others fail. `--pl` and `-l` are short forms of `--playlist` and `--language`.

### Process a podcast show

Give `--playlist` a show's Apple Podcasts link or its feed address (any address that isn't YouTube or Apple Podcasts is read as a feed):

```bash
immersion-extract --playlist 'https://podcasts.apple.com/us/podcast/radio-ambulante/id527614348' -l es
immersion-extract --playlist 'https://example.org/feed/podcast/' -l es
```

Episodes are processed oldest first, MP3 and M4A audio is kept as it is, and a transcript published in the feed is used before MacWhisper. [More on podcasts](docs/podcasts.md): where the episode list comes from, which episodes are left out and why, language checks and names.

### Process individual episodes

Copy the example list, then add one link per line:

```bash
cp episode_urls.example.txt episode_urls.txt
```

Each line can be a YouTube video, an Apple Podcasts episode link (the kind with `?i=` at the end) or a direct link to an episode's audio, mixed in any order. Any other address is treated as the audio file of one episode, whatever it ends with; a feed address is a whole show, so it belongs after `--playlist`. A direct audio link can be followed by ` |` and a title that names the episode: `https://example.org/audio/ep-12.mp3 | Episode 12: Title` ([how such links are named otherwise](docs/podcasts.md#naming-a-direct-audio-link)).

- Blank lines and lines beginning with `#` are ignored, and duplicate links are skipped.
- A video URL containing `&list=...` still processes just that video.
- The same episode reached by two kinds of link (an Apple link and its direct MP3 link) isn't recognized as the same, so list it once.
- The list used to be called `youtube_urls.txt`; that name still works, with a note, if `episode_urls.txt` doesn't exist.

```bash
# Use the language set in config.ini
immersion-extract

# Spanish (or any language code: ko, fr, pt-BR...)
immersion-extract --language es

# Use a different URL-list file
immersion-extract ~/Documents/my_video_urls.txt -l es
```

Playlist mode and a positional URL-list file are mutually exclusive. Quote URLs to prevent the shell from interpreting `?` or `&`.

### Command-line options

| Option | Description | Default |
| --- | --- | --- |
| `urls` (positional) | Path to a file of individual episode links | `episode_urls.txt` in the project folder |
| `--playlist URL`, `--pl URL` | Process a whole show instead of a URL list: a YouTube playlist, an Apple Podcasts show link or a podcast feed address | None |
| `--episode-list {auto,apple,rss}` | For an Apple Podcasts show: where the episode list comes from (see [Process a podcast show](docs/podcasts.md#process-a-podcast-show)) | `auto` |
| `--language CODE`, `-l CODE` | Transcript language, as a code such as `ko`, `es`, `fr`, `ja` or `pt-BR` | `language` under `[output]` in `config.ini`; an error if neither is set |
| `--output-dir PATH` | Destination directory | `config.ini` setting, else `~/Lingq_Videos` |
| `--model MODEL_ID` | Override the MacWhisper model | `config.ini` setting, else the app's selection |
| `-n COUNT`, `--limit COUNT` | Process at most COUNT new episodes, so the next run continues where this one stopped (episodes an earlier run finished are skipped and don't count, but one that is left out does); `0` means no limit | `config.ini` setting, else no limit |
| `--reverse` / `--no-reverse` | Process the episodes last to first; with `--limit`, the limit counts from the end of the list | `config.ini` setting, else off |
| `--retry` | With `--limit`, retry episodes that failed or only partly worked; also look again at episodes an earlier run left out | Off |
| `--allow-short-audio` | Don't leave out a podcast episode whose audio is much shorter than its feed says; use it when the feed's numbers are wrong | Off |
| `--rebuild` | Process episodes an earlier run finished again, reusing the downloads and transcripts already saved, so changed settings apply to them (see [Rerunning](docs/troubleshooting.md#rerunning-and-recovering-from-failures)) | Off |
| `--layout {bulk,episode}` | Organize output as one folder of pairs, or a folder per episode | `config.ini` setting, else `bulk` for playlists and `episode` for URL lists |
| `--batch-name NAME` | Folder name for a URL-list run with the bulk layout | The first episode's title |
| `--any-language` | Process podcast shows and episodes that seem to be in another language than `--language` (with a warning) instead of stopping or leaving them out | Off |
| `--macwhisper MODE` | When to transcribe: `always`, `no_manual`, `missing_any`, `never`. Applies to every source in the run | The source's setting, else `config.ini`'s `[transcription]` setting, else `no_manual` |
| `--priority SOURCES` | Which transcript becomes the SRT, in order of preference: a comma-separated list of `manual`, `macwhisper`, `auto`, such as `manual,macwhisper`. Applies to every source in the run | The source's setting, else `config.ini`'s `[import]` setting, else `manual, macwhisper, auto` |
| `--browser NAME`, `-b NAME`, `--cookies-from-browser NAME` | Browser from which yt-dlp reads cookies | `chrome` |
| `--no-browser-cookies` | Disable browser cookie extraction | Off |
| `--force` | Re-run MacWhisper even if a transcript is saved, and process finished episodes again (like `--rebuild`) | Off |
| `--split` / `--no-split` | Split episodes whose audio is too big for LingQ into parts after downloading, or not (see [Splitting episodes that are too big](docs/splitting.md#splitting-episodes-that-are-too-big)) | `split_bulk` or `split_episode` under `[split]`, whichever matches the layout, else off |
| `--upload` / `--no-upload` | Upload the episodes to LingQ after downloading, or not (see [Uploading to LingQ](docs/uploading.md#uploading-to-lingq)) | `upload_bulk` or `upload_episode` under `[lingq]`, whichever matches the layout, else off |
| `--upload-all` | Also upload episodes from earlier runs that are not in the course yet, first (turns uploading on) | Off |
| `--course-name NAME`, `--course-id ID` | The LingQ course to upload to, by name (added to if it exists, made if not) or by number | The playlist or batch name; required for a URL list in the episode layout |

Supported browsers: `chrome`, `firefox`, `safari`, `brave`, `edge`. The browser selection and `--no-browser-cookies` options are mutually exclusive.

```bash
# Use another browser
immersion-extract -l es -b safari

# Use a public video list without browser cookies
immersion-extract -l es --no-browser-cookies

# Customize model and destination
immersion-extract -l es \
  --model parakeet-pro:nvidia_parakeet-v3 \
  --output-dir "$HOME/Documents/Lingq_Videos"

# Re-transcribe previously downloaded audio
immersion-extract -l es --force

# Do 10 videos at a time: run it again for the next 10
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' -n 10

# Start from the end of the playlist instead: the last 10 first, then the 10 before them
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' -n 10 --reverse

# Try the failed videos again, still 10 at a time
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' -n 10 --retry

# Put a list of URLs into one folder of audio/SRT pairs, with a name you choose
immersion-extract --layout bulk --batch-name "Week 1"
```

### YouTube authentication

The tool passes `--cookies-from-browser chrome` to yt-dlp by default for metadata, audio and subtitle requests. Use a browser profile that can access the videos; macOS may request keychain or cookie database permissions. It does not export a cookie file. Browser login is not a guarantee that YouTube will permit a download.

It also passes `--ignore-config`, so options in your global yt-dlp configuration do not automatically affect it.
  
## Responsible use

Only download and process content you have permission to use. Respect copyright, platform terms and access restrictions. This project is licensed under the [MIT License](LICENSE).

