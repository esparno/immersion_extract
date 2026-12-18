"""Tests for splitting episodes that are too big for LingQ: the command and the download run."""

import json
import unittest

from fake_lingq import COURSE_ID, UploadTestCase

from immersion_extract import history

PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLTEST123"
STEM = "Mi Historia 오늘의 이야기"  # the first episode's name; the others end with their ID
WATCH = "https://www.youtube.com/watch?v="
LIMIT = "0.000006"  # megabytes: 6 bytes, which the 8-byte fake audio is over
BIG_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHola\n\n2\n00:00:02,500 --> 00:00:04,500\nAdiós\n"


class SplitTestCase(UploadTestCase):
    def make_big(self, stems, big=(), layout="bulk"):
        """A finished folder; the episodes named in `big` have audio over the 62-byte limit."""
        self.make_folder(stems, layout=layout)
        for stem in stems:
            where = self.folder / "LingQ_Bulk_Import" if layout == "bulk" else self.folder / stem
            (where / f"{stem}.mp3").write_bytes(b"a" * (100 if stem in big else 20))
            (where / f"{stem}.srt").write_text(BIG_SRT, encoding="utf-8")
        return self.folder

    def split(self, *args, expect=0):
        return self.command_line("split", self.folder, *args, expect=expect)

    def names_in(self, folder):
        return sorted(p.name for p in folder.iterdir())

    def bulk_names(self):
        return self.names_in(self.folder / "LingQ_Bulk_Import")


class SplitCommandTests(SplitTestCase):
    def test_it_splits_the_episodes_over_the_limit_and_leaves_the_rest(self):
        self.make_big(["Uno", "Dos"], big=["Uno"])

        result = self.split("--max-mb", "0.00006")

        self.assertEqual(
            self.bulk_names(),
            [
                "Dos.mp3",
                "Dos.srt",
                *(f"Uno ({n}-2).{x}" for n in (1, 2) for x in ("mp3", "srt")),
            ],
        )
        self.assertIn("Splitting Uno\n", result.stdout)
        self.assertIn("\n  Split into 2 parts\n", result.stdout)
        self.assertIn("Split 1 episodes into 2 parts.", result.stdout)

    def test_the_original_moves_out_of_the_folder_to_import(self):
        self.make_big(["Uno"], big=["Uno"])

        self.split("--max-mb", "0.00006")

        self.assertEqual(
            self.names_in(self.folder / "Extras" / "Uno"), ["Uno.mp3", "Uno.srt", "parts.json"]
        )

    def test_running_it_again_has_nothing_to_do(self):
        self.make_big(["Uno"], big=["Uno"])
        self.split("--max-mb", "0.00006")
        before = self.bulk_names()
        cuts = len(self.calls("ffmpeg"))

        result = self.split("--max-mb", "0.00006")

        self.assertIn("Nothing to split.", result.stdout)
        self.assertEqual(self.bulk_names(), before)
        self.assertEqual(len(self.calls("ffmpeg")), cuts)

    def test_the_audio_is_copied_not_re_encoded(self):
        self.make_big(["Uno"], big=["Uno"])

        self.split("--max-mb", "0.00006")

        for call in self.calls("ffmpeg"):
            self.assertEqual(call[call.index("-c") + 1], "copy")

    def test_the_episode_layout_has_its_parts_in_a_parts_folder(self):
        self.make_big(["Uno"], big=["Uno"], layout="episode")

        self.split("--max-mb", "0.00006")

        self.assertEqual(
            self.names_in(self.folder / "Uno"), ["Extras", "Uno.mp3", "Uno.srt", "parts"]
        )
        self.assertEqual(
            self.names_in(self.folder / "Uno" / "parts"),
            [f"Uno ({n}-2).{x}" for n in (1, 2) for x in ("mp3", "srt")],
        )

    def test_a_folder_can_be_given_by_name_in_the_output_folder(self):
        self.make_big(["Uno"], big=["Uno"])

        result = self.command_line(
            "split", self.folder.name, "--output-dir", self.root, "--max-mb", "0.00006"
        )

        self.assertIn("Split 1 episodes", result.stdout)

    def test_the_limit_can_come_from_the_setting(self):
        self.write_config(split={"max_audio_mb": "0.00006"})
        self.make_big(["Uno"], big=["Uno"])

        result = self.split()

        self.assertIn("Split 1 episodes", result.stdout)

    def test_a_limit_over_what_lingq_accepts_is_refused_with_the_reason(self):
        self.make_big(["Uno"], big=["Uno"])

        result = self.split("--max-mb", "250", expect=2)

        self.assertIn(
            "--max-mb can't be over 200 MB: LingQ refuses larger audio files", result.stderr
        )

    def test_an_episode_that_cannot_be_split_is_listed_and_the_status_says_so(self):
        self.make_big(["Uno", "Dos"], big=["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Uno.srt").write_text(
            "1\n00:00:00,000 --> 00:00:04,000\nHola\n", encoding="utf-8"
        )  # one subtitle: no gap to cut in

        result = self.split("--max-mb", "0.00006", expect=1)

        self.assertIn("SPLIT FAILED: Uno: ", result.stdout)
        self.assertIn("Split 1 episodes into 2 parts.", result.stdout)
        self.assertIn("Could not split 1", result.stderr)

    def test_a_folder_with_files_not_yet_renamed_is_refused(self):
        self.make_big(["Uno"], big=["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text(json.dumps({"vid000": None}))

        result = self.split("--max-mb", "0.00006", expect=2)

        self.assertIn("have not been given their final names yet", result.stderr)

    def test_a_folder_that_is_not_from_a_run_is_refused(self):
        (self.root / "Otra").mkdir()

        result = self.command_line("split", self.root / "Otra", expect=2)

        self.assertIn("is not a folder made by a playlist, batch or URL-list run", result.stderr)

    def test_it_needs_ffmpeg_but_not_yt_dlp(self):
        self.make_big(["Uno"], big=["Uno"])
        bin_dir = self.root / "bin"
        (bin_dir / "yt-dlp").unlink()
        self.env["PATH"] = f"{bin_dir}:/usr/bin:/bin"
        self.split("--max-mb", "0.00006")  # works without yt-dlp

        (bin_dir / "ffmpeg").unlink()
        result = self.split("--max-mb", "0.00006", expect=2)

        self.assertIn("Install these tools first: ffmpeg", result.stderr)
        self.assertNotIn("yt-dlp", result.stderr)

    def test_a_folder_that_does_not_exist_is_refused(self):
        result = self.command_line("split", self.root / "Nada", expect=2)

        self.assertIn("Folder not found", result.stderr)


class UploadAfterSplitTests(SplitTestCase):
    def test_the_upload_sends_the_parts_in_order_not_the_original(self):
        self.make_big(["Uno", "Dos"], big=["Uno"])
        self.split("--max-mb", "0.00006")

        self.upload(self.folder, "--course-name", "Mi Curso")

        self.assertEqual(
            self.lingq.titles(COURSE_ID),
            ["Uno (1-2)", "Uno (2-2)", "Dos"],
        )

    def test_every_part_gets_the_episodes_video(self):
        self.make_big(["Uno"], big=["Uno"])
        self.split("--max-mb", "0.00006")

        self.upload(self.folder, "--course-name", "Mi Curso")

        self.assertEqual(
            {x["title"]: x["video"] for x in self.lingq.lessons},
            {"Uno (1-2)": f"{WATCH}vid000", "Uno (2-2)": f"{WATCH}vid000"},
        )

    def test_a_second_upload_finds_the_parts_already_there(self):
        self.make_big(["Uno"], big=["Uno"])
        self.split("--max-mb", "0.00006")
        self.upload(self.folder, "--course-name", "Mi Curso")
        self.lingq.requests.clear()

        result = self.upload(self.folder, "--course-name", "Mi Curso")

        self.assertEqual(self.lingq.requests, [])
        self.assertIn("Nothing new to upload", result.stdout)

    def test_a_dry_run_lists_the_parts(self):
        self.make_big(["Uno"], big=["Uno"])
        self.split("--max-mb", "0.00006")

        result = self.upload(self.folder, "--dry-run")

        self.assertIn("Uno (1-2)", result.stdout)
        self.assertIn("Uno (2-2)", result.stdout)

    def test_an_episode_over_lingqs_limit_that_was_not_split_says_how_to_split_it(self):
        self.make_big(["Uno", "Dos"])
        with open(self.folder / "LingQ_Bulk_Import" / "Uno.mp3", "wb") as handle:
            handle.truncate(201 * 1024 * 1024)  # a sparse file: it takes no room

        result = self.upload(self.folder, "--dry-run")

        self.assertIn(
            "Uno: audio is over 200 MB, which LingQ does not accept (the split command makes it "
            "into parts)",
            result.stdout,
        )
        self.assertIn("Dos", result.stdout)


class DownloadRunTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.write_config(split={"max_audio_mb": LIMIT})

    def folder_of_run(self):
        [folder] = [p for p in self.out.iterdir() if p.is_dir()]
        return folder

    def test_nothing_is_split_unless_asked_to(self):
        self.run_script("--playlist", PLAYLIST_URL)

        self.assertEqual(self.calls("ffmpeg", "-ss"), [])
        names = self.names_in(self.folder_of_run() / "LingQ_Bulk_Import")
        self.assertIn(f"{STEM}.mp3", names)

    def test_the_flag_splits_what_was_downloaded_and_the_summary_says_so(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--split")

        names = self.names_in(self.folder_of_run() / "LingQ_Bulk_Import")
        self.assertEqual(len([n for n in names if n.endswith(".mp3")]), 6)
        self.assertIn(f"{STEM} (1-2).mp3", names)
        self.assertNotIn(f"{STEM}.mp3", names)
        self.assertIn(f"  Split: {STEM} (2 parts)", result.stdout)
        self.assertLess(result.stdout.index("Run summary:"), result.stdout.index("  Split: "))

    def test_the_setting_turns_it_on(self):
        self.write_config(split={"max_audio_mb": LIMIT, "split_bulk": "yes"})

        on = self.run_script("--playlist", PLAYLIST_URL)
        self.assertIn("Split:", on.stdout)

    def test_no_split_overrides_the_setting(self):
        self.write_config(split={"max_audio_mb": LIMIT, "split_bulk": "yes"})

        result = self.run_script("--playlist", PLAYLIST_URL, "--no-split")

        self.assertNotIn("Split", result.stdout)
        self.assertEqual(self.calls("ffmpeg", "-ss"), [])

    def test_the_episode_layout_has_its_own_setting(self):
        self.write_config(split={"max_audio_mb": LIMIT, "split_bulk": "yes"})  # not this layout's

        off = self.run_script("--playlist", PLAYLIST_URL, "--layout", "episode")
        self.assertNotIn("Split:", off.stdout)

        self.write_config(split={"max_audio_mb": LIMIT, "split_episode": "yes"})
        on = self.run_script("--playlist", PLAYLIST_URL, "--layout", "episode", "--rebuild")
        self.assertIn("Split:", on.stdout)
        self.assertTrue((self.folder_of_run() / STEM / "parts" / f"{STEM} (1-2).mp3").is_file())

    def test_a_second_run_does_not_split_again(self):
        self.run_script("--playlist", PLAYLIST_URL, "--split")
        cuts = len(self.calls("ffmpeg", "-ss"))

        result = self.run_script("--playlist", PLAYLIST_URL, "--split")

        self.assertEqual(len(self.calls("ffmpeg", "-ss")), cuts)
        self.assertNotIn("Split:", result.stdout)

    def test_uploading_too_sends_the_parts_each_with_its_video(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")

        titles = sorted(self.lingq.titles(COURSE_ID))
        self.assertEqual(
            titles,
            sorted(
                f"{stem} ({n}-2)"
                for stem in (STEM, f"{STEM} [auto]", f"{STEM} [missing]")
                for n in (1, 2)
            ),
        )
        videos = {x["title"]: x["video"] for x in self.lingq.lessons}
        self.assertEqual(videos[f"{STEM} (2-2)"], f"{WATCH}both")
        self.assertEqual(videos[f"{STEM} [auto] (1-2)"], f"{WATCH}auto")
        self.assertIn("Uploaded 6 lessons to LingQ.", result.stdout)

    def test_the_parts_are_split_before_the_upload_starts(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")

        self.assertLess(
            result.stdout.index("Splitting "), result.stdout.index("Uploading this run")
        )

    def test_a_skipped_download_knows_when_all_the_parts_are_in_the_course(self):
        self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")

        self.assertEqual(result.stdout.count("Skipped download, upload complete"), 3)

    def test_a_skipped_download_says_not_uploaded_when_only_some_parts_are(self):
        self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")
        self.lingq.lessons[:] = [
            x for x in self.lingq.lessons if x["title"] != f"{STEM} (2-2)"
        ]  # a part was deleted in LingQ

        result = self.run_script("--playlist", PLAYLIST_URL, "--split", "--upload")

        self.assertIn("Skipped download, not uploaded:", result.stdout)
        self.assertEqual(result.stdout.count("Skipped download, upload complete"), 2)

    def test_a_url_list_splits_each_videos_folder_and_uploads_the_parts(self):
        result = self.run_script(
            self.write_urls("both", "auto"), "--split", "--upload", "--course-name", "Mi Curso"
        )

        self.assertEqual(result.stdout.count("Splitting "), 2)
        titles = sorted(self.lingq.titles(COURSE_ID))
        self.assertEqual(len(titles), 4)
        self.assertTrue(all("-2)" in t or "-2) [" in t for t in titles))

    def test_an_episode_that_could_not_be_split_fails_the_run_but_not_the_others(self):
        self.env["FAKE_MW_LONG"] = "1"  # one long subtitle, so a run of macwhisper has no gap

        result = self.run_script("--playlist", PLAYLIST_URL, "--split", expect=1)

        self.assertIn("SPLIT FAILED: ", result.stdout)
        self.assertIn("Split: ", result.stdout)  # the episodes with captions were split
        self.assertIn("Could not split ", result.stderr)


class OldLeftOutRecordTests(unittest.TestCase):
    def report(self, reason):
        return {"status": "skipped", "skip_reason": reason, "language": "es"}

    def test_an_episode_left_out_for_being_too_big_is_looked_at_again(self):
        report = self.report("the audio is 250 MiB, over LingQ's 200 MiB limit")

        self.assertFalse(history.already_processed(report, "es"))

    def test_an_episode_left_out_for_another_reason_stays_left_out(self):
        report = self.report("the audio needs a login (a subscribers-only episode?)")

        self.assertTrue(history.already_processed(report, "es"))


if __name__ == "__main__":
    unittest.main()
