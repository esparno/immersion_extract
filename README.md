# Immersion Extract

Prepare YouTube videos, playlists and podcasts for language study in [LingQ](https://www.lingq.com/) using [yt-dlp](https://github.com/yt-dlp/yt-dlp), FFmpeg and MacWhisper on macOS.

It downloads an episode's audio (a YouTube video's, or a podcast episode's), collects the captions or transcript the source already has, transcribes the audio with MacWhisper, and produces timed SRT files to study from. It works with any language that MacWhisper can transcribe, and for YouTube any language it has captions for: you give the language's code, such as `ko`, `es`, `fr`, `ja` or `pt-BR`. **Korean and Spanish are tested; every other language is experimental** (see [Languages](#languages)).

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

- Process a YouTube playlist, a podcast show (an Apple Podcasts link or an RSS feed), or a text file of individual episode links that can mix all of these.
- Get one audio file and one SRT per episode, with matching names.
- Choose when MacWhisper runs and which transcript is preferred.
- Works with the free or Pro version of MacWhisper, with your choice of model for each language.
- Organize output as one folder of audio/SRT pairs for bulk import, or a folder per video.
- Work through long lists in steps with `--limit`.
- Set your defaults in a `config.ini` file.
- Regroup short MacWhisper segments into readable timed subtitles without paraphrasing the recognized speech.
- Keep the original captions and MacWhisper output, so reruns don't repeat finished work.
- Continue with other videos when an episode fails.
- Split an episode that is too big for LingQ into parts at the pauses in the speech (`--split`, or later with `split`).
- Upload to a LingQ course automatically after downloading (`--upload`), or later with `upload`.

## Requirements

| Dependency | Purpose |
| --- | --- |
| macOS | Platform. The launcher script works in bash or zsh |
| Python 3.10+ | Main script; standard library only, no pip requirements for this project |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube metadata, audio and captions |
| [FFmpeg](https://ffmpeg.org/) (`ffmpeg` and `ffprobe`) | Audio/subtitle conversion and audio duration checks |
| [Deno](https://deno.com/) and `yt-dlp-ejs` | YouTube JavaScript challenge support in current yt-dlp releases |
| [MacWhisper](https://macwhisper.com/) with CLI (`mw`), free or Pro | Local speech recognition |
| Downloaded MacWhisper model | Transcription in the selected language |
| Supported browser (optional) | YouTube authentication; Chrome is the default |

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
- **Tab completion (zsh and bash).** The script also links the completion file for the shell you use, so Tab completes the options, the `split`, `upload` and `courses` commands, and fixed choices such as `--layout`. Open a new terminal window after installing.
  - **zsh:** `completions/_immersion-extract` goes in oh-my-zsh's `custom/completions` folder if you have oh-my-zsh, otherwise in `~/.zsh/completions` (the script then tells you the `fpath=(...)` line that folder needs in `~/.zshrc`, above the line that runs `compinit`).
  - **bash:** `completions/immersion-extract.bash` goes where the `bash-completion` package looks (`~/.local/share/bash-completion/completions`). Bash loads it by itself if that package is installed (on a Mac: `brew install bash-completion@2`); otherwise the script prints a `source` line to add to `~/.bash_profile`. It works with the bash 3.2 that macOS includes.
  - `--zsh-completions-dir FOLDER` and `--bash-completions-dir FOLDER` put a file in a different folder, and are how to get one for a shell that isn't your login shell.
  - If you add an option to the program, add it to both files; a test fails when they disagree with it.
- `bash install.sh --uninstall` removes the command and its tab completion (pass the same `--...-completions-dir` if you used one).

You can also skip this step and run `immersion-extract` from the project folder instead of `immersion-extract`.

### 2. Install command-line tools

If you use [Homebrew](https://brew.sh/):

```bash
brew install python yt-dlp ffmpeg deno
```

If you install yt-dlp through another package manager, ensure the JavaScript challenge solver (`yt-dlp-ejs`) is also installed and available to that installation. See the [official yt-dlp EJS setup guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Deno is detected automatically by current yt-dlp releases when available on `PATH`.

### 3. Set up MacWhisper

1. Install MacWhisper.
2. Install its command-line tool (in the app, see **Settings → Advanced → Command-Line Tool**; the location may vary by version).
3. Download the model(s) you intend to use and complete any macOS permissions prompts.

Run `mw models list` to see your model IDs. To choose one per language, see [Settings](#settings); otherwise the model selected in the app is used. The default `format = srt` works without Pro; set `format = json` if you have Pro and want speaker detection. With `json` and no Pro, the run stops with an error. The example config suggests `whisperkit:openai_whisper-small`. MacWhisper doesn't publish which models are free, so check that it works with your version, or change the line.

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

Short aliases are also supported:

```bash
immersion-extract --pl 'https://www.youtube.com/playlist?list=PLAYLIST_ID' -l ko
```

Replace `PLAYLIST_ID` with a real playlist ID. The script processes accessible, unique video IDs in playlist order. Invalid or unavailable entries may be skipped or reported as failed. Completed episodes are retained if others fail.

### Process a podcast show

Give `--playlist` a show's Apple Podcasts link or its feed address. Any address that isn't a YouTube or Apple Podcasts one is read as a feed:

```bash
immersion-extract --playlist 'https://podcasts.apple.com/us/podcast/radio-ambulante/id527614348' -l es
immersion-extract --playlist 'https://example.org/feed/podcast/' -l es
```

- **Oldest first.** A show's episodes are processed oldest to newest, by publish date, so a course reads in order. `--reverse` flips that.
- **Where the list comes from.** An Apple link gives two lists of the same show: Apple's own, which stops at the newest 200 episodes, and the show's feed, which is often complete but sometimes holds only the latest few hundred. With `--episode-list auto` (the default) the run uses whichever lists more, the feed if they tie, and says which it chose. `--episode-list apple` or `--episode-list rss` always uses that one. A feed address is always used as it is.
- **Audio and transcripts.** Episodes are downloaded straight from the feed, with no YouTube tools. MP3 and M4A audio are supported, and each is kept as it is: an M4A episode is delivered as an `.m4a` beside its SRT, with nothing converted. They have no YouTube-style captions. If the feed publishes a transcript for an episode as an SRT or VTT file (in the language you asked for), it counts as the `manual` transcript, and `auto` is never available. Otherwise MacWhisper transcribes the episode, so keep the `macwhisper` setting for podcasts at anything but `never`. The `macwhisper` values work as for YouTube except `missing_any`, which podcasts don't have: a podcast has no automatic captions, so the setting would always transcribe. `missing_any` is refused under `[sources.podcast]`, and where it comes from `[transcription]` or `--macwhisper`, podcasts use `no_manual` instead.
- **Episodes that are left out.** Some episodes are skipped on purpose, with the reason shown as the run goes, listed in the run summary and saved in the episode's report as `skipped`. They are not failures, but they do count toward `--limit` and in the `[n/total]` counter, as the run did work on them. Later runs leave them out without asking their host again (the run says `left out earlier`); add `--retry` to look at them again, or `--allow-short-audio` or `--any-language` when those are what you want to change. The reasons: the audio is not MP3 or M4A (WAV, OGG and the like are not supported yet); the episode needs a login (HTTP 401 or 403), as subscribers-only episodes do; or the audio is much shorter than the feed says (under half its size or length), which is usually a short sample of a subscribers-only episode (the message gives both numbers, so you can tell a real sample from a feed that lists a wrong size; `--allow-short-audio` turns this check off). A title with words such as `preview` or `trailer` only gets a warning. An episode that is too big for LingQ is not left out: it is downloaded as usual and can be [split into parts](#splitting-episodes-that-are-too-big).
- **Subscriptions.** Shows that need a subscription have no public feed on Apple Podcasts, and the run says so and stops.
- **Language.** A show whose feed says it is in another language than `--language` stops the run before anything is downloaded. `--any-language` processes it anyway, with a warning. A feed's language is only used when it is a clear code such as `es` or `en-US`; a value like `Spanish` or `spa` is treated as unknown and never stops a show. A podcast is checked once, as a whole show. A YouTube video is checked on its own, from the language its audio and captions say, and left out if it doesn't match.
- **Names.** The show's folder is named after the show, ending in a short code. Two episodes with the same title are told apart by their publish date, like `Title [2024-01-05]`.

Podcast lessons are uploaded to LingQ like any others, but without a video. Each gets a link to the episode's web page as its source instead (see [Uploading to LingQ](#uploading-to-lingq)). Settings can differ between YouTube and podcasts; see [Settings for each source](#settings-for-each-source).

### Process individual episodes

Copy the example list, then add one link per line:

```bash
cp episode_urls.example.txt episode_urls.txt
```

Each line can be a YouTube video, an Apple Podcasts episode link (the kind with `?i=` at the end) or a direct link to an episode's audio, mixed in any order. Any address that isn't a YouTube or Apple Podcasts link is treated as the audio file of one episode, whatever it ends with. A feed address is a whole show, so it belongs after `--playlist`: in the list it fails with a message, since the address turns out not to be audio. The list used to be called `youtube_urls.txt`: that name still works, with a note, if the new one doesn't exist.

**Naming a direct audio link.** A link to an audio file says nothing about the episode, so it is named by the title in the file's own tags (read from its first 256 KB, which works for MP3 files and for M4A files whose tags come first), or else by the file's name. To choose the name yourself, put it after the link with ` |` in between: `https://example.org/audio/ep-12.mp3 | Episode 12: Title`. A title you give wins over the file's tags. It only applies to direct audio links, since YouTube and Apple episodes have titles of their own.

Blank lines and lines beginning with `#` are ignored. Duplicate links are skipped. A video URL containing `&list=...` still processes just that video in URL-list mode. The same episode reached by two different kinds of link (say an Apple link and its direct MP3 link) is not recognized as the same, so avoid listing it twice.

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
| `--episode-list {auto,apple,rss}` | For an Apple Podcasts show: where the episode list comes from (see [Process a podcast show](#process-a-podcast-show)) | `auto` |
| `--language CODE`, `-l CODE` | Transcript language, as a code such as `ko`, `es`, `fr`, `ja` or `pt-BR` | `language` under `[output]` in `config.ini`; an error if neither is set |
| `--output-dir PATH` | Destination directory | `config.ini` setting, else `~/Lingq_Videos` |
| `--model MODEL_ID` | Override the MacWhisper model | `config.ini` setting, else the app's selection |
| `-n COUNT`, `--limit COUNT` | Process at most COUNT new episodes, so the next run continues where this one stopped (episodes an earlier run finished are skipped and don't count, but one that is left out does); `0` means no limit | `config.ini` setting, else no limit |
| `--reverse` / `--no-reverse` | Process the episodes last to first; with `--limit`, the limit counts from the end of the list | `config.ini` setting, else off |
| `--retry` | With `--limit`, retry episodes that failed or only partly worked; also look again at episodes an earlier run left out | Off |
| `--allow-short-audio` | Don't leave out a podcast episode whose audio is much shorter than its feed says; use it when the feed's numbers are wrong | Off |
| `--rebuild` | Process episodes an earlier run finished again, reusing the downloads and transcripts already saved, so changed settings apply to them (see below) | Off |
| `--layout {bulk,episode}` | Organize output as one folder of pairs, or a folder per episode | `config.ini` setting, else `bulk` for playlists and `episode` for URL lists |
| `--batch-name NAME` | Folder name for a URL-list run with the bulk layout | The first episode's title |
| `--any-language` | Process podcast shows and episodes that seem to be in another language than `--language` (with a warning) instead of stopping or leaving them out | Off |
| `--macwhisper MODE` | When to transcribe: `always`, `no_manual`, `missing_any`, `never`. Applies to every source in the run | The source's setting, else `config.ini`'s `[transcription]` setting, else `no_manual` |
| `--priority SOURCES` | Which transcript becomes the SRT, in order of preference: a comma-separated list of `manual`, `macwhisper`, `auto`, such as `manual,macwhisper`. Applies to every source in the run | The source's setting, else `config.ini`'s `[import]` setting, else `manual, macwhisper, auto` |
| `--browser NAME`, `-b NAME`, `--cookies-from-browser NAME` | Browser from which yt-dlp reads cookies | `chrome` |
| `--no-browser-cookies` | Disable browser cookie extraction | Off |
| `--force` | Re-run MacWhisper even if a transcript is saved, and process finished episodes again (like `--rebuild`) | Off |
| `--split` / `--no-split` | Split episodes whose audio is too big for LingQ into parts after downloading, or not (see [Splitting episodes that are too big](#splitting-episodes-that-are-too-big)) | `split_bulk` or `split_episode` under `[split]`, whichever matches the layout, else off |
| `--upload` / `--no-upload` | Upload the episodes to LingQ after downloading, or not (see [Uploading to LingQ](#uploading-to-lingq)) | `upload_bulk` or `upload_episode` under `[lingq]`, whichever matches the layout, else off |
| `--upload-all` | Also upload episodes from earlier runs that are not in the course yet, first (turns uploading on) | Off |
| `--course-name NAME`, `--course-id ID` | The LingQ course to upload to, by name (added to if it exists, made if not) or by number | The playlist or batch name; required for a URL list in the episode layout |
| `--help`, `-h` | Show help and exit | — |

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

The script passes `--cookies-from-browser chrome` to yt-dlp by default for metadata, audio and subtitle requests. Use a browser profile that can access the videos; macOS may request keychain or cookie database permissions. The script does not export a cookie file. Browser login is not a guarantee that YouTube will permit a download.

The script also passes `--ignore-config`, so options in your global yt-dlp configuration do not automatically affect it.

## Settings

Settings are optional. To change them, copy the example file and edit the copy:

```bash
cp config.example.ini config.ini
```

| Setting | Values | Default |
| --- | --- | --- |
| `directory` under `[output]` | Where output goes, including the folder's name | `~/Lingq_Videos` |
| `playlist` and `urls` under `[limits]` | Most videos to process per run (see `--limit`); omit or use `0` for no limit | No limit |
| `reverse_playlist`, `reverse_urls` under `[order]` | `yes` to process videos from the last to the first | `no` |
| `playlist_layout`, `urls_layout` under `[output]` | `bulk` (one folder of matching audio/SRT pairs) or `episode` (a folder per video) | `bulk` and `episode` |
| `macwhisper` under `[transcription]` | When to transcribe (below) | `no_manual` |
| `format` under `[transcription]` | `srt` (works without Pro) or `json` (needs Pro, detects speakers) | `srt` |
| `default`, or any language code such as `ko`, `fr`, `pt-br`, under `[models]` | MacWhisper model IDs; a language setting wins over `default`, and a regional code such as `pt-br` uses the `pt` setting if it has none of its own | The model selected in the app |
| `language` under `[output]` | The language to use when `--language` is not given | None: you must set it or pass `--language` |
| `[languages]` and `[languages.<code>]` | Subtitle length, cleanup lists, caption variants and more; see [Languages](#languages) | None built in beyond subtitle lengths; `config.example.ini` has working values |
| `split_bulk`, `split_episode` under `[split]` | `yes` to split episodes that are too big for LingQ after downloading, for the bulk or the episode layout | `no` |
| `max_audio_mb` under `[split]` | Split audio over this many megabytes, at most 200 (LingQ's limit) | 190 |
| `upload_bulk`, `upload_episode` under `[lingq]` | `yes` to upload to LingQ after downloading, for the bulk or the episode layout | `no` |
| `api_key` under `[lingq]` | Your LingQ API key (the `LINGQ_API_KEY` variable is used first) | None |
| `upload`, `upload_request_mb` under `[limits]` | For uploading: most lessons per run, and the largest request in megabytes | No limit, and 195 |
| `priority` under `[import]` | Sources in order of preference: `manual`, `macwhisper`, `auto` | `manual, macwhisper, auto` |
| `macwhisper`, `priority` under `[sources.youtube]` or `[sources.podcast]` | The same two settings for one kind of source only (below) | The general setting |
| `episode_list` under `[sources.podcast]` | `auto`, `apple` or `rss`, like `--episode-list` | `auto` |

| `macwhisper` value | MacWhisper runs |
| --- | --- |
| `always` | On every episode |
| `no_manual` | Only without manual YouTube captions |
| `missing_any` | Unless both manual and automatic captions are available (YouTube only) |
| `never` | Not at all |

The first source in `priority` that is available becomes the episode's SRT. Leave a source out to never import it. A saved MacWhisper transcript is used under any `macwhisper` value.

### Settings for each source

Sources differ in how good their transcripts are, so `macwhisper` and `priority` can be set for YouTube and for podcasts (Apple Podcasts and feeds share one group):

```ini
[sources.youtube]
macwhisper = no_manual

[sources.podcast]
macwhisper = always
priority = manual, macwhisper
episode_list = auto
```

For each episode the first of these that is set wins: the command-line option (`--macwhisper`, `--priority`), then its source's section, then `[transcription]` and `[import]`. There are no settings for a single show: pass an option for that run. For a podcast, `manual` means a transcript published in the show's feed, and `auto` is ignored.

Command-line options override the file for a single run: `--output-dir`, `--model`, `--macwhisper`, `--priority`, `--layout`, `--limit` and `--reverse`. If you change `directory`, move your existing output there, or it will be downloaded and transcribed again.

## Languages

Give the language as a code: `--language es`, or `language = es` under `[output]` in `config.ini`. Use the code YouTube uses for the language (`ko`, `es`, `fr`, `ja`, `pt-BR`, ...). Capitals don't matter. Without either, the tool stops and says how to set it.

**Only Korean (`ko`) and Spanish (`es`) have been tested on real videos.** Any other language is experimental: it should work, but check the first video before a long run. The tool says so at the start of a run. Whether a language works also depends on your MacWhisper model, so check that your model supports it.

Everything that depends on the language is in `config.ini`, in `[languages]` (for every language) and `[languages.<code>]` (for one). `config.example.ini` has working values to copy. A regional code such as `pt-br` uses the `[languages.pt]` settings when it has none of its own.

| Setting | What it does |
| --- | --- |
| `target_seconds`, `max_seconds`, `max_chars` | How long a subtitle may get. Built in: 5 and 8 seconds, and 120 characters (90 for Korean). Languages where a character means more, such as Japanese and Chinese, need fewer characters; the example config suggests starting points. |
| `remove_markers` | Subtitles that are only one of these are removed, such as `[music]`. One per line. A language's list is added to the shared one. Nothing is removed unless you list it. |
| `speaker_labels` | Words that start a speaker label such as `Speaker 1:`, which is removed. |
| `no_space_languages` | Languages written without spaces between words (such as `ja`, `zh`, `th`). Their subtitle pieces are joined without a space, and the lesson word-count warning is skipped. |
| `caption_variants` | The YouTube caption variants to look for, best first, such as `es-mx` then `es-419`. Any other track in the same language is used after them. Never another language. |
| `prefer_original` | `yes` (the default) to use the video's own caption track first, when YouTube makes that clear (always for automatic captions, sometimes for manual ones); `no` to use your variants first. |
| `save_both` | `yes` to also keep the other one (the original, or your preferred variant) in the episode's extras folder, named by its variant, such as `manual.es-es.srt`. |
| `separate_variants` | Languages (such as `zh`, `sr`) where a regional code gets a folder of its own. By default `pt` and `pt-BR` count as the same language. |
| `youtube_code`, `macwhisper_code` | If YouTube or MacWhisper uses a different code from the one you give. MacWhisper is normally given only the language (`pt` for `pt-BR`), because it accepts two-letter codes. |

Automatic captions come as one track per language plus a marker for the video's own language, so `caption_variants` mostly matters for manual captions. The tool prints which track it used for each episode.

**Warnings.** If a video's audio seems to be in a different language from the one you asked for, the tool leaves it out with a message (it is listed as left out, not as a failure). `--any-language` processes it anyway, with a note saying so. A video whose language isn't known is processed. If a video has captions but none in your language, it lists the codes it does have. When a video has several audio tracks, it uses the original one, not a dubbed one.

## Output and LingQ import

The layout setting chooses between two arrangements. Playlists default to `bulk` and URL lists to `episode`.

### Bulk layout

```text
Playlist Title__PLAYLIST_ID/
├── LingQ_Bulk_Import/
│   ├── Episode One.mp3
│   ├── Episode One.srt
│   ├── Episode Two.mp3
│   └── Episode Two.srt
├── Extras/              # original captions, MacWhisper output and details, per episode
├── episodes.txt         # title and URL of every episode
└── report.json          # summary, including failures and left-out episodes
```

A URL list in bulk layout is arranged the same way. Its folder is named after the first video, or by `--batch-name`.

### Episode layout

```text
Video Title__VIDEO_ID/
├── Video Title.mp3
├── Video Title.srt
├── info.txt             # title and URL
└── Extras/              # original captions, MacWhisper output and details
```

For a playlist in episode layout, each video's folder is inside the playlist folder, beside `episodes.txt` and `report.json`.

Changing the layout and rerunning treats the videos as new, so they will be downloaded and transcribed again.

### File names

LingQ cuts a lesson's title at 60 bytes, and a letter with an accent takes two bytes (a Korean letter three), so the audio and SRT names are kept within 60 bytes. The full titles stay in `episodes.txt` and `info.txt`.

**How a name is shortened.** Episodes that share an opening, such as a series name before a `.`, `:`, `|` or ` - `, or the same first three words, are shortened together. What they share is cut down and what tells each episode apart is kept. For example, "Archivo General de los Feminismos en México documentos históricos. Diplomacia y derechos humanos" becomes `Archivo General de los Feminismos. Diplomacia y derechos`. A playlist that mixes several series is handled one series at a time. A title that matches no other loses its end. If two episodes would still get the same name, one gets a number, or its video ID when the titles are identical.

**When files are renamed (bulk layout only).** In a playlist or URL list with the bulk layout, each episode's files are first named from its own title, so they are always short enough to import. When the run ends, the names of all the episodes not yet renamed are worked out together and their files are renamed, with each audio file and SRT keeping the same name. This is why names can change between the middle and the end of a run.

- An episode is renamed once. Later runs never rename it again, so a name you have already imported stays the same, even if you add episodes to the playlist.
- If a run stops partway, the next run finishes the renaming, even when it has no new episodes to process. `Extras/pending_names.json` lists the episodes still waiting.
- A new name never replaces an existing file; that episode keeps its first name and a message says so.
- The episode layout and a single video are not renamed afterward; they use the name made from their own title. Folder names are never shortened this way.

An episode with no usable transcript gets no SRT. In playlist mode it is also left out of `LingQ_Bulk_Import/`.

To import by hand:

1. Switch LingQ to the study language and choose a course.
2. Import the SRT files with their matching audio files. Start with one pair and check that the audio and timestamps line up.
3. Copy titles and URLs from `episodes.txt` or `info.txt` if you want them on the lessons.

Or send a bulk folder to LingQ with the [upload command](#uploading-to-lingq). Nothing is uploaded unless you run it.

## Splitting episodes that are too big

LingQ refuses audio files over 200 MB, and audio longer than 120 minutes however small the file is. An episode like that is still downloaded and transcribed as usual; the `split` command (or `--split` in a download run) cuts it into parts that LingQ accepts.

```bash
immersion-extract split 'My Playlist__PLAYLIST_ID'
```

- **Equal parts, at pauses.** An episode over the size limit (190 MB by default; `max_audio_mb` under `[split]`, or `--max-mb` for one run, can lower it, but never above LingQ's 200 MB) or longer than 115 minutes (LingQ's limit is 120) is cut into the fewest equal parts that fit both. The cuts are made in the gaps between subtitles, so no sentence is cut in half and the transcript doesn't have to be made again. The audio is copied, not re-encoded, so nothing is lost and it is quick. An episode with no SRT, or with no gap between its subtitles to cut at, can't be split, and the command says so.
- **Names.** The parts are named like the episode with the number at the end: `Episode Title (1-3)`, `Episode Title (2-3)`. The episode's name is shortened first, so the whole title still fits LingQ's 60 bytes, and the numbers are padded when there are ten or more, so the parts sort in order.
- **Where the files go.** In the bulk layout the parts are put in `LingQ_Bulk_Import/` with the other pairs, and the original moves to the episode's folder in `Extras/`, so everything left in the folder can be imported. In the episode layout the parts are in a `parts` folder beside the original. A small file, `parts.json`, in the episode's `Extras` folder says which parts it was split into.
- **Safe to run again.** Episodes that fit, and episodes already split, are left alone. If the audio was downloaded again, or `max_audio_mb` was lowered so that the parts no longer fit, the episode is split again and the old parts are removed.
- **With a download run.** Add `--split`, or set `split_bulk` or `split_episode` to `yes` under `[split]`, to split after transcribing, and before uploading when that is on too: download, transcribe, split, upload. Nothing is split unless you turn it on, since not everyone is downloading for LingQ.
- **The upload sends the parts.** An episode that was split is uploaded as its parts, in order, each with the episode's video or source link, and the original is not sent. An episode that is over 200 MB and was not split is left out of the upload with a note saying to run the split command. One that is too long is refused by LingQ, and the failure says the same. A run skips the download of an episode whose parts are all in the course, and says `upload complete` for it.

| Option | What it does | Default |
| --- | --- | --- |
| `FOLDER` | The folder of a playlist or batch run, the folder of one episode from a URL-list run, or a folder's name inside the output folder | Required |
| `--max-mb MB` | Split audio over this size, in megabytes; at most 200 | `max_audio_mb` under `[split]`, else 190 |
| `--output-dir DIR` | Where to look for a folder given by name | `config.ini` setting |

## Uploading to LingQ

The tool can send the audio/SRT pairs to LingQ as the lessons of a course, the way LingQ's "Lessons in Bulk" page does. There are two ways:

- **As part of a download run:** add `--upload`, or set `upload_bulk` or `upload_episode` to `yes` under `[lingq]` in `config.ini` (the one for the layout you use). Nothing is uploaded unless you turn it on.
- **For a folder you already have:** `immersion-extract upload FOLDER`.

```bash
immersion-extract --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID' --upload
immersion-extract upload "$HOME/Lingq_Videos/Playlist Title__PLAYLIST_ID" --dry-run   # look first
immersion-extract upload "Playlist Title__PLAYLIST_ID"                                 # a folder name works too
```

**Setup.** Get your API key from your LingQ account settings. Set it as the `LINGQ_API_KEY` environment variable, for example `export LINGQ_API_KEY=...` in `~/.zshrc`. Or put `api_key = ...` under `[lingq]` in `config.ini`, which is kept out of git. The variable wins if both are set. Never put the key in a file that is committed or shared.

**A run says what it is doing first.** Before anything is downloaded, its first line says what it is importing and where it is saved:

```text
Bulk import for https://www.youtube.com/playlist?list=PLAYLIST_ID — saving to LingQ course name = "Playlist Title" (existing course 3005692, 12 lessons)
Bulk import for https://www.youtube.com/playlist?list=PLAYLIST_ID — this import is not getting saved to LingQ (turn it on with upload_bulk = yes in config.ini, or pass --upload)
```

When uploading is on, the course is looked up before any downloading, so a missing or refused API key, an unreachable LingQ, or a course that doesn't exist stops the run right away, and the error says how to skip uploading (`--no-upload`).

### Which course

- **A playlist, or a URL list in the bulk layout:** the course is named after the playlist or batch, exactly as its title reads when it fits in 60 bytes, and shortened like the file names when it doesn't. `--course-name` uses a name you choose instead.
- **A URL list in the episode layout:** it has no name of its own, so `--course-name` or `--course-id` is required when uploading.
- **Either way:** a name is matched exactly against your own courses, ignoring capitals and extra spaces. If you have one with that name, the lessons are added to it, and if not, a new course is made. Two courses with the same name stop the run with a list of their numbers, and you choose one with `--course-id`.
- **By number:** `--course-id` uses that course, and stops if it doesn't exist. `courses` lists yours:

```bash
immersion-extract courses --language es
immersion-extract courses "test upload"
# 3005692  test upload course
```

### What is uploaded

- **Only this run's episodes.** Add `--upload-all` to also upload episodes from earlier runs, first, before this run's downloads. It turns uploading on by itself.
- **Nothing is remembered on your computer.** The course itself says what is there: a lesson whose title is already in the course is skipped, with a message naming it as it goes and one line at the end saying how many were skipped. Only lessons that really weren't uploaded are listed at the end, each with the reason. Delete a lesson in LingQ, and the next run sends it again. A lesson already there without its video gets just the video.
- **Titles and order.** A lesson is titled by its file name and added in playlist order (LingQ adds new lessons to the end of an existing course). If a lesson's title is taken in the course by a different video, it is sent as `Title [videoID]`.
- **YouTube video on each lesson.** LingQ's import has no place for a link, so after the upload each lesson is updated with its video, which makes LingQ show the video with the lesson. A lesson that was just sent is found by the number LingQ gave it in its reply, so it gets the right video even if LingQ changed its title. The links come from `episodes.txt` (or `playlist_episodes.txt` in folders made by older versions). A lesson with no link is still uploaded. **Podcast lessons** get no video. Each is given the address of the episode's web page (the Apple Podcasts page for an Apple episode, the audio address for a direct link) as its source, the same way, and the first source link LingQ refuses stops the rest of that run's source links, which are reported. A lesson LingQ is still processing (it answers that the lesson is locked) is tried again, waiting up to about five minutes in all for the lessons of a step (shared among them, so one stuck lesson can't hold up the run), before it is reported. A video LingQ doesn't keep is retried, and one that can't be added is listed; the next run adds just the video. For a lesson that was already in the course, the title is used to find it, and a course with two lessons of exactly the same title gets no video on those two, since it can't tell them apart.
- **Long lessons.** LingQ cuts any lesson at about 6,000 words and names the parts `1: Title`, `2: Title`, and so on. The `1:` and `2:` are LingQ's part numbers, not episode numbers, so `2: 10. La Guerra Fría` is part 2 of the lesson called `10. La Guerra Fría`. The parts keep those names. The tool treats them as the lesson: it doesn't send the lesson again on a later run, and it puts the video on every part. The run says when LingQ did this. LingQ makes the parts one after another, so after an import the tool reads the course again, waiting up to about a minute, until each split lesson's parts have stopped appearing, so that every part gets the video. A split lesson that still shows only its first part is noted, and a later run with `--upload-all` adds the video to the rest.
- **Notes from LingQ.** If LingQ splits a lesson, or titles a lesson differently from the title that was sent, the upload summary lists it under "Notes from LingQ". In the second case the tool also renames the lesson back to the title that was sent, found by the number LingQ gave it, so a later run recognizes it; if the rename is refused, the note says so. Only lessons just sent are ever renamed, and never the parts of a split lesson. LingQ's library pages read their own copy of each title, which can keep the old one after a rename, so after renaming the tool waits (up to about a minute) for the library to show the new title and, if it doesn't, renames the lesson away and back to refresh it. A note says if it still hadn't caught up.
- **How it ends.** Each upload finishes with an "Upload summary" and a last line that says how it went: `Success: 14 lessons uploaded to "Temporada I" (course 3005921).`, `Nothing new to upload: everything was already in the course.`, or `Finished with problems: N could not be done (listed above).` In a download run the upload's lines go inside the "Run summary" (after the download lines) instead of a second heading, except for the earlier episodes of `--upload-all`, which are uploaded first and have their own. If lessons of the folder are in the course without their video, one more line says how many, and to run with `--upload-all` to add them. The exit status is non-zero when there were problems, including a lesson that was too big to send.
- **Requests.** Lessons go in requests of up to 195 MB, one request at a time (LingQ's servers refuse requests of about 200 MB or more, with an HTTP 413 error). A lesson too big for one request is not sent and is listed as a problem. A request that is too large says so and names the setting to lower.
- **Failures never undo downloads.** If an upload fails after the run has started, the downloads stay, the failure is listed, and the exit status is non-zero. Run the same command again, or `upload`, to carry on.
- **Not uploaded:** episodes that failed or have no SRT, and a folder whose files still have names waiting to be shortened (finish the download run first).
- Lessons are private. Test with `--dry-run`, then with a few episodes on a course you can delete.

### Options

| Option | What it does | Default |
| --- | --- | --- |
| `--upload`, `--no-upload` | Upload after downloading, or not (download command) | `upload_bulk` or `upload_episode` under `[lingq]`, whichever matches the layout, else no |
| `--upload-all` | Also upload episodes from earlier runs, before this run's downloads (download command; turns uploading on) | Off |
| `--course-name NAME` | Upload to the course with this name, made if there isn't one | The playlist or batch name (folder name for `upload`) |
| `--course-id ID` | Upload to this course | None |
| `FOLDER` | The folder of a playlist or batch run, or its name inside the output folder (`upload` command) | Required |
| `--language CODE` | LingQ's code for the language (`upload` command) | The language the folder was downloaded in; a regional code such as `pt-br` is sent as `pt` |
| `--output-dir DIR` | Where to look for a folder given by name (`upload` command) | `config.ini` setting |
| `--limit COUNT`, `-n COUNT` | `upload` command: upload at most this many lessons; run it again for the next ones. `0` is no limit. In a download run, `--limit` means how many videos to download | `upload` under `[limits]` for the command, else no limit |
| `--request-mb MB` | Largest request to send, in megabytes (`upload` command) | `upload_request_mb` under `[limits]`, else 195 |
| `--dry-run` | List what would be sent without sending anything (`upload` command). With an API key the course is checked, so lessons already in it show as skipped | Off |

**This relies on LingQ's own import page, not on a documented API.** The request format was read from LingQ's website, so LingQ can change it and break the commands. The 60-byte limit for course titles is a guess based on lesson titles. Check LingQ's terms about automated use of your account.

## Transcript handling and quality checks

| Source | Handling |
| --- | --- |
| Manual YouTube captions | Saved as downloaded; cue boundaries are kept in the SRT. |
| Automatic YouTube captions | Saved as downloaded; imported only according to `priority`. |
| MacWhisper | Saved as SRT, or as JSON with speaker detection (Pro), and regrouped for study. |

Caption selection prefers the requested language and then matching regional variants (for example, `es-419` or `es-MX`); see [Languages](#languages) to choose which variant. It does not translate the audio. Automatic captions may be inaccurate; in the bulk layout, `report.json` lists the episodes that use them.

MacWhisper grouping combines adjacent segments (from the same speaker, when known), preferring sentence endings, pauses and punctuation. It targets roughly five-second cues, with ordinary upper limits of eight seconds and a number of characters that depends on the language (90 for Korean, 120 for Spanish and most others; see [Languages](#languages)). A short sentence tail can extend the duration limit by up to 1.5 seconds. A single overly long segment is retained rather than divided using invented timestamps. Small timing glitches in MacWhisper output (up to two seconds out of order, or zero-length segments) are repaired without reordering any words; larger errors fail the transcript.

The script removes subtitle markup, speaker labels and standalone non-speech markers (such as `[music]`). It does not correct grammar, paraphrase or remove repeated words.

The built-in checks validate cue timing and that the SRT matches the transcript. Reports also flag very large lessons (over about 6,000 words), transcripts that start late or end early, and overlong cues. These checks do **not** measure transcription accuracy, so review important lessons yourself.

## Rerunning and recovering from failures

- Rerun with the same input, language and destination to continue where an earlier run stopped. Videos an earlier run finished are skipped without asking YouTube about them (the run says `Skipped download`), and a video that failed is tried again, reusing any MP3s, captions and MacWhisper transcripts already saved.
- To work through a long list in steps, use `--limit`: `-n 10` processes 10 new videos, and running it again does the next 10. With a limit, a video that failed or only partly worked is also skipped (so failures don't use up the limit again and again); add `--retry` to try those again.
- **Changed a setting? Use `--rebuild`.** A finished video isn't looked at again, so a new `priority`, `caption_variants`, `macwhisper` mode or any of the subtitle settings under `[languages]` (such as `max_chars`) doesn't reach it on its own. `--rebuild` processes finished videos again using what is already saved: the SRT is rebuilt, and a different caption track is fetched if you now prefer one. Saved audio, captions and transcripts are reused, so nothing is downloaded or transcribed again unless a video is missing something your settings now call for (for example a MacWhisper transcript, after switching `macwhisper` to `always`). Lessons already uploaded to LingQ are not replaced.
- Use `--force` to transcribe again, for example after changing models. It also processes finished videos again, and does not download audio or captions again.
- A folder holds one language. Codes for the same language (`es` and `es-MX`) count as one. To process the same videos in a different language, use a different `--output-dir`, or add `--force` to switch the folder: saved captions and transcripts from the old language are then redone.
- An episode that was left out on purpose (not MP3 or M4A, behind a login, much shorter than its feed says, or in another language) is listed under "Left out" in the run summary. It is not counted as a failure, and later runs leave it alone until you add `--retry`.
- One failed episode does not stop the run. Check `report.json` in the playlist or batch folder (bulk layout), or `Extras/report.json` in a video's folder (episode layout).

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

Confirm the dependencies in the installation section, especially `mw version`. Check the model ID, downloaded model, the `format` setting (`json` needs Pro) and CLI permissions. A missing or failing MacWhisper CLI is reported when transcription is attempted; the initial tool check only covers yt-dlp, ffmpeg and ffprobe.

### Missing manual or automatic captions

Not every video has captions in the requested language. Missing tracks are normal. If YouTube lists a track but the download fails, consult the episode report and rerun after resolving the underlying error. The next source in your `priority` setting is used instead.

### A podcast episode was left out

The run says why, as `SKIPPED: reason`, and the reason is saved as `skip_reason` in the episode's `report.json`. A login or "much shorter than the feed says" message usually means the episode is for subscribers, which isn't supported. For a language message, check `--language`, or use `--any-language` if the feed's language setting is simply wrong. Fix the cause and rerun with `--retry`: left-out episodes are otherwise not asked about again. If the preview message's numbers show the feed is wrong, `--allow-short-audio` keeps them.

### Large playlists or interrupted runs

Episodes are processed one at a time. If errors repeat, fix the issue, test one video and rerun the same playlist; existing successful artifacts can be reused.

## Development and tests

The code is in the `lingq_videos/` package, one module per job:

| Module | What it does |
| --- | --- |
| `cli.py` | The command line |
| `settings.py` | `config.ini` and the choices for one run |
| `runs.py` | A whole run: a playlist, a batch of URLs, or a list of videos |
| `episode.py` | One episode: its audio, transcripts and chosen SRT |
| `youtube.py`, `tools.py` | Talking to YouTube and the external programs |
| `sources.py`, `shows.py` | What a source of episodes has to provide, and which source a link belongs to |
| `podcast.py`, `feeds.py`, `apple.py`, `fetch.py` | Podcasts: Apple links and lookups, reading RSS feeds, and downloading audio over plain HTTP |
| `macwhisper.py` | Running MacWhisper and reading its output |
| `subtitles.py`, `grouping.py`, `quality.py` | Reading, joining and checking subtitles |
| `names.py` | Short, unique file names that fit LingQ's title limit |
| `renaming.py` | Giving a bulk run's files their final, shortened names at the end of the run |
| `languages.py` | Language codes and the per-language settings in `config.ini` |
| `upload.py` | Reading a folder into lessons, planning what the course still needs, sending it and adding YouTube links |
| `autoupload.py` | Uploading as part of a download run: the first line, the course check, and what gets sent |
| `lingq_api.py` | Talking to LingQ: the API key, courses, lessons and the import request |
| `splitting.py`, `split_cli.py` | Splitting an episode that is too big for LingQ into parts, and the `split` command |
| `upload_cli.py` | The `upload` and `courses` commands |
| `files.py`, `errors.py` | Small shared helpers |

Format and check the code with [ruff](https://docs.astral.sh/ruff/) (its settings are in `pyproject.toml`):

```bash
ruff format . && ruff check .
```

To have this done for you on every commit, install the [pre-commit](https://pre-commit.com/) hook once (`pip install pre-commit && pre-commit install`). It formats the code and fixes what ruff can fix, using the same ruff version as CI. CI still checks the formatting, in case the hook was skipped.

Run the test suite from the project directory (in CI it is run as three groups of test files, listed in `.github/workflows/tests.yml`; add a new test file to a group there, and `tests/test_workflow.py` fails if you forget):

```bash
python3 -m unittest discover -s tests -v
```

Tests cover transcript parsing and grouping, settings and options (including each source's own settings), source priority, podcast feeds and Apple lookups (against local stand-ins, never the real services), feed transcripts, left-out episodes, both layouts, `--limit`, caching, input checking, failure handling, and the upload and courses commands. External tools are simulated in the workflow tests, and the upload tests talk to a small local stand-in for LingQ. The test setup removes `LINGQ_API_KEY` and points the API address at nothing, so no test can reach the real LingQ or use your key.

## Responsible use

Only download and process content you have permission to use. Respect copyright, platform terms and access restrictions. This project is licensed under the [MIT License](LICENSE).
