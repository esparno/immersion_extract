"""End-to-end tests for URL-list mode, with external tools faked."""

import tempfile
import unittest
from pathlib import Path

from helpers import FakeToolsTestCase

STEM = "Mi Historia 오늘의 이야기"


class SingleVideoTestCase(FakeToolsTestCase):
    def video_folder(self, video_id):
        return next(self.out.glob(f"*__abc{video_id}"))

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
                "Extras/manual.srt",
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
        self.assertIn("bestaudio/best", download)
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
        self.run_script(urls)
        self.assertEqual(info.read_text(encoding="utf-8"), expected)

    def test_default_url_file_is_read_from_beside_the_script(self):
        (self.script_dir / "youtube_urls.txt").write_text("https://youtube.com/watch?v=both\n")

        self.run_script()

        self.assertTrue((self.video_folder("both") / f"{STEM}.srt").is_file())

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
                self.run_script(urls, *options)

                yt_dlp_calls = self.calls("yt-dlp")
                self.assertTrue(yt_dlp_calls)
                for call in yt_dlp_calls:
                    if browser is None:
                        self.assertNotIn("--cookies-from-browser", call)
                    else:
                        self.assertEqual(call[call.index("--cookies-from-browser") + 1], browser)

    def test_old_layout_folder_is_left_untouched(self):
        folder = self.out / "Earlier__abcboth"
        folder.mkdir(parents=True)
        (folder / "audio.mp3").write_bytes(b"EXISTING MP3")

        result = self.run_script(self.write_urls("both", "manual"), expect=1)

        self.assertIn("old layout", result.stderr)
        self.assertEqual([f.name for f in folder.iterdir()], ["audio.mp3"])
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
        self.run_script(urls)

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
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "abcboth"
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
        second = f"{STEM} [abcmissing]"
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


if __name__ == "__main__":
    unittest.main()
