# Development and tests

The code is in the `immersion_extract/` package, in folders by job:

| Where | What it does |
| --- | --- |
| `commands/` | The commands. `cli.py` is the download command and the entry point, `command_line.py` defines its options and help, `urls.py` reads the URL list, `split_cli.py` is `split`, `upload_cli.py` is `upload` and `courses`, and `common.py` has what they share |
| `runs.py`, `url_runs.py`, `episode.py` | A playlist or batch run, a URL-list run, and one episode (its audio, transcripts and chosen SRT) |
| `config_ini.py`, `run_options.py` | Reading `config.ini`, and the choices that apply to one run |
| `history.py`, `counting.py` | What earlier runs left in a folder (reports, names, episode list), and counting a run's episodes and deciding which to skip |
| `sources/` | Where episodes come from. `__init__.py` says what a source has to provide and which source a link belongs to; `youtube.py` is YouTube; `podcast.py` is the podcast source, with `podcast_links.py`, `podcast_info.py` and `podcast_checks.py` (link kinds, what the feed and Apple say about an episode, what makes an episode unusable), `feeds.py`, `apple.py`, `fetch.py` and `shows.py` |
| `transcripts/` | `macwhisper.py` runs MacWhisper and reads its output; `subtitles.py`, `grouping.py` and `quality.py` read, join and check subtitles; `languages.py` has language codes and the per-language settings |
| `naming/` | `names.py` makes short, unique file names that fit LingQ's title limit; `renaming.py` gives a bulk run's files their final names at the end of the run |
| `lingq/` | Everything about LingQ: `api.py` talks to it; `reading.py` reads a folder into lessons; `course_target.py` finds the course; `planning.py` decides what to send; `upload.py` sends it; `after_import.py` adds links and checks what LingQ changed; `autoupload.py` uploads as part of a download run; `models.py` has the shared types |
| `splitting.py` | Splitting an episode that is too big for LingQ into parts |
| `limits.py` | What LingQ accepts (title, file, length and request sizes), in one place |
| `tools.py`, `files.py`, `errors.py` | Running and checking the external programs, and small shared helpers |

If you add an option to the program, add it to both tab-completion files (`completions/_immersion-extract` and `completions/immersion-extract.bash`); a test fails when they disagree with the program.

Format and check the code with [ruff](https://docs.astral.sh/ruff/) (its settings are in `pyproject.toml`):

```bash
ruff format . && ruff check .
```

To have this done for you on every commit, install the [pre-commit](https://pre-commit.com/) hook once (`pip install pre-commit && pre-commit install`). It formats the code and fixes what ruff can fix, using the same ruff version as CI. CI still checks the formatting, in case the hook was skipped.

Run the test suite from the project directory (in CI it is run as three groups of test files, listed in `.github/workflows/tests.yml`; add a new test file to a group there, by its dotted name such as `lingq.test_upload`, and `tests/test_workflow.py` fails if you forget). The test folders match the package folders; the tests that run a whole command end to end are in `tests/` itself, with the shared fakes (`fake_lingq.py`, `fake_podcast.py`, `fake_tool.py`) and `helpers.py`:

```bash
python3 -m unittest discover -s tests -v
```

Tests cover transcript parsing and grouping, settings and options (including each source's own settings), source priority, podcast feeds and Apple lookups (against local stand-ins, never the real services), feed transcripts, left-out episodes, both layouts, `--limit`, caching, input checking, failure handling, and the upload and courses commands. External tools are simulated in the workflow tests, and the upload tests talk to a small local stand-in for LingQ. The test setup removes `LINGQ_API_KEY` and points the API address at nothing, so no test can reach the real LingQ or use your key.
