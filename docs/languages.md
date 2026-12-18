# Languages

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
