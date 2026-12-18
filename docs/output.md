# Output and LingQ import

The layout setting chooses between two arrangements. Playlists default to `bulk` and URL lists to `episode`.

## Bulk layout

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

## Episode layout

```text
Video Title__VIDEO_ID/
├── Video Title.mp3
├── Video Title.srt
├── info.txt             # title and URL
└── Extras/              # original captions, MacWhisper output and details
```

For a playlist in episode layout, each video's folder is inside the playlist folder, beside `episodes.txt` and `report.json`.

Changing the layout and rerunning treats the videos as new, so they will be downloaded and transcribed again.

## File names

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

Or send a bulk folder to LingQ with the [upload command](uploading.md#uploading-to-lingq). Nothing is uploaded unless you run it.
