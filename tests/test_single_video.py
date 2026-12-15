"""End-to-end tests for URL-list mode, with external tools faked."""

import shutil
import unittest

from helpers import SCRIPT, FakeToolsTestCase

import lingq_videos as lingq

SOURCES = ("YOUTUBE_MANUAL", "YOUTUBE_AUTO", "MACWHISPER")


class SingleVideoTests(FakeToolsTestCase):
    def video_folder(self, video_id):
        return next(self.out.glob(f"*__abc{video_id}"))

    def test_all_three_sources_are_produced_for_each_language(self):
        urls = self.write_urls("both")

        for language in ("ko", "es"):
            with self.subTest(language=language):
                self.run_script(urls, "--language", language)
                folder = self.video_folder("both") / language
                report = self.read_json(folder / "PROCESSING_REPORT.json")

                self.assertEqual(report["status"], "complete")
                self.assertEqual(report["requested_sources"], list(SOURCES))
                versions = set()
                for source in SOURCES:
                    srt = (folder / f"LingQ_UPLOAD_{source}.srt").read_text()
                    txt = (folder / f"LingQ_BACKUP_{source}.txt").read_text()
                    cues = lingq.parse_srt(srt)
                    lingq.audit(cues, srt, txt)  # raises if SRT and TXT disagree
                    self.assertNotIn("-->", txt)
                    self.assertNotIn("Speaker", srt)
                    self.assertEqual(report["sources"][source]["status"], "complete")
                    versions.add(srt)
                self.assertEqual(len(versions), 3)

                for name in (
                    "YouTube_MANUAL_RAW.srt",
                    "YouTube_AUTO_RAW.srt",
                    "MacWhisper_RAW.json",
                    "MacWhisper_ORIGINAL_SEGMENTS.srt",
                ):
                    self.assertTrue((folder / name).is_file(), name)

                sources = report["sources"]
                self.assertEqual(sources["MACWHISPER"]["original_segment_count"], 2)
                self.assertEqual(sources["MACWHISPER"]["grouped_cue_count"], 2)
                self.assertTrue(sources["YOUTUBE_AUTO"]["qa"]["automatic_youtube_captions_used"])
                self.assertFalse(sources["YOUTUBE_MANUAL"]["qa"]["automatic_youtube_captions_used"])

    def test_each_language_uses_its_model_and_shares_one_mp3(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")
        self.run_script(urls, "--language", "es")

        transcriptions = self.calls("mw")
        self.assertEqual(len(transcriptions), 2)
        self.assertIn("qwen3-asr:qwen3-asr-1.7b", transcriptions[0])
        self.assertIn("parakeet-pro:nvidia_parakeet-v3", transcriptions[1])
        self.assertTrue(all("--speakers" in call for call in transcriptions))
        self.assertTrue(all("--no-playlist" in call for call in self.calls("yt-dlp")))

        audio_downloads = self.calls("yt-dlp", "--extract-audio")
        self.assertEqual(len(audio_downloads), 1)
        self.assertIn("bestaudio/best", audio_downloads[0])
        self.assertIn("--audio-format", audio_downloads[0])
        self.assertIn("--cookies-from-browser", audio_downloads[0])
        self.assertEqual(self.calls("ffmpeg"), [])
        folder = self.video_folder("both")
        self.assertTrue((folder / "audio.mp3").is_file())
        self.assertFalse((folder / "video.mp4").exists())

    def test_rerun_reuses_cache_and_force_retranscribes(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "es")
        first_run = len(self.calls())

        self.run_script(urls, "--language", "es")
        for call in self.calls()[first_run:]:
            self.assertNotEqual(call[0], "mw")
            self.assertNotIn("--extract-audio", call)
            self.assertNotIn("--skip-download", call)

        self.run_script(urls, "--language", "es", "--force")
        self.assertEqual(len(self.calls("mw")), 2)

    def test_existing_audio_and_legacy_video_are_left_alone(self):
        folder = self.out / "Legacy video__abcboth"
        folder.mkdir(parents=True)
        (folder / "video.mp4").write_bytes(b"EXISTING VIDEO")
        (folder / "audio.mp3").write_bytes(b"EXISTING MP3")

        self.run_script(self.write_urls("both"))

        self.assertEqual((folder / "video.mp4").read_bytes(), b"EXISTING VIDEO")
        self.assertEqual((folder / "audio.mp3").read_bytes(), b"EXISTING MP3")
        self.assertEqual(self.calls("yt-dlp", "--extract-audio"), [])
        self.assertTrue((folder / "ko" / "LingQ_UPLOAD_MACWHISPER.srt").is_file())

    def test_title_and_url_file_is_refreshed_on_rerun(self):
        url = "https://youtube.com/watch?v=both&list=PLabc&index=3"
        urls = self.root / "urls.txt"
        urls.write_text(url + "\n")
        expected = f"Title: Mi Historia / 오늘의 이야기\nURL: {url}\n"

        self.run_script(urls)
        reference = self.video_folder("both") / "youtube_url.txt"
        self.assertEqual(reference.read_text(encoding="utf-8"), expected)

        # Older versions wrote only the URL, so a rerun should upgrade the file.
        reference.write_text(url + "\n", encoding="utf-8")
        self.run_script(urls)
        self.assertEqual(reference.read_text(encoding="utf-8"), expected)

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
                self.run_script(urls, "--force", *options)

                yt_dlp_calls = self.calls("yt-dlp")
                self.assertTrue(yt_dlp_calls)
                for call in yt_dlp_calls:
                    if browser is None:
                        self.assertNotIn("--cookies-from-browser", call)
                    else:
                        self.assertEqual(call[call.index("--cookies-from-browser") + 1], browser)

    def test_videos_without_captions_are_still_transcribed(self):
        self.run_script(self.write_urls("auto", "missing"), "--language", "es")

        auto = self.video_folder("auto") / "es"
        missing = self.video_folder("missing") / "es"
        self.assertTrue((auto / "LingQ_UPLOAD_YOUTUBE_AUTO.srt").exists())
        self.assertFalse((auto / "LingQ_UPLOAD_YOUTUBE_MANUAL.srt").exists())
        self.assertTrue((auto / "LingQ_UPLOAD_MACWHISPER.srt").exists())
        self.assertFalse((missing / "LingQ_UPLOAD_YOUTUBE_AUTO.srt").exists())
        self.assertFalse((missing / "LingQ_UPLOAD_YOUTUBE_MANUAL.srt").exists())
        self.assertTrue((missing / "LingQ_UPLOAD_MACWHISPER.srt").exists())
        report = self.read_json(missing / "PROCESSING_REPORT.json")
        self.assertEqual(report["requested_sources"], ["MACWHISPER"])

    def test_manual_captions_only(self):
        urls = self.write_urls("manual")

        for language in ("ko", "es"):
            with self.subTest(language=language):
                self.run_script(urls, "--language", language)
                folder = self.video_folder("manual") / language

                self.assertTrue((folder / "LingQ_UPLOAD_YOUTUBE_MANUAL.srt").is_file())
                self.assertFalse((folder / "LingQ_UPLOAD_YOUTUBE_AUTO.srt").exists())
                self.assertTrue((folder / "LingQ_UPLOAD_MACWHISPER.srt").is_file())
                report = self.read_json(folder / "PROCESSING_REPORT.json")
                self.assertEqual(report["requested_sources"], ["YOUTUBE_MANUAL", "MACWHISPER"])

    def test_macwhisper_failure_keeps_youtube_transcripts(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "abcboth"

        self.run_script(self.write_urls("both"), "--language", "es", expect=1)

        folder = self.video_folder("both") / "es"
        self.assertTrue((folder / "LingQ_UPLOAD_YOUTUBE_MANUAL.srt").exists())
        self.assertTrue((folder / "LingQ_UPLOAD_YOUTUBE_AUTO.srt").exists())
        self.assertFalse((folder / "LingQ_UPLOAD_MACWHISPER.srt").exists())
        report = self.read_json(folder / "PROCESSING_REPORT.json")
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["sources"]["MACWHISPER"]["status"], "failed")

    def test_default_url_file_is_used_and_legacy_files_are_archived(self):
        script_dir = self.root / "script"
        script_dir.mkdir()
        shutil.copyfile(SCRIPT, script_dir / "lingq_videos.py")
        (script_dir / "youtube_urls.txt").write_text("https://youtube.com/watch?v=both\n")
        folder = self.out / "Example__abcboth" / "ko"
        folder.mkdir(parents=True)
        (folder / "LingQ_UPLOAD_YOUTUBE.srt").write_text("legacy data")

        self.run_script(script=script_dir / "lingq_videos.py")

        self.assertTrue((folder / "Previous_Version_Files/LingQ_UPLOAD_YOUTUBE.srt").is_file())
        for source in SOURCES:
            self.assertTrue((folder / f"LingQ_UPLOAD_{source}.srt").is_file())


if __name__ == "__main__":
    unittest.main()
