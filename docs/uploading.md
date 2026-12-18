# Uploading to LingQ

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

## Which course

- **A playlist, or a URL list in the bulk layout:** the course is named after the playlist or batch, exactly as its title reads when it fits in 60 bytes, and shortened like the file names when it doesn't. `--course-name` uses a name you choose instead.
- **A URL list in the episode layout:** it has no name of its own, so `--course-name` or `--course-id` is required when uploading.
- **Either way:** a name is matched exactly against your own courses, ignoring capitals and extra spaces. If you have one with that name, the lessons are added to it, and if not, a new course is made. Two courses with the same name stop the run with a list of their numbers, and you choose one with `--course-id`.
- **By number:** `--course-id` uses that course, and stops if it doesn't exist. `courses` lists yours:

```bash
immersion-extract courses --language es
immersion-extract courses "test upload"
# 3005692  test upload course
```

## What is uploaded

- **Only this run's episodes.** Add `--upload-all` to also upload episodes from earlier runs, first, before this run's downloads. It turns uploading on by itself.
- **Nothing is remembered on your computer.** The course itself says what is there: a lesson whose title is already in the course is skipped, with a message naming it as it goes and one line at the end saying how many were skipped. Only lessons that really weren't uploaded are listed at the end, each with the reason. Delete a lesson in LingQ, and the next run sends it again. A lesson already there without its video gets just the video.
- **Titles and order.** A lesson is titled by its file name and added in playlist order (LingQ adds new lessons to the end of an existing course). If a lesson's title is taken in the course by a different video, it is sent as `Title [videoID]`.
- **Video or source link on each lesson.** LingQ's import has no place for a link, so after the upload each lesson is updated with it. A YouTube lesson gets its video, which LingQ shows with the lesson. A podcast lesson gets the address of the episode's web page as its source (the Apple Podcasts page, or the audio address for a direct link). The links come from `episodes.txt` (`playlist_episodes.txt` in folders made by older versions). A lesson with no link is still uploaded, and one already in the course without its link just gets the link. If LingQ refuses a source link, the rest of that run's source links aren't tried. A lesson LingQ is still processing is tried again for up to about five minutes in all, then reported; a link that still can't be added is listed, and the next run adds it. In a course with two lessons of exactly the same title, those two get no link, since they can't be told apart.
- **Long lessons.** LingQ cuts any lesson at about 6,000 words and names the parts `1: Title`, `2: Title`. Those numbers are LingQ's part numbers, not episode numbers (`2: 10. La Guerra Fría` is part 2 of `10. La Guerra Fría`). The tool treats the parts as the lesson: it doesn't send it again and it puts the link on every part. The run says when LingQ did this. LingQ makes the parts one after another, so the tool reads the course again for up to about a minute until they have all appeared. A lesson that still shows only its first part is noted, and a later `--upload-all` adds the link to the rest.
- **Notes from LingQ.** If LingQ splits a lesson, or gives it a different title than the one sent, the upload summary lists it under "Notes from LingQ". For a changed title the tool renames the lesson back (found by the number LingQ gave it) so a later run recognizes it; if the rename is refused, the note says so. It never renames the parts of a split lesson. LingQ's library pages can keep showing the old title for a while, so the tool waits up to about a minute and, if needed, renames the lesson away and back to refresh it. A note says if it still hadn't caught up.
- **How it ends.** Each upload ends with an "Upload summary" and a last line: `Success: 14 lessons uploaded to "Temporada I" (course 3005921).`, `Nothing new to upload: everything was already in the course.`, or `Finished with problems: N could not be done (listed above).` In a download run these lines go inside the "Run summary", except for the earlier episodes of `--upload-all`, which have a summary of their own. If lessons of the folder are in the course without their link, one more line says how many and to run `--upload-all` to add them. The exit status is non-zero when there were problems, including a lesson that was too big to send.
- **Requests.** Lessons go in requests of up to 195 MB, one request at a time (LingQ's servers refuse requests of about 200 MB or more, with an HTTP 413 error). A lesson too big for one request is not sent and is listed as a problem. A request that is too large says so and names the setting to lower.
- **Failures never undo downloads.** If an upload fails after the run has started, the downloads stay, the failure is listed, and the exit status is non-zero. Run the same command again, or `upload`, to carry on.
- **Not uploaded:** episodes that failed or have no SRT, and a folder whose files still have names waiting to be shortened (finish the download run first).
- Lessons are private. Test with `--dry-run`, then with a few episodes on a course you can delete.

## Options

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
