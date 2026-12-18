"""End-to-end tests for URL-list mode, with external tools faked."""

from single_video_case import LONG_TITLE_STEMS, STEM, SingleVideoTestCase

from immersion_extract import limits
from immersion_extract.naming import names as naming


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
