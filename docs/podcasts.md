# Process a podcast show

Give `--playlist` a show's Apple Podcasts link or its feed address. Any address that isn't a YouTube or Apple Podcasts one is read as a feed:

```bash
immersion-extract --playlist 'https://podcasts.apple.com/us/podcast/radio-ambulante/id527614348' -l es
immersion-extract --playlist 'https://example.org/feed/podcast/' -l es
```

- **Oldest first.** A show's episodes are processed oldest to newest, by publish date, so a course reads in order. `--reverse` flips that.
- **Where the list comes from.** An Apple link gives two lists of the same show: Apple's own, which stops at the newest 200 episodes, and the show's feed, which is often complete but sometimes holds only the latest few hundred. With `--episode-list auto` (the default) the run uses whichever lists more, the feed if they tie, and says which it chose. `--episode-list apple` or `--episode-list rss` always uses that one. A feed address is always used as it is.
- **Audio and transcripts.** Episodes come straight from the feed, with no YouTube tools. MP3 and M4A are supported and kept as they are (an M4A episode stays an `.m4a`, nothing is converted). Podcasts have no captions. If the feed publishes an SRT or VTT transcript in your language, it counts as the `manual` transcript; otherwise MacWhisper transcribes the episode, so don't set `macwhisper` to `never` for podcasts. `missing_any` doesn't apply to them, since a podcast never has automatic captions: it is refused under `[sources.podcast]`, and where it comes from `[transcription]` or `--macwhisper`, podcasts use `no_manual` instead.
- **Episodes that are left out.** An episode is skipped on purpose when:
  - its audio is not MP3 or M4A (WAV, OGG and the like aren't supported);
  - it needs a login (HTTP 401 or 403), as subscribers-only episodes do;
  - its audio is much shorter than the feed says (under half the size or length), which is usually a sample of a subscribers-only episode. The message gives both numbers, and `--allow-short-audio` turns the check off.

  The reason is shown as the run goes, listed in the run summary and saved in the episode's report as `skipped`. A left-out episode is not a failure, but it counts toward `--limit`. Later runs don't ask its host again (the run says `left out earlier`); `--retry`, `--allow-short-audio` or `--any-language` looks at it again. A title with a word such as `preview` or `trailer` only gets a warning. An episode that is too big for LingQ isn't left out: it is downloaded and can be [split into parts](splitting.md#splitting-episodes-that-are-too-big).
- **Subscriptions.** Shows that need a subscription have no public feed on Apple Podcasts, and the run says so and stops.
- **Language.** A show whose feed says it is in another language than `--language` stops the run before anything is downloaded; `--any-language` processes it anyway, with a warning. The feed's language is only trusted when it is a clear code such as `es` or `en-US`; a value like `Spanish` is treated as unknown. A YouTube video is checked on its own, from its audio and captions, and left out if it doesn't match.
- **Names.** The show's folder is named after the show, ending in a short code. Two episodes with the same title are told apart by their publish date, like `Title [2024-01-05]`.

Podcast lessons are uploaded to LingQ like any others, but without a video. Each gets a link to the episode's web page as its source instead (see [Uploading to LingQ](uploading.md#uploading-to-lingq)). Settings can differ between YouTube and podcasts; see [Settings for each source](settings.md#settings-for-each-source).

## Naming a direct audio link

A link to an audio file says nothing about the episode, so it is named by the title in the file's tags (read from its first 256 KB, so MP3 files, and M4A files whose tags come first), or else by the file's name. To choose the name, put it after the link in the URL list with ` |`: `https://example.org/audio/ep-12.mp3 | Episode 12: Title`. A title you give wins over the tags, and only applies to direct audio links.
