"""End-to-end tests: a list of URLs as one batch, with a limit and an order."""

from single_video_case import STEM, SingleVideoTestCase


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
