# Rerunning, recovering and troubleshooting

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

Check that the JavaScript runtime and EJS solver are available (when Deno isn't installed, a failing yt-dlp says so); see the [yt-dlp EJS guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Test a failing video by itself, with diagnostics enabled:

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

Confirm the dependencies in the installation section, especially `mw version`. A run says at the start if `mw` isn't installed: it stops when `macwhisper = always` and otherwise goes on, and each episode that needs transcribing then fails with the same message. Check the model ID, downloaded model, the `format` setting (`json` needs Pro) and CLI permissions. A missing or failing MacWhisper CLI is reported when transcription is attempted; the initial tool check only covers yt-dlp, ffmpeg and ffprobe.

### Missing manual or automatic captions

Not every video has captions in the requested language. Missing tracks are normal. If YouTube lists a track but the download fails, consult the episode report and rerun after resolving the underlying error. The next source in your `priority` setting is used instead.

### A podcast episode was left out

The run says why, as `SKIPPED: reason`, and the reason is saved as `skip_reason` in the episode's `report.json`. A login or "much shorter than the feed says" message usually means the episode is for subscribers, which isn't supported. For a language message, check `--language`, or use `--any-language` if the feed's language setting is simply wrong. Fix the cause and rerun with `--retry`: left-out episodes are otherwise not asked about again. If the preview message's numbers show the feed is wrong, `--allow-short-audio` keeps them.

### Large playlists or interrupted runs

Episodes are processed one at a time. If errors repeat, fix the issue, test one video and rerun the same playlist; existing successful artifacts can be reused.
