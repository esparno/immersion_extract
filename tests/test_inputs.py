"""Unit tests for input checking, saved-state handling and error paths."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers
from helpers import profile_for

from immersion_extract import (
    config_ini,
    counting,
    errors,
    files,
    history,
    limits,
    run_options,
    tools,
)
from immersion_extract.commands import urls
from immersion_extract.naming import names as naming
from immersion_extract.sources import youtube
from immersion_extract.transcripts import grouping, languages, macwhisper, quality, subtitles


def options_for(language, config):
    """Options for a language, with the language settings in some config.ini text."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.ini"
        path.write_text(config, encoding="utf-8")
        profile = languages.resolve_profile(language, config_ini.load_settings(path).languages)
    return run_options.Options(
        language, [], False, None, "never", ("manual",), "srt", "bulk", profile=profile
    )


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def write(self, name, content):
        path = self.dir / name
        path.write_text(content, encoding="utf-8")
        return path


class UrlFileTests(TempDirTestCase):
    def test_comments_blank_lines_and_duplicates_are_ignored(self):
        path = self.write(
            "urls.txt",
            "﻿# my list\n\nhttps://youtube.com/watch?v=a\n  https://youtu.be/b  \n"
            "https://youtube.com/watch?v=a\n",
        )

        self.assertEqual(
            urls.read_url_entries(path),
            [("https://youtube.com/watch?v=a", None), ("https://youtu.be/b", None)],
        )

    def test_a_title_can_follow_a_link_after_a_bar(self):
        path = self.write(
            "urls.txt",
            "https://example.org/a.mp3 |  Mi  título \nhttps://example.org/b.mp3\n"
            "https://example.org/c.mp3 | \nhttps://example.org/a.mp3 | Otro\n",
        )

        self.assertEqual(
            urls.read_url_entries(path),
            [
                ("https://example.org/a.mp3", "Mi título"),
                ("https://example.org/b.mp3", None),
                ("https://example.org/c.mp3", None),
            ],
        )

    def test_a_link_with_a_bar_inside_it_is_not_split(self):
        path = self.write("urls.txt", "https://example.org/a|b.mp3\n")

        self.assertEqual(urls.read_url_entries(path), [("https://example.org/a|b.mp3", None)])

    def test_bad_files_are_reported(self):
        paths = [
            self.dir / "missing.txt",
            self.write("words.txt", "watch this video\n"),
            self.write("empty.txt", "# nothing here\n\n"),
        ]
        for path in paths:
            with self.subTest(path=path.name), self.assertRaises(errors.WorkflowError):
                urls.read_url_entries(path)

    def test_video_id_is_found_in_common_link_styles(self):
        links = {
            "https://www.youtube.com/watch?v=abc_123-XY&list=PL1": "abc_123-XY",
            "https://youtu.be/abc_123-XY?t=5": "abc_123-XY",
            "https://www.youtube.com/shorts/abc_123-XY": "abc_123-XY",
            "https://example.com/video": None,
        }
        for link, expected in links.items():
            with self.subTest(link=link):
                self.assertEqual(youtube.video_id_from_url(link), expected)


class MetadataTests(unittest.TestCase):
    def fetch(self, function, payload, *args):
        with patch.object(tools, "run", return_value=payload):
            return function(*args)

    def test_video_details_must_be_valid_for_one_video(self):
        bad = ["not json", json.dumps({"_type": "playlist", "id": "x"}), json.dumps({"title": "t"})]
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(errors.WorkflowError):
                self.fetch(youtube.get_info, payload, "https://youtu.be/x", [])

        info = self.fetch(youtube.get_info, json.dumps({"id": "x"}), "https://youtu.be/x", [])
        self.assertEqual(info["id"], "x")

    def test_playlist_entries_are_cleaned_and_deduplicated(self):
        payload = json.dumps(
            {
                "_type": "playlist",
                "entries": [
                    None,
                    {"id": "one", "title": "  First   video "},
                    {"id": "one", "title": "Again"},
                    {"id": "bad id!", "title": "Odd"},
                    {"title": "No id"},
                    {"id": "two"},
                ],
            }
        )

        _, entries = self.fetch(youtube.get_playlist_info, payload, "https://youtube.com/pl", [])

        self.assertEqual(
            entries,
            [
                {"id": "one", "title": "First video", "url": "https://www.youtube.com/watch?v=one"},
                {"id": "two", "title": "Video two", "url": "https://www.youtube.com/watch?v=two"},
            ],
        )

    def test_bad_playlists_are_reported(self):
        bad = [
            "not json",
            json.dumps({"_type": "video", "id": "x"}),
            json.dumps({"_type": "playlist", "entries": [None]}),
        ]
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(errors.WorkflowError):
                self.fetch(youtube.get_playlist_info, payload, "https://youtube.com/pl", [])

    def test_caption_track_fallbacks(self):
        vtt = [{"ext": "vtt"}]
        cases = [
            ({"subtitles": {"es-AR": vtt}}, "es", "es-AR"),  # any regional variant
            ({"subtitles": {"ES": vtt}}, "es", "ES"),  # case is ignored
            ({"subtitles": {"es": []}}, "es", None),  # a track with no files
            ({"subtitles": {}}, "es", None),
            ({"subtitles": ["es"]}, "es", None),
            ({}, "ko", None),
            ({"subtitles": {"ko-KR": vtt, "ko": vtt}}, "ko", "ko"),  # the plain code wins
        ]
        for info, language, expected in cases:
            with self.subTest(info=info):
                profile = profile_for(language)
                self.assertEqual(youtube.select_subtitle(info, profile, "manual"), expected)
        with self.assertRaises(errors.WorkflowError):
            youtube.select_subtitle({}, profile_for("ko"), "other")

    def test_titles_are_tidied_and_given_a_default(self):
        self.assertEqual(files.clean_title("  Two   words \n here ", "x"), "Two words here")
        self.assertEqual(files.clean_title("", "Fallback"), "Fallback")
        self.assertEqual(files.clean_title(None, "Fallback"), "Fallback")

    def test_folder_names_and_file_names_have_their_own_limits(self):
        self.assertEqual(len(files.slug("a" * 500)), files.MAX_NAME_LENGTH)
        title = "palabra " * 30
        taken = {"x": naming.shorten_title(title)}

        stem = history.choose_episode_stem("abc", title, taken)

        # The same title again is told apart by its video ID, and still fits.
        self.assertTrue(stem.endswith(" [abc]"))
        self.assertLessEqual(naming.byte_size(stem), limits.MAX_TITLE_BYTES)


class SavedStateTests(TempDirTestCase):
    def test_saved_json_must_be_readable_and_an_object(self):
        self.assertEqual(files.read_saved_json(self.dir / "none.json"), {})
        for name, content in (("bad.json", "{oops"), ("list.json", "[1]")):
            with self.subTest(name=name), self.assertRaises(errors.WorkflowError):
                files.read_saved_json(self.write(name, content))

    def test_filename_index_ignores_invalid_entries_and_rejects_corruption(self):
        path = self.write(
            "names.json", json.dumps({"ok1": "Fine", "bad id": "x", "ok2": 5, "ok3": "a/b"})
        )

        self.assertEqual(history.load_episode_names(path), {"ok1": "Fine"})
        self.assertEqual(history.load_episode_names(self.dir / "none.json"), {})
        with self.assertRaises(errors.WorkflowError):
            history.load_episode_names(self.write("corrupt.json", "[]"))

    def test_filename_that_cannot_be_made_unique_is_reported(self):
        names = {"x": "Title", "y": "Title [abc]"}

        with self.assertRaises(errors.WorkflowError):
            history.choose_episode_stem("abc", "Title", names)

    def test_codes_for_the_same_language_do_not_conflict(self):
        for saved, wanted in (("es", "es-MX"), ("es-419", "es"), ("pt-br", "pt-PT"), ("ko", "KO")):
            with self.subTest(saved=saved, wanted=wanted):
                history.check_language({"language": saved}, wanted, self.dir)

    def test_a_different_language_conflicts_unless_forced(self):
        saved = {"language": "ko"}

        with self.assertRaisesRegex(errors.WorkflowError, "--force"):
            history.check_language(saved, "es", self.dir)
        with self.assertRaisesRegex(errors.WorkflowError, "different --output-dir"):
            history.check_language(saved, "es-mx", self.dir)
        with patch("builtins.print") as printed:
            history.check_language(saved, "es", self.dir, force=True)  # no error
        self.assertIn("Switching", printed.call_args.args[0])
        with patch("builtins.print") as printed:
            history.check_language(
                saved, "ko-kr", self.dir, force=True
            )  # same language: no message
        printed.assert_not_called()
        history.check_language({}, "es", self.dir)  # a new folder has no language yet

    def test_already_processed_counts_the_same_language_under_another_code(self):
        done = {"status": "complete", "language": "es"}

        self.assertTrue(history.already_processed(done, "es-MX"))
        self.assertTrue(history.already_processed({**done, "language": "es-419"}, "es"))
        self.assertFalse(history.already_processed(done, "ko"))
        self.assertFalse(history.already_processed({"status": "complete"}, "es"))

    def test_a_variant_kept_separate_has_its_code_at_the_end_of_its_folder_name(self):
        separate = options_for("zh-hans", "[languages]\nseparate_variants = zh\n")
        together = options_for("pt-br", "[languages]\nseparate_variants = zh\n")

        self.assertEqual(history.folder_suffix(separate), "__zh-hans")
        self.assertEqual(history.folder_suffix(together), "")

    def test_language_and_old_layout_checks(self):
        history.check_language({}, "ko", self.dir)
        history.check_language({"language": "ko"}, "ko", self.dir)
        with self.assertRaises(errors.WorkflowError):
            history.check_language({"language": "ko"}, "es", self.dir)

        (self.dir / "Reports").mkdir()
        history.check_layout(self.dir, ("MP3",))
        with self.assertRaises(errors.WorkflowError):
            history.check_layout(self.dir, ("Reports",))

    def test_old_layout_is_recognized_only_by_files_a_video_title_cannot_make(self):
        # Folders and files a new-layout video could have if its title were "audio",
        # "Reports", "MP3", "ko" or "es".
        for name in ("Reports", "MP3", "ko", "es"):
            (self.dir / name).mkdir()
        (self.dir / "audio.mp3").write_text("x")

        history.check_layout(self.dir, history.OLD_VIDEO_MARKERS)
        history.check_layout(self.dir, history.OLD_PLAYLIST_MARKERS)

        (self.dir / "youtube_url.txt").write_text("x")
        (self.dir / "Reports" / "_playlist_config.json").write_text("{}")
        with self.assertRaises(errors.WorkflowError):
            history.check_layout(self.dir, history.OLD_VIDEO_MARKERS)
        with self.assertRaises(errors.WorkflowError):
            history.check_layout(self.dir, history.OLD_PLAYLIST_MARKERS)

    def options(self, **more):
        return run_options.Options(
            "ko", [], False, None, "never", ("manual",), "srt", "bulk", **more
        )

    def test_the_skip_and_limit_rules_are_the_same_for_every_kind_of_run(self):
        options = self.options(limit=2)
        forced = run_options.Options(
            "ko", [], True, None, "never", ("manual",), "srt", "bulk", limit=2
        )
        tally = counting.Tally()

        self.assertEqual(counting.choose_action(tally, options, True, "a"), "skip")
        self.assertEqual(tally.skipped, 1)
        self.assertEqual(counting.choose_action(tally, options, False, "b"), "run")
        tally.processed = 2
        self.assertEqual(counting.choose_action(tally, options, False, "c"), "stop")
        # A forced run doesn't skip finished videos, but still stops at the limit.
        self.assertEqual(counting.choose_action(tally, forced, True, "d"), "stop")

    def test_without_a_limit_finished_videos_are_still_skipped_and_nothing_stops_the_run(self):
        options = self.options(limit=None)
        tally = counting.Tally()
        tally.processed = 500

        self.assertEqual(counting.choose_action(tally, options, True, "a"), "skip")
        self.assertEqual(counting.choose_action(tally, options, False, "b"), "run")

    def test_a_rebuild_skips_nothing_but_still_stops_at_the_limit(self):
        rebuild = self.options(rebuild=True, limit=1)
        tally = counting.Tally()

        self.assertEqual(counting.choose_action(tally, rebuild, True, "a"), "run")
        tally.processed = 1
        self.assertEqual(counting.choose_action(tally, rebuild, True, "b"), "stop")

    def test_a_forced_run_without_a_limit_skips_nothing(self):
        forced = run_options.Options("ko", [], True, None, "never", ("manual",), "srt", "bulk")

        self.assertEqual(counting.choose_action(counting.Tally(), forced, True, "a"), "run")

    def test_already_processed_depends_on_status_language_and_retry(self):
        failed = {"status": "failed", "language": "ko"}

        self.assertTrue(history.already_processed({"status": "complete", "language": "ko"}, "ko"))
        self.assertTrue(history.already_processed(failed, "ko"))
        self.assertFalse(history.already_processed(failed, "ko", retry=True))
        self.assertFalse(history.already_processed(failed, "es"))
        self.assertFalse(
            history.already_processed({"status": "processing", "language": "ko"}, "ko")
        )
        self.assertFalse(history.already_processed({}, "ko"))

    def test_a_left_out_episode_counts_as_processed_unless_it_is_to_be_looked_at_again(self):
        left_out = {"status": "skipped", "language": "ko"}

        self.assertTrue(history.already_processed(left_out, "ko"))
        self.assertTrue(history.already_processed(left_out, "ko", retry=False, only_complete=True))
        self.assertFalse(history.already_processed(left_out, "ko", recheck_left_out=True))
        self.assertFalse(history.already_processed(left_out, "es"))  # another language: not done

    def test_options_say_when_left_out_episodes_are_looked_at_again(self):
        for more, expected in (
            ({}, False),
            ({"retry": True}, True),
            ({"any_language": True}, True),
            ({"allow_short_audio": True}, True),
            ({"rebuild": True}, False),  # --rebuild goes through the skip rule instead
        ):
            with self.subTest(more):
                forced = run_options.Options(
                    "ko", [], False, None, "never", ("manual",), "srt", "bulk", **more
                )
                self.assertEqual(forced.recheck_left_out, expected)

    def test_without_a_limit_only_complete_episodes_count_as_processed(self):
        done = {"status": "complete", "language": "ko"}
        partial = {"status": "partial", "language": "ko"}
        failed = {"status": "failed", "language": "ko"}

        self.assertTrue(history.already_processed(done, "ko", only_complete=True))
        self.assertFalse(history.already_processed(partial, "ko", only_complete=True))
        self.assertFalse(history.already_processed(failed, "ko", only_complete=True))
        self.assertTrue(history.already_processed(partial, "ko"))  # with a limit they still count


class TranscriptErrorTests(unittest.TestCase):
    def test_srt_problems(self):
        with self.assertRaises(errors.WorkflowError):
            subtitles.parse_srt("1\nno timing here\n")
        # A cue that is only a sound marker disappears, leaving the others.
        source = (
            "1\n00:00:01,000 --> 00:00:02,000\n[music]\n\n2\n00:00:03,000 --> 00:00:04,000\nHola\n"
        )
        self.assertEqual(
            subtitles.parse_srt(source, cleanup=profile_for("es").cleanup),
            [{"start": 3000, "end": 4000, "text": "Hola"}],
        )
        with self.assertRaises(errors.WorkflowError):
            subtitles.parse_srt(
                "1\n00:00:01,000 --> 00:00:02,000\n[music]\n", cleanup=profile_for("es").cleanup
            )  # nothing spoken

    def test_macwhisper_json_problems(self):
        bad = [
            {},
            {"segments": []},
            {"segments": ["text"]},
            {"segments": [{"start": "soon", "end": 5, "text": "x"}]},
            {"segments": [{"start": 1, "text": "x"}]},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(errors.WorkflowError):
                subtitles.parse_macwhisper_json(data)

    def test_grouping_and_audit_refuse_inconsistent_input(self):
        cues = [{"start": 0, "end": 1000, "text": "Hola"}]
        self.assertEqual(grouping.group_macwhisper_cues(cues, profile_for("fr")), cues)
        with self.assertRaises(errors.WorkflowError):
            subtitles.validate_cues([])
        other = subtitles.render_srt([{"start": 0, "end": 1000, "text": "Adios"}])
        with self.assertRaises(errors.WorkflowError):
            quality.audit(cues, other)

    def test_overlong_cues_are_counted(self):
        cues = [
            {"start": 0, "end": 3000, "text": "short"},
            {"start": 0, "end": 12000, "text": "too long in time"},
            {"start": 0, "end": 1000, "text": "x" * 200},
        ]

        self.assertEqual(grouping.count_overlong_cues(cues, profile_for("es")), 2)


class ToolTests(TempDirTestCase):
    def test_only_the_tools_a_run_needs_are_checked(self):
        with (
            patch("shutil.which", return_value=None),
            self.assertRaises(errors.WorkflowError) as caught,
        ):
            tools.ensure_tools(["ffprobe", "yt-dlp"])

        message = str(caught.exception)
        self.assertIn("ffprobe, yt-dlp", message)
        self.assertNotIn("ffmpeg,", message)
        self.assertTrue(message.endswith("brew install ffmpeg yt-dlp"))

    def test_nothing_is_said_when_the_tools_are_there(self):
        with patch("shutil.which", return_value="/usr/bin/x"):
            tools.ensure_tools(["ffprobe", "yt-dlp", "ffmpeg"])
            tools.ensure_tools([])

    def failing_tool(self, name, path):
        """A program of this name that always fails, with `path` as the only place to look."""
        tool = self.dir / name
        tool.write_text("#!/bin/sh\nexit 1\n")
        tool.chmod(0o755)
        return patch.dict("os.environ", {"PATH": f"{self.dir}:{path}"})

    def test_a_failing_yt_dlp_without_deno_says_deno_may_be_the_cause(self):
        with (
            self.failing_tool("yt-dlp", "/usr/bin:/bin"),
            self.assertRaisesRegex(errors.WorkflowError, "Deno was not found") as caught,
        ):
            tools.run(["yt-dlp"])

        self.assertIn("brew install deno", str(caught.exception))
        with (
            self.failing_tool("yt-dlp", "/usr/bin:/bin"),
            self.assertRaisesRegex(errors.WorkflowError, "Deno was not found"),
        ):
            tools.run(["yt-dlp"], capture=True)

    def test_a_failing_yt_dlp_with_deno_installed_has_no_such_hint(self):
        (self.dir / "deno").write_text("#!/bin/sh\n")
        (self.dir / "deno").chmod(0o755)
        with (
            self.failing_tool("yt-dlp", "/usr/bin:/bin"),
            self.assertRaises(errors.WorkflowError) as caught,
        ):
            tools.run(["yt-dlp"])

        self.assertNotIn("Deno", str(caught.exception))

    def test_another_failing_tool_gets_no_deno_hint(self):
        with (
            self.failing_tool("ffmpeg", "/usr/bin:/bin"),
            self.assertRaises(errors.WorkflowError) as caught,
        ):
            tools.run(["ffmpeg"])

        self.assertNotIn("Deno", str(caught.exception))

    def test_failing_and_missing_commands_are_reported(self):
        with self.assertRaisesRegex(errors.WorkflowError, "Command failed .3"):
            tools.run([sys.executable, "-c", "import sys; sys.exit(3)"])
        script = "import sys; sys.stderr.write('boom'); sys.exit(2)"
        with self.assertRaisesRegex(errors.WorkflowError, "boom"):
            tools.run([sys.executable, "-c", script], capture=True)
        with self.assertRaisesRegex(errors.WorkflowError, "Missing command"):
            tools.run(["no-such-command-xyz"])

    def test_unreadable_audio_length_is_not_fatal(self):
        with patch.object(tools, "run", side_effect=errors.WorkflowError("no ffprobe")):
            self.assertIsNone(tools.audio_duration_ms(self.dir / "a.mp3"))
        with patch.object(tools, "run", return_value="N/A"):
            self.assertIsNone(tools.audio_duration_ms(self.dir / "a.mp3"))

    def test_downloads_that_produce_nothing_are_reported(self):
        with patch.object(tools, "run", return_value=""):
            with self.assertRaisesRegex(errors.WorkflowError, "without audio.mp3"):
                youtube.download_mp3("https://youtu.be/x", self.dir, [], "x.mp3")
            with self.assertRaisesRegex(errors.WorkflowError, "no usable .srt"):
                youtube.download_youtube_subtitles("u", "es", self.dir, [], "manual", "x.srt")
        with self.assertRaises(errors.WorkflowError):
            youtube.download_youtube_subtitles("u", "es", self.dir, [], "other", "x.srt")

    def transcribe_with(self, output_name, returncode=0, messages="", content=None, stem="clip"):
        """Run transcribe() with a fake mw that writes `content` and returns the given result."""

        def fake_run_mw(command):
            if content is not None:
                Path(command[command.index("--output") + 1]).write_text(content, encoding="utf-8")
            return returncode, messages

        with (
            patch("shutil.which", return_value="/bin/mw"),
            patch.object(macwhisper, "run_mw", fake_run_mw),
        ):
            macwhisper.transcribe(self.dir / f"{stem}.mp3", self.dir / output_name, None, "es")

    def test_macwhisper_failures_are_reported(self):
        with (
            patch("shutil.which", return_value=None),
            self.assertRaisesRegex(errors.WorkflowError, "isn.t installed"),
        ):
            macwhisper.transcribe(self.dir / "a.mp3", self.dir / "a.srt", None, "es")
        with self.assertRaisesRegex(errors.WorkflowError, "no transcript"):
            self.transcribe_with("out.srt")
        with self.assertRaisesRegex(errors.WorkflowError, "invalid JSON"):
            self.transcribe_with("out.json", content="not json")
        with self.assertRaisesRegex(errors.WorkflowError, "format = srt"):
            self.transcribe_with("out.json", returncode=1, messages="crashed")

    def test_pro_errors_are_recognized_but_not_confused_with_titles(self):
        with self.assertRaises(errors.ProRequiredError) as caught:
            self.transcribe_with("out.srt", returncode=1, messages="This model requires Pro")
        self.assertIn("free model", str(caught.exception))

        # The episode's title is printed by mw and may contain the word "Pro".
        with self.assertRaises(errors.WorkflowError) as caught:
            self.transcribe_with(
                "out.json",
                returncode=1,
                messages="Transcribing My Pro Tips.mp3",
                stem="My Pro Tips",
            )
        self.assertNotIsInstance(caught.exception, errors.ProRequiredError)

    def test_a_good_transcript_is_saved_and_leaves_no_partial_file(self):
        srt = "1\n00:00:00,000 --> 00:00:01,000\nHola\n"

        self.transcribe_with("ok.srt", content=srt)

        self.assertEqual((self.dir / "ok.srt").read_text(encoding="utf-8"), srt)
        self.assertEqual(list(self.dir.glob("*.partial*")), [])

    def test_unreadable_saved_transcript_json_is_reported(self):
        path = self.write("macwhisper.json", "{not json")

        with self.assertRaises(errors.WorkflowError):
            macwhisper.read_transcript(path)


class CommandLineErrorTests(helpers.FakeToolsTestCase):
    def test_playlist_and_url_file_together_are_refused(self):
        result = self.run_script(self.write_urls("both"), "--pl", "https://example.com/p", expect=2)

        self.assertIn("not both", result.stderr)

    def test_a_bad_url_file_stops_before_anything_is_created(self):
        bad = self.root / "bad.txt"
        bad.write_text("not a link\n")

        result = self.run_script(bad, expect=2)

        self.assertIn("Expected a web link to an episode", result.stderr)
        self.assertFalse(self.out.exists())

    def test_help_describes_the_current_output(self):
        result = self.run_script("--help")

        self.assertIn("SRT", result.stdout)
        self.assertNotIn("TXT", result.stdout)

    def test_ctrl_c_stops_with_a_message_instead_of_a_traceback(self):
        self.env["FAKE_HANG"] = "1"
        process = subprocess.Popen(
            [*self.command, str(self.write_urls("both")), "--output-dir", str(self.out)],
            cwd=self.script_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env,
            # A test started as a background job has Ctrl+C ignored, and would pass that on.
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.kill)
        for _ in range(100):  # wait until the script is waiting on the fake yt-dlp
            if self.log.exists() and self.log.read_text():
                break
            time.sleep(0.1)
        time.sleep(0.3)

        os.kill(process.pid, signal.SIGINT)
        _, stderr = process.communicate(timeout=15)

        self.assertEqual(process.returncode, 130)
        self.assertIn("Run the same command again", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_a_missing_url_file_is_reported(self):
        result = self.run_script(self.root / "nope.txt", expect=2)

        self.assertIn("not found", result.stderr)

    def test_a_link_that_is_not_a_playlist_is_refused(self):
        result = self.run_script("--pl", "https://youtube.com/watch?v=both", expect=2)

        self.assertIn("playlist", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
