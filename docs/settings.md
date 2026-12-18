# Settings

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
| `[languages]` and `[languages.<code>]` | Subtitle length, cleanup lists, caption variants and more; see [Languages](languages.md#languages) | None built in beyond subtitle lengths; `config.example.ini` has working values |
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

## Settings for each source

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
