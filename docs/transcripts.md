# Transcript handling and quality checks

| Source | Handling |
| --- | --- |
| Manual YouTube captions | Saved as downloaded; cue boundaries are kept in the SRT. |
| Automatic YouTube captions | Saved as downloaded; imported only according to `priority`. |
| MacWhisper | Saved as SRT, or as JSON with speaker detection (Pro), and regrouped for study. |

Caption selection prefers the requested language and then matching regional variants (for example, `es-419` or `es-MX`); see [Languages](languages.md#languages) to choose which variant. It does not translate the audio. Automatic captions may be inaccurate; in the bulk layout, `report.json` lists the episodes that use them.

MacWhisper grouping combines adjacent segments (from the same speaker, when known), preferring sentence endings, pauses and punctuation. It targets roughly five-second cues, with ordinary upper limits of eight seconds and a number of characters that depends on the language (90 for Korean, 120 for Spanish and most others; see [Languages](languages.md#languages)). A short sentence tail can extend the duration limit by up to 1.5 seconds. A single overly long segment is retained rather than divided using invented timestamps. Small timing glitches in MacWhisper output (up to two seconds out of order, or zero-length segments) are repaired without reordering any words; larger errors fail the transcript.

The script removes subtitle markup, speaker labels and standalone non-speech markers (such as `[music]`). It does not correct grammar, paraphrase or remove repeated words.

The built-in checks validate cue timing and that the SRT matches the transcript. Reports also flag very large lessons (over about 6,000 words), transcripts that start late or end early, and overlong cues. These checks do **not** measure transcription accuracy, so review important lessons yourself.
