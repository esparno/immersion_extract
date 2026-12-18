# Splitting episodes that are too big

LingQ refuses audio files over 200 MB, and audio longer than 120 minutes however small the file is. An episode like that is still downloaded and transcribed as usual; the `split` command (or `--split` in a download run) cuts it into parts that LingQ accepts.

```bash
immersion-extract split 'My Playlist__PLAYLIST_ID'
```

- **When it splits.** An episode over the size limit (190 MB by default; `max_audio_mb` under `[split]` or `--max-mb` can lower it, but never above LingQ's 200 MB) or longer than 115 minutes (LingQ's limit is 120) is cut into the fewest equal parts that fit both.
- **How it cuts.** At the gaps between subtitles, so no sentence is cut in half and no new transcript is needed. The audio is copied, not re-encoded, so it is quick and nothing is lost. An episode with no SRT, or with no gap to cut at, can't be split, and the command says so.
- **Names.** The parts are named like the episode with the number at the end: `Episode Title (1-3)`, `Episode Title (2-3)`. The episode's name is shortened first, so the whole title still fits LingQ's 60 bytes, and the numbers are padded when there are ten or more, so the parts sort in order.
- **Where the files go.** In the bulk layout the parts are put in `LingQ_Bulk_Import/` with the other pairs, and the original moves to the episode's folder in `Extras/`, so everything left in the folder can be imported. In the episode layout the parts are in a `parts` folder beside the original. A small file, `parts.json`, in the episode's `Extras` folder says which parts it was split into.
- **Safe to run again.** Episodes that fit, and episodes already split, are left alone. If the audio was downloaded again, or `max_audio_mb` was lowered so that the parts no longer fit, the episode is split again and the old parts are removed.
- **With a download run.** Add `--split`, or set `split_bulk` or `split_episode` to `yes` under `[split]`, to split after transcribing, and before uploading when that is on too: download, transcribe, split, upload. Nothing is split unless you turn it on, since not everyone is downloading for LingQ.
- **The upload sends the parts.** A split episode is uploaded as its parts, in order, each with the episode's link; the original isn't sent. A run skips the download of an episode whose parts are all in the course, and says `upload complete`.
- **Not split.** An episode over 200 MB that wasn't split is left out of the upload with a note to run `split`. One that is too long is refused by LingQ, and the failure says the same.

| Option | What it does | Default |
| --- | --- | --- |
| `FOLDER` | The folder of a playlist or batch run, the folder of one episode from a URL-list run, or a folder's name inside the output folder | Required |
| `--max-mb MB` | Split audio over this size, in megabytes; at most 200 | `max_audio_mb` under `[split]`, else 190 |
| `--output-dir DIR` | Where to look for a folder given by name | `config.ini` setting |
