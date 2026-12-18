"""End-to-end tests for URL-list mode, with external tools faked."""

import json
import tempfile
import unittest
from pathlib import Path

from helpers import FakeToolsTestCase

from immersion_extract import limits
from immersion_extract.naming import names as naming

STEM = "Mi Historia 오늘의 이야기"
LONG_TITLE_STEMS = {
    "Podcast de Historia y Cultura. La conquista de Tenochtitlan",
    "Podcast de Historia y Cultura. El virreinato de la Nueva",
    "Podcast de Historia y Cultura. La independencia",
}


class SingleVideoTestCase(FakeToolsTestCase):
    def video_folder(self, video_id):
        return next(self.out.glob(f"*__{video_id}"))

    def report(self, video_id):
        return self.read_json(self.video_folder(video_id) / "Extras" / "report.json")

    def srt(self, video_id):
        return (self.video_folder(video_id) / f"{STEM}.srt").read_text(encoding="utf-8")


class SingleVideoTests(SingleVideoTestCase):
    def test_episode_folder_holds_a_matching_pair_and_extras(self):
        self.run_script(self.write_urls("both"))

        folder = self.video_folder("both")
        self.assertEqual(
            sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file()),
            [
                "Extras/auto.srt",
                "Extras/auto.track",
                "Extras/manual.srt",
                "Extras/manual.track",
                "Extras/report.json",
                f"{STEM}.mp3",
                f"{STEM}.srt",
                "info.txt",
            ],
        )
        self.assertEqual(self.report("both")["status"], "complete")
        self.assertEqual(self.report("both")["import_source"], "manual")
        self.assertIn("MANUAL:", self.srt("both"))

    def test_only_audio_is_downloaded(self):
        self.run_script(self.write_urls("both"))

        (download,) = self.calls("yt-dlp", "--extract-audio")
        self.assertIn("bestaudio[format_note*=original]/bestaudio/best", download)
        self.assertIn("--audio-format", download)
        self.assertTrue(all("--no-playlist" in call for call in self.calls("yt-dlp")))
        self.assertEqual(self.calls("ffmpeg"), [])

    def test_rerun_reuses_files_and_force_retranscribes(self):
        urls = self.write_urls("missing")
        self.run_script(urls)
        first_run = len(self.calls())

        self.run_script(urls)
        for call in self.calls()[first_run:]:
            self.assertNotEqual(call[0], "mw")
            self.assertNotIn("--extract-audio", call)
            self.assertNotIn("--skip-download", call)

        self.run_script(urls, "--force")
        self.assertEqual(len(self.calls("mw")), 2)

    def test_info_file_has_title_and_url_and_is_refreshed(self):
        url = "https://youtube.com/watch?v=both&list=PLabc&index=3"
        urls = self.root / "urls.txt"
        urls.write_text(url + "\n")
        expected = f"Title: Mi Historia / 오늘의 이야기\nURL: {url}\n"

        self.run_script(urls)
        info = self.video_folder("both") / "info.txt"
        self.assertEqual(info.read_text(encoding="utf-8"), expected)

        info.write_text("out of date", encoding="utf-8")
        self.run_script(urls, "--rebuild")
        self.assertEqual(info.read_text(encoding="utf-8"), expected)

    def test_default_url_file_is_read_from_beside_the_script(self):
        (self.script_dir / "episode_urls.txt").write_text("https://youtube.com/watch?v=both\n")

        result = self.run_script()

        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())
        self.assertNotIn("Note: reading", result.stdout)

    def test_the_old_default_file_name_still_works_with_a_note_about_the_new_one(self):
        (self.script_dir / "youtube_urls.txt").write_text("https://youtube.com/watch?v=both\n")

        result = self.run_script()

        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())
        self.assertIn(
            "Note: reading youtube_urls.txt, which is now called episode_urls.txt", result.stdout
        )

    def test_the_new_file_name_wins_when_both_exist(self):
        (self.script_dir / "youtube_urls.txt").write_text("https://youtube.com/watch?v=auto\n")
        (self.script_dir / "episode_urls.txt").write_text("https://youtube.com/watch?v=both\n")

        result = self.run_script()

        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())
        self.assertFalse((self.out / f"{STEM}__auto").exists())
        self.assertNotIn("Note: reading", result.stdout)

    def test_without_any_default_file_the_error_names_the_new_one(self):
        result = self.run_script(expect=2)

        self.assertIn("episode_urls.txt", result.stderr)

    def test_browser_cookie_options(self):
        urls = self.write_urls("both")
        cases = [
            ((), "chrome"),
            (("-b", "safari"), "safari"),
            (("--browser", "firefox"), "firefox"),
            (("--no-browser-cookies",), None),
        ]
        for options, browser in cases:
            with self.subTest(options=options):
                self.log.unlink(missing_ok=True)
                self.run_script(urls, "--force", *options)  # the same video, so don't skip it

                yt_dlp_calls = self.calls("yt-dlp")
                self.assertTrue(yt_dlp_calls)
                for call in yt_dlp_calls:
                    if browser is None:
                        self.assertNotIn("--cookies-from-browser", call)
                    else:
                        self.assertEqual(call[call.index("--cookies-from-browser") + 1], browser)

    def test_a_video_whose_details_fail_does_not_stop_the_others(self):
        self.env["FAKE_METADATA_FAIL"] = "v=manual"

        result = self.run_script(self.write_urls("manual", "both"), expect=1)

        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())
        self.assertIn("1 succeeded; 1 failed", result.stdout)

    def test_overlong_subtitles_are_kept_and_flagged(self):
        self.env["FAKE_MW_LONG"] = "1"

        self.run_script(self.write_urls("missing"))

        warnings = self.report("missing")["sources"]["macwhisper"]["qa"]["warnings"]
        self.assertTrue(any("exceed grouping limits" in w for w in warnings))
        self.assertIn("Una frase muy larga.", self.srt("missing"))

    def test_a_failed_audio_download_is_reported_and_the_others_continue(self):
        self.env["FAKE_AUDIO_FAIL"] = "v=manual"

        result = self.run_script(self.write_urls("manual", "both"), expect=1)

        self.assertIn("Requested format is not available", result.stderr)
        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())
        self.assertEqual(self.report("manual")["status"], "failed")

    def test_long_titles_give_short_file_names_in_both_layouts(self):
        self.env["FAKE_LONG_TITLES"] = "1"
        urls = self.write_urls("both", "auto", "missing")

        self.run_script(urls)
        episode_stems = set()
        for folder in self.out.iterdir():
            for file in folder.iterdir():
                if file.suffix in (".mp3", ".srt"):
                    episode_stems.add(file.stem)
                    self.assertLessEqual(naming.byte_size(file.stem), limits.MAX_TITLE_BYTES)
        self.assertEqual(episode_stems, LONG_TITLE_STEMS)

        self.out = self.root / "bulk"
        self.run_script(urls, "--layout", "bulk")
        pairs = next(self.out.iterdir()) / "LingQ_Bulk_Import"
        self.assertEqual({f.stem for f in pairs.glob("*.mp3")}, LONG_TITLE_STEMS)
        self.assertEqual({f.stem for f in pairs.glob("*.srt")}, LONG_TITLE_STEMS)

    def test_old_layout_folder_is_left_untouched(self):
        folder = self.out / "Earlier__both"
        folder.mkdir(parents=True)
        (folder / "youtube_url.txt").write_text("Title: Earlier\nURL: x\n")

        result = self.run_script(self.write_urls("both", "manual"), expect=1)

        self.assertIn("old layout", result.stderr)
        self.assertEqual([f.name for f in folder.iterdir()], ["youtube_url.txt"])
        self.assertTrue((self.video_folder("manual") / f"{STEM}.srt").is_file())

    def test_refuses_a_second_language_in_the_same_folder(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")
        before = self.srt("both")

        result = self.run_script(urls, "--language", "es", expect=1)

        self.assertIn("already contains ko transcripts", result.stderr)
        self.assertEqual(self.srt("both"), before)


class TranscriptSettingTests(SingleVideoTestCase):
    def test_macwhisper_setting_controls_when_it_runs(self):
        # Videos, by their captions, that each setting should transcribe.
        expected = {
            "always": {"both", "manual", "auto", "missing"},
            "no_manual": {"auto", "missing"},
            "missing_any": {"manual", "auto", "missing"},
            "never": set(),
        }
        urls = self.write_urls("both", "manual", "auto", "missing")
        for mode, transcribed in expected.items():
            with self.subTest(mode=mode):
                self.out = self.root / mode
                # With "never", the video without captions ends up with no SRT.
                self.run_script(urls, "--macwhisper", mode, expect=int(mode == "never"))

                for video_id in ("both", "manual", "auto", "missing"):
                    saved = self.video_folder(video_id) / "Extras" / "macwhisper.srt"
                    self.assertEqual(saved.is_file(), video_id in transcribed, video_id)

    def test_failed_caption_download_counts_as_missing(self):
        self.env["FAKE_MANUAL_FAIL"] = "1"

        self.run_script(self.write_urls("manual"), expect=1)

        self.assertEqual(len(self.calls("mw")), 1)
        self.assertEqual(self.report("manual")["import_source"], "macwhisper")
        self.assertEqual(self.report("manual")["status"], "partial")

    def test_priority_change_swaps_the_srt_without_new_transcription(self):
        urls = self.write_urls("both")
        self.write_config(transcription={"macwhisper": "always"})
        self.run_script(urls)
        self.assertIn("MANUAL:", self.srt("both"))

        self.write_config(
            transcription={"macwhisper": "never"}, **{"import": {"priority": "macwhisper, manual"}}
        )
        self.run_script(urls, "--rebuild")

        self.assertEqual(self.report("both")["import_source"], "macwhisper")
        self.assertIn("I think so", self.srt("both"))
        self.assertEqual(len(self.calls("mw")), 1)

    def test_auto_captions_are_the_last_resort(self):
        self.run_script(self.write_urls("auto"), "--macwhisper", "never")

        self.assertEqual(self.report("auto")["import_source"], "auto")
        self.assertIn("AUTOMATIC:", self.srt("auto"))

    def test_source_left_out_of_priority_is_never_imported(self):
        self.write_config(**{"import": {"priority": "manual, macwhisper"}})

        self.run_script(self.write_urls("auto"), "--macwhisper", "never", expect=1)

        folder = self.video_folder("auto")
        self.assertTrue((folder / "Extras" / "auto.srt").is_file())
        self.assertFalse((folder / f"{STEM}.srt").exists())
        self.assertTrue((folder / f"{STEM}.mp3").is_file())
        self.assertEqual(self.report("auto")["status"], "failed")

    def test_failed_macwhisper_falls_back_to_the_next_source(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "__both"
        self.write_config(
            transcription={"macwhisper": "always"}, **{"import": {"priority": "macwhisper, manual"}}
        )

        self.run_script(self.write_urls("both"), expect=1)

        report = self.report("both")
        self.assertEqual(report["import_source"], "manual")
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["sources"]["macwhisper"]["status"], "failed")


class ModelAndFormatTests(SingleVideoTestCase):
    def mw_call(self, *args):
        """Transcribe a fresh copy of one video and return the mw arguments."""
        self.log.unlink(missing_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=self.root))
        self.run_script(self.write_urls("missing"), *args)
        (call,) = self.calls("mw")
        return call

    def model_of(self, call):
        return call[call.index("--model") + 1] if "--model" in call else None

    def test_language_with_its_own_model_uses_it(self):
        self.write_config(models={"default": "any:model", "ko": "ko:model", "es": "es:model"})

        for language in ("ko", "es"):
            with self.subTest(language=language):
                call = self.mw_call("--language", language)
                self.assertEqual(self.model_of(call), f"{language}:model")

    def test_language_without_its_own_model_uses_the_default(self):
        for language, other in (("ko", "es"), ("es", "ko")):
            with self.subTest(language=language):
                self.write_config(models={"default": "any:model", other: "other:model"})
                call = self.mw_call("--language", language)
                self.assertEqual(self.model_of(call), "any:model")

    def test_model_option_overrides_the_config(self):
        self.write_config(models={"default": "any:model", "es": "es:model"})

        call = self.mw_call("--language", "es", "--model", "one:off")

        self.assertEqual(self.model_of(call), "one:off")

    def test_without_any_model_setting_macwhisper_chooses(self):
        self.assertIsNone(self.model_of(self.mw_call()))

    def test_srt_format_skips_speaker_detection(self):
        call = self.mw_call()

        self.assertEqual(call[call.index("--format") + 1], "srt")
        self.assertIn("--no-speakers", call)
        self.assertNotIn("--speakers", call)
        self.assertIn("I think so", self.srt("missing"))

    def test_json_format_requests_speakers(self):
        self.write_config(transcription={"format": "json"})

        call = self.mw_call()

        self.assertEqual(call[call.index("--format") + 1], "json")
        self.assertIn("--speakers", call)
        self.assertTrue((self.video_folder("missing") / "Extras" / "macwhisper.json").is_file())

    def test_json_without_pro_stops_with_advice_and_does_not_switch(self):
        self.env["FAKE_MW_NO_PRO"] = "1"
        self.write_config(transcription={"format": "json"})

        result = self.run_script(self.write_urls("missing", "auto"), expect=2)

        self.assertIn("not available in the free version", result.stderr)
        self.assertIn("format = srt", result.stderr)
        self.assertEqual(len(self.calls("mw")), 1)  # no retry, and no further videos

    def test_saved_transcript_is_reused_after_changing_format(self):
        urls = self.write_urls("missing")
        self.write_config(transcription={"format": "json"})
        self.run_script(urls)

        self.write_config(transcription={"format": "srt"})
        self.run_script(urls)
        self.assertEqual(len(self.calls("mw")), 1)

        self.run_script(urls, "--force")
        extras = self.video_folder("missing") / "Extras"
        self.assertEqual([f.name for f in extras.glob("macwhisper.*")], ["macwhisper.srt"])


class BulkBatchProblemTests(SingleVideoTestCase):
    def test_a_batch_cannot_be_named_when_the_first_video_cannot_be_fetched(self):
        self.env["FAKE_METADATA_FAIL"] = "v=manual"

        result = self.run_script(self.write_urls("manual", "both"), "--layout", "bulk", expect=2)

        self.assertIn("--batch-name", result.stderr)

    def test_a_batch_name_makes_the_first_video_irrelevant(self):
        self.env["FAKE_METADATA_FAIL"] = "v=manual"

        self.run_script(
            self.write_urls("manual", "both"), "--layout", "bulk", "--batch-name", "Mix", expect=1
        )

        self.assertEqual(len(list((self.out / "Mix" / "LingQ_Bulk_Import").glob("*.srt"))), 1)

    def test_links_without_a_recognizable_id_are_never_skipped_by_a_limit(self):
        urls = self.root / "urls.txt"
        urls.write_text("https://www.youtube.com/watch/a-video\n")

        self.run_script(urls, "--limit", "1")
        self.run_script(urls, "--limit", "1")

        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 1)  # the audio is reused


class BulkBatchTests(SingleVideoTestCase):
    def batch_folder(self, name=STEM):
        return self.out / name

    def bulk_names(self, name=STEM):
        return sorted(f.name for f in (self.batch_folder(name) / "LingQ_Bulk_Import").iterdir())

    def test_urls_in_bulk_layout_share_a_folder_named_after_the_first_video(self):
        self.run_script(self.write_urls("both", "missing"), "--layout", "bulk")

        folder = self.batch_folder()
        self.assertEqual(
            sorted(f.name for f in folder.iterdir()),
            ["Extras", "LingQ_Bulk_Import", "episodes.txt", "report.json"],
        )
        second = f"{STEM} [missing]"
        self.assertEqual(
            self.bulk_names(),
            sorted([f"{STEM}.mp3", f"{STEM}.srt", f"{second}.mp3", f"{second}.srt"]),
        )
        self.assertEqual(len(list((folder / "Extras").rglob("info.txt"))), 2)
        report = self.read_json(folder / "report.json")
        self.assertEqual((report["total"], report["complete"]), (2, 2))

    def test_batch_name_option_names_the_folder(self):
        self.run_script(self.write_urls("both"), "--layout", "bulk", "--batch-name", "Week 1")

        self.assertEqual(self.bulk_names("Week 1"), [f"{STEM}.mp3", f"{STEM}.srt"])
        self.assertFalse(self.batch_folder().exists())

    def test_layout_comes_from_the_config_and_the_option_overrides_it(self):
        urls = self.write_urls("both")
        self.write_config(output={"urls_layout": "bulk"})
        self.run_script(urls)
        self.assertTrue((self.batch_folder() / "LingQ_Bulk_Import").is_dir())

        self.out = self.root / "other"
        self.run_script(urls, "--layout", "episode")
        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())

    def test_rerun_reuses_what_was_saved(self):
        urls = self.write_urls("both", "missing")
        self.run_script(urls, "--layout", "bulk")
        first_run = len(self.calls())

        self.run_script(urls, "--layout", "bulk")

        for call in self.calls()[first_run:]:
            self.assertNotEqual(call[0], "mw")
            self.assertNotIn("--extract-audio", call)

    def test_batch_name_needs_the_bulk_layout_and_a_url_list(self):
        for options in (
            ("--batch-name", "x"),
            ("--pl", "https://example.com/pl", "--layout", "bulk", "--batch-name", "x"),
        ):
            with self.subTest(options=options):
                result = self.run_script(*options, expect=2)
                self.assertIn("--batch-name only applies", result.stderr)


class LimitTests(SingleVideoTestCase):
    def downloads(self):
        """How many videos had their audio downloaded so far."""
        return len(self.calls("yt-dlp", "--extract-audio"))

    def test_limit_stops_after_that_many_and_the_next_run_continues(self):
        urls = self.write_urls("both", "manual", "auto", "missing")

        self.run_script(urls, "--limit", "2")
        self.assertEqual(self.downloads(), 2)
        self.assertEqual(len(list(self.out.glob("*__*"))), 2)

        result = self.run_script(urls, "-n", "2")
        self.assertEqual(self.downloads(), 4)  # the next two, not the first two again
        self.assertIn("Skipped download", result.stdout)
        self.assertNotIn("already processed", result.stdout.split("Run summary")[0])

        result = self.run_script(urls, "-n", "2")
        self.assertEqual(self.downloads(), 4)  # nothing left to do
        self.assertNotIn("Reached --limit", result.stdout)

    def test_a_second_run_without_a_limit_skips_finished_videos_in_a_url_list(self):
        urls = self.write_urls("both", "manual")
        self.run_script(urls)
        downloads = self.downloads()
        lookups = len(self.calls("yt-dlp", "-J"))

        result = self.run_script(urls)

        self.assertEqual(self.downloads(), downloads)
        self.assertEqual(len(self.calls("yt-dlp", "-J")), lookups)  # YouTube wasn't asked again
        self.assertEqual(result.stdout.count("Skipped download"), 2)
        self.assertIn("2 downloads skipped", result.stdout)

    def test_a_failed_video_in_a_url_list_is_tried_again_without_a_limit(self):
        urls = self.write_urls("both", "missing")
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "__missing"
        self.run_script(urls, "--macwhisper", "always", expect=1)
        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]

        result = self.run_script(urls, "--macwhisper", "always")

        self.assertEqual(result.stdout.count("Skipped download"), 1)  # only the finished one
        self.assertTrue((self.video_folder("missing") / f"{STEM}.srt").is_file())

    def test_limit_applies_to_the_bulk_layout_too(self):
        urls = self.write_urls("both", "auto", "missing")
        options = ("--layout", "bulk", "--batch-name", "Week 1", "--limit", "2")

        self.run_script(urls, *options)
        folder = self.out / "Week 1"
        self.assertEqual(len(list((folder / "LingQ_Bulk_Import").glob("*.srt"))), 2)

        self.run_script(urls, *options)
        self.assertEqual(len(list((folder / "LingQ_Bulk_Import").glob("*.srt"))), 3)
        self.assertEqual(self.downloads(), 3)
        # The list keeps the titles of the videos skipped on the second run.
        episodes = (folder / "episodes.txt").read_text(encoding="utf-8")
        self.assertEqual(episodes.count("Title: Mi Historia"), 3)

    def test_failed_videos_are_skipped_with_a_limit_and_retried_without_one(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "__missing"
        urls = self.write_urls("missing", "both")
        self.run_script(urls, "--macwhisper", "always", "--limit", "1", expect=1)
        self.assertEqual(self.downloads(), 1)

        self.run_script(urls, "--macwhisper", "always", "--limit", "1", expect=0)
        self.assertEqual(self.downloads(), 2)  # moved on to the next video

        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]
        self.run_script(urls, "--macwhisper", "always")
        self.assertTrue((self.video_folder("missing") / f"{STEM}.srt").is_file())

    def test_retry_includes_failed_videos_but_still_skips_successful_ones(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "__missing"
        urls = self.write_urls("both", "missing", "auto")
        self.run_script(urls, "--macwhisper", "always", "--limit", "2", expect=1)
        self.assertEqual(self.downloads(), 2)

        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]
        self.run_script(urls, "--macwhisper", "always", "--limit", "2", "--retry")

        # The failed video was retried, "both" was skipped, and "auto" was next.
        self.assertEqual(self.downloads(), 3)
        self.assertTrue((self.video_folder("missing") / f"{STEM}.srt").is_file())
        self.assertTrue((self.video_folder("auto") / f"{STEM}.srt").is_file())

    def test_force_ignores_the_skipping(self):
        urls = self.write_urls("missing", "auto")
        self.run_script(urls, "--limit", "1")

        self.run_script(urls, "--limit", "1", "--force")

        self.assertEqual(len(self.calls("mw")), 2)

    def test_limit_must_be_a_number(self):
        result = self.run_script(self.write_urls("both"), "--limit", "ten", expect=2)

        self.assertIn("invalid int value", result.stderr)

    def test_limit_from_the_config_file_and_the_command_line_override(self):
        urls = self.write_urls("both", "manual", "auto")
        self.write_config(limits={"urls": 1})

        self.run_script(urls)
        self.assertEqual(self.downloads(), 1)

        self.run_script(urls, "--limit", "2")  # the option wins over the config
        self.assertEqual(self.downloads(), 3)

    def test_zero_or_negative_means_no_limit(self):
        for value in ("0", "-2"):
            with self.subTest(value=value):
                self.out = self.root / value
                self.write_config(limits={"urls": 1})
                self.log.unlink(missing_ok=True)

                self.run_script(self.write_urls("both", "manual"), "--limit", value)

                self.assertEqual(self.downloads(), 2)

    def test_the_playlist_limit_does_not_apply_to_url_lists(self):
        self.write_config(limits={"playlist": 1})

        self.run_script(self.write_urls("both", "manual"))

        self.assertEqual(self.downloads(), 2)


class OrderTests(SingleVideoTestCase):
    def processed_order(self):
        """The videos whose audio was downloaded, in the order they were processed."""
        return [call[-1].rsplit("=", 1)[1] for call in self.calls("yt-dlp", "--extract-audio")]

    def test_videos_are_processed_in_list_order_unless_reversed(self):
        urls = self.write_urls("both", "manual", "auto")

        self.run_script(urls)
        self.assertEqual(self.processed_order(), ["both", "manual", "auto"])

        self.out = self.root / "reversed"
        self.log.unlink()
        self.run_script(urls, "--reverse")
        self.assertEqual(self.processed_order(), ["auto", "manual", "both"])

    def test_config_setting_and_the_option_that_overrides_it(self):
        urls = self.write_urls("both", "manual")
        self.write_config(order={"reverse_urls": "yes"})

        self.run_script(urls)
        self.assertEqual(self.processed_order(), ["manual", "both"])

        self.out = self.root / "normal"
        self.log.unlink()
        self.run_script(urls, "--no-reverse")
        self.assertEqual(self.processed_order(), ["both", "manual"])

    def test_the_playlist_setting_does_not_reverse_url_lists(self):
        self.write_config(order={"reverse_playlist": "yes"})

        self.run_script(self.write_urls("both", "manual"))

        self.assertEqual(self.processed_order(), ["both", "manual"])

    def test_a_limit_counts_from_the_end_when_reversed(self):
        urls = self.write_urls("both", "manual", "auto")

        self.run_script(urls, "--reverse", "--limit", "1")
        self.run_script(urls, "--reverse", "--limit", "1")

        self.assertEqual(self.processed_order(), ["auto", "manual"])

    def test_the_bulk_list_stays_in_list_order(self):
        self.run_script(self.write_urls("both", "manual"), "--layout", "bulk", "--reverse")

        self.assertEqual(self.processed_order(), ["manual", "both"])
        episodes = (self.out / STEM / "episodes.txt").read_text(encoding="utf-8")
        urls = [line for line in episodes.splitlines() if line.startswith("URL:")]
        self.assertEqual(
            urls,
            ["URL: https://youtube.com/watch?v=both", "URL: https://youtube.com/watch?v=manual"],
        )


if __name__ == "__main__":
    unittest.main()


VTT = [{"ext": "vtt"}]


class LanguageRunTests(SingleVideoTestCase):
    def extras(self, video_id="both", suffix=""):
        return next(self.out.glob(f"*__{video_id}{suffix}")) / "Extras"

    def with_info(self, **details):
        self.env["FAKE_INFO"] = json.dumps(details)

    def test_a_video_in_another_language_is_left_out_and_is_not_a_failure(self):
        self.with_info(language="en")

        result = self.run_script(self.write_urls("both"))  # the exit status is 0

        self.assertIn('SKIPPED: it seems to be in en, not "ko"', result.stdout)
        self.assertIn("1 left out", result.stdout)
        self.assertEqual(self.calls("yt-dlp", "--extract-audio"), [])  # no audio was fetched
        self.assertEqual(self.report("both")["status"], "skipped")

    def test_any_language_processes_the_video_with_a_note(self):
        self.with_info(language="en")

        result = self.run_script(self.write_urls("both"), "--any-language")

        self.assertIn("seems to be in en", result.stdout)
        self.assertNotIn("SKIPPED", result.stdout)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_a_missing_language_is_an_error_that_says_how_to_set_it(self):
        (self.script_dir / "config.ini").write_text("[limits]\nurls = 0\n", encoding="utf-8")

        result = self.run_script(self.write_urls("both"), expect=2)

        self.assertIn("language = es", result.stderr)
        self.assertIn("--language", result.stderr)
        self.assertEqual(self.calls("yt-dlp"), [])  # nothing was fetched

    def test_the_language_comes_from_the_config_and_the_option_overrides_it(self):
        self.write_config(output={"language": "es"})

        result = self.run_script(self.write_urls("missing"))
        self.assertIn("language=es", result.stdout)
        self.assertEqual(self.calls("mw")[0][self.calls("mw")[0].index("--language") + 1], "es")

        self.log.unlink()
        self.out = self.root / "other"
        result = self.run_script(self.write_urls("missing"), "--language", "ko")
        self.assertIn("language=ko", result.stdout)

    def test_a_wrong_code_is_explained(self):
        result = self.run_script(self.write_urls("both"), "--language", "jp", expect=2)

        self.assertIn('did you mean "ja"', result.stderr)

    def test_codes_are_tidied(self):
        result = self.run_script(self.write_urls("both"), "--language", "KO")

        self.assertIn("language=ko", result.stdout)

    def test_only_korean_and_spanish_are_called_tested(self):
        for language, experimental in (("ko", False), ("es", False), ("fr", True), ("pt-BR", True)):
            with self.subTest(language=language):
                self.out = Path(tempfile.mkdtemp(dir=self.root))
                result = self.run_script(self.write_urls("missing"), "--language", language)
                self.assertEqual("experimental" in result.stdout, experimental)

    def test_macwhisper_is_told_the_base_language_unless_the_config_says_otherwise(self):
        self.run_script(self.write_urls("missing"), "--language", "pt-BR")
        call = self.calls("mw")[0]
        self.assertEqual(call[call.index("--language") + 1], "pt")

        self.log.unlink()
        self.out = self.root / "other"
        (self.script_dir / "config.ini").write_text(
            "[output]\nlanguage = ko\n[languages.pt-br]\nmacwhisper_code = por\n", encoding="utf-8"
        )
        self.run_script(self.write_urls("missing"), "--language", "pt-BR")
        call = self.calls("mw")[0]
        self.assertEqual(call[call.index("--language") + 1], "por")

    def test_a_mismatched_language_is_left_out_and_with_any_language_runs_with_a_warning(self):
        self.with_info(language="ko")

        left = self.run_script(self.write_urls("both"), "--language", "es")
        self.assertIn('seems to be in ko, not "es"', left.stdout)
        self.assertEqual(self.report("both")["status"], "skipped")

        result = self.run_script(self.write_urls("both"), "--language", "es", "--any-language")
        self.assertIn('seems to be in ko, not "es"', result.stdout)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_a_regional_code_is_not_a_mismatch(self):
        self.with_info(language="es")

        result = self.run_script(self.write_urls("both"), "--language", "es-MX")

        self.assertNotIn("seems to be in", result.stdout)

    def test_no_matching_captions_prints_what_the_video_has(self):
        result = self.run_script(
            self.write_urls("both"), "--language", "fr", "--macwhisper", "never", expect=1
        )

        self.assertIn('No captions in "fr"', result.stdout)
        self.assertIn("This video has: es-419, ko", result.stdout)

    def test_the_caption_track_that_was_used_is_printed_and_recorded(self):
        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertIn("Captions [manual]: es-419", result.stdout)
        self.assertIn("Captions [auto]: es", result.stdout)
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-419")

    def test_the_preferred_variant_wins_and_the_original_is_kept_with_save_both(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx\n    es-es",
                "save_both": "yes",
                "prefer_original": "no",
            }
        )
        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "manual.track").read_text(), "es-mx")
        self.assertTrue((extras / "manual.es-es.srt").is_file())

    def test_prefer_original_swaps_which_one_goes_with_the_mp3(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx",
                "prefer_original": "yes",
                "save_both": "yes",
            }
        )
        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "manual.track").read_text(), "es-es")
        self.assertTrue((extras / "manual.es-mx.srt").is_file())

    def test_changing_the_preferred_variant_fetches_the_new_one_on_a_rerun(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT})
        self.write_config(languages__es={"caption_variants": "\n    es-mx"})
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "es")
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-mx")

        self.write_config(languages__es={"caption_variants": "\n    es-es"})
        self.run_script(urls, "--language", "es", "--rebuild")

        self.assertEqual((self.extras() / "manual.track").read_text(), "es-es")
        downloads = [c for c in self.calls("yt-dlp", "--write-subs") if "es-es" in c]
        self.assertEqual(len(downloads), 1)

    def test_the_same_language_with_a_different_regional_code_reuses_the_folder(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "es")

        self.run_script(urls, "--language", "es-MX")

        self.assertEqual(len(list(self.out.glob("*__both"))), 1)

    def test_a_different_language_is_refused_unless_forced(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")

        refused = self.run_script(urls, "--language", "es", expect=1)

        self.assertIn("--force", refused.stdout + refused.stderr)
        self.assertEqual((self.extras() / "manual.track").read_text(), "ko")

    def test_forcing_a_language_switch_redoes_the_saved_captions(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")

        result = self.run_script(urls, "--language", "es", "--force")

        self.assertIn("Saved captions were for ko", result.stdout)
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-419")
        self.assertEqual((self.extras() / "auto.track").read_text(), "es")
        self.assertEqual(self.report("both")["language"], "es")

    def test_variants_marked_separate_each_get_their_own_folder(self):
        self.with_info(subtitles={"zh-Hans": VTT, "zh-Hant": VTT})
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both")

        self.run_script(urls, "--language", "zh-hans")
        self.run_script(urls, "--language", "zh-hant")
        self.run_script(urls, "--language", "zh-hans")  # finds its own folder again

        self.assertEqual(
            sorted(f.name.split("__", 1)[1] for f in self.out.iterdir()),
            ["both__zh-hans", "both__zh-hant"],
        )
        self.assertEqual((self.extras("both", "__zh-hant") / "manual.track").read_text(), "zh-Hant")

    def test_a_playlist_in_separate_variants_gets_its_own_folder_too(self):
        self.write_config(languages={"separate_variants": "zh"})

        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "zh-hans")
        self.run_script("--pl", playlist, "--language", "zh-hant")

        self.assertEqual(
            sorted(f.name.rsplit("__", 2)[-2:][1] for f in self.out.iterdir()),
            ["zh-hans", "zh-hant"],
        )

    def test_cleanup_lists_from_the_config_are_used(self):
        self.with_info(subtitles={"es": VTT})

        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertNotIn("no remove_markers", result.stdout)

    def test_a_missing_cleanup_list_is_mentioned(self):
        (self.script_dir / "config.ini").write_text("[output]\nlanguage = es\n", encoding="utf-8")

        result = self.run_script(self.write_urls("both"))

        self.assertIn("no remove_markers set in config.ini", result.stdout)

    def mw_language_and_model(self, *args):
        """Transcribe a fresh copy of one video; return the language and model mw was given."""
        self.log.unlink(missing_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=self.root))
        self.run_script(self.write_urls("missing"), *args)
        (call,) = self.calls("mw")
        model = call[call.index("--model") + 1] if "--model" in call else None
        return call[call.index("--language") + 1], model

    def test_the_model_is_the_languages_own_then_its_base_languages_then_the_default(self):
        for models, language, expected in (
            ({"default": "d:m"}, "pt-br", "d:m"),
            ({"default": "d:m", "pt": "pt:m"}, "pt-br", "pt:m"),  # a region uses its language
            ({"default": "d:m", "pt": "pt:m", "pt-br": "br:m"}, "pt-br", "br:m"),
            ({"default": "d:m", "pt": "pt:m", "pt-br": "br:m"}, "pt-pt", "pt:m"),
            ({"default": "d:m", "pt": "pt:m"}, "ko", "d:m"),
            ({"default": "d:m", "ko": "ko:m"}, "KO", "ko:m"),
            ({"pt": "pt:m"}, "fr", None),  # nothing for this language: the app's choice
        ):
            with self.subTest(models=models, language=language):
                self.write_config(models=models)
                _, model = self.mw_language_and_model("--language", language)
                self.assertEqual(model, expected)

    def test_the_model_option_beats_every_model_setting(self):
        self.write_config(models={"default": "d:m", "pt": "pt:m", "pt-br": "br:m"})

        _, model = self.mw_language_and_model("--language", "pt-br", "--model", "one:off")

        self.assertEqual(model, "one:off")

    def test_macwhisper_codes_for_several_languages(self):
        for given, expected in (("ko", "ko"), ("es-MX", "es"), ("zh-Hans", "zh"), ("yue", "yue")):
            with self.subTest(language=given):
                language, _ = self.mw_language_and_model("--language", given)
                self.assertEqual(language, expected)

    def test_a_language_set_in_a_regional_section_reaches_macwhisper(self):
        (self.script_dir / "config.ini").write_text(
            "[output]\nlanguage = ko\n[languages.pt]\nmacwhisper_code = por\n"
            "[languages.pt-br]\nmacwhisper_code = pt-br\n",
            encoding="utf-8",
        )

        self.assertEqual(self.mw_language_and_model("--language", "pt")[0], "por")
        self.assertEqual(self.mw_language_and_model("--language", "pt-pt")[0], "por")
        self.assertEqual(self.mw_language_and_model("--language", "pt-br")[0], "pt-br")

    def test_a_folder_keeps_the_code_it_was_made_with_for_the_same_language(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "es")
        self.run_script("--pl", playlist, "--language", "es-MX")

        folder = next(self.out.glob("*__PLTEST123"))
        self.assertEqual(self.read_json(folder / "Extras" / "folder.json"), {"language": "es"})

    def test_a_forced_switch_records_the_new_language_in_the_folder(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "ko")
        self.run_script("--pl", playlist, "--language", "es", "--force")

        folder = next(self.out.glob("*__PLTEST123"))
        self.assertEqual(self.read_json(folder / "Extras" / "folder.json"), {"language": "es"})

    def test_a_playlist_in_another_language_is_refused_too(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "ko")

        result = self.run_script("--pl", playlist, "--language", "es", expect=2)

        self.assertIn("--force", result.stderr)

    def test_a_forced_switch_does_not_reuse_a_transcript_saved_in_the_other_language(self):
        urls = self.write_urls("missing")
        self.run_script(urls, "--language", "ko", "--macwhisper", "always")

        self.run_script(urls, "--language", "es", "--macwhisper", "never", "--force", expect=1)

        self.assertEqual(self.report("missing")["sources"]["macwhisper"]["status"], "skipped")

    def test_the_same_language_under_another_code_does_reuse_a_saved_transcript(self):
        urls = self.write_urls("missing")
        self.run_script(urls, "--language", "es", "--macwhisper", "always")

        self.run_script(urls, "--language", "es-mx", "--macwhisper", "never")

        self.assertEqual(self.report("missing")["sources"]["macwhisper"]["status"], "complete")
        self.assertEqual(len(self.calls("mw")), 1)

    def test_a_limit_skips_what_a_separate_variants_own_folder_already_has(self):
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both", "missing")

        self.run_script(urls, "--language", "zh-hans", "--limit", "1")
        self.run_script(urls, "--language", "zh-hans", "--limit", "1")

        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 2)  # each one only once
        self.assertEqual(
            sorted(f.name.split("__", 1)[1] for f in self.out.iterdir()),
            ["both__zh-hans", "missing__zh-hans"],
        )

    def test_a_bulk_batch_in_a_separate_variant_gets_its_own_folder(self):
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both")

        self.run_script(urls, "--layout", "bulk", "--language", "zh-hans", "--batch-name", "Mix")
        self.run_script(urls, "--layout", "bulk", "--language", "zh-hant", "--batch-name", "Mix")
        self.run_script(urls, "--layout", "bulk", "--language", "es", "--batch-name", "Mix")

        self.assertEqual(
            sorted(f.name for f in self.out.iterdir()), ["Mix", "Mix__zh-hans", "Mix__zh-hant"]
        )

    def test_both_works_for_automatic_captions_too(self):
        self.with_info(subtitles={}, automatic_captions={"es": VTT, "es-orig": VTT})
        self.write_config(languages__es={"save_both": "yes", "prefer_original": "no"})

        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "auto.track").read_text(), "es")
        self.assertTrue((extras / "auto.es-orig.srt").is_file())

    def test_a_kept_extra_track_that_fails_to_download_does_not_fail_the_episode(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.env["FAKE_CAPTION_FAIL"] = "es-es"
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx",
                "prefer_original": "no",
                "save_both": "yes",
            }
        )

        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertIn("Could not save the es-es captions", result.stderr)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_without_the_original_known_both_still_saves_only_the_chosen_track(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT})
        self.write_config(languages__es={"save_both": "yes"})

        self.run_script(self.write_urls("both"), "--language", "es")

        saved = sorted(p.name for p in self.extras().glob("manual*"))
        self.assertEqual(saved, ["manual.srt", "manual.track"])
