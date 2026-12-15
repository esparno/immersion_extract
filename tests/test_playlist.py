"""End-to-end and unit tests for playlist mode, with external tools faked."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import FakeToolsTestCase

import lingq_videos as lingq

PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLTEST123"
# The first episode keeps the plain title and is the only one with manual captions.
# The others share its title, so they get a video ID suffix.
MANUAL_STEM = "Mi Historia 오늘의 이야기"


class PlaylistTests(FakeToolsTestCase):
    def playlist_folder(self):
        matches = list(self.out.glob("*__PLTEST123"))
        self.assertEqual(len(matches), 1, matches)
        return matches[0]

    def count(self, folder, pattern):
        return len(list((self.playlist_folder() / folder).glob(pattern)))

    def assert_bulk_srt_comes_from(self, source_folder, stem=MANUAL_STEM):
        folder = self.playlist_folder()
        self.assertEqual(
            (folder / "LingQ_Bulk_Import" / f"{stem}.srt").read_text(),
            (folder / source_folder / f"{stem}.srt").read_text(),
        )

    def test_output_is_organized_by_type_with_matching_import_pairs(self):
        self.run_script("--playlist", PLAYLIST_URL, "--language", "ko")

        folder = self.playlist_folder()
        bulk = folder / "LingQ_Bulk_Import"
        stems = {f.stem for f in bulk.glob("*.mp3")}
        self.assertEqual(len(list(bulk.iterdir())), 6)  # nothing but MP3/SRT pairs
        self.assertEqual(len(stems), 3)
        self.assertEqual(stems, {f.stem for f in bulk.glob("*.srt")})
        self.assertIn(MANUAL_STEM, stems)
        self.assertTrue(any("[auto]" in stem for stem in stems))

        for name in ("MP3", "Text_Backups/MacWhisper", "Reports", "MacWhisper_LingQ_SRT"):
            self.assertTrue((folder / name).is_dir(), name)
        self.assertEqual(self.count("MacWhisper_Original_JSON", "*.json"), 3)
        self.assertEqual(self.count("MacWhisper_Original_SRT", "*.srt"), 3)
        self.assertEqual(self.count("YouTube_Manual_Original_SRT", "*.srt"), 1)
        self.assertEqual(self.count("YouTube_Auto_Original_SRT", "*.srt"), 2)
        self.assertEqual(self.count("YouTube_Auto_LingQ_SRT", "*.srt"), 2)

        urls = (folder / "playlist_episodes.txt").read_text()
        for video_id in ("both", "auto", "missing"):
            self.assertIn(f"https://www.youtube.com/watch?v={video_id}", urls)
        self.assertEqual(urls.count("https://"), 3)
        self.assertEqual(list(folder.rglob("*.mp4")), [])

        report = self.read_json(folder / "Reports/_playlist_report.json")
        self.assertEqual((report["complete"], report["partial_or_failed"]), (3, 0))
        self.assertTrue(self.calls("yt-dlp", "--flat-playlist"))
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)
        self.assertEqual(len(self.calls("mw", "--speakers")), 3)

    def test_manual_captions_are_preferred_over_macwhisper(self):
        self.run_script("--playlist", PLAYLIST_URL)

        folder = self.playlist_folder()
        for mp3 in (folder / "LingQ_Bulk_Import").glob("*.mp3"):
            stem = mp3.stem
            is_manual = stem == MANUAL_STEM
            report = self.read_json(folder / "Reports" / f"{stem}.json")
            self.assertEqual(
                report["import_source"], "YOUTUBE_MANUAL" if is_manual else "MACWHISPER"
            )
            self.assertEqual(report["import_subtitles"], f"LingQ_Bulk_Import/{stem}.srt")
            self.assert_bulk_srt_comes_from(
                "YouTube_Manual_LingQ_SRT" if is_manual else "MacWhisper_LingQ_SRT", stem
            )
        bulk_srt = (folder / "LingQ_Bulk_Import" / f"{MANUAL_STEM}.srt").read_text()
        self.assertIn("MANUAL:", bulk_srt)
        self.assertNotIn("AUTOMATIC:", bulk_srt)

    def test_rerun_reuses_cache_and_force_retranscribes(self):
        self.run_script("--playlist", PLAYLIST_URL)
        bulk = self.playlist_folder() / "LingQ_Bulk_Import"
        names = sorted(f.name for f in bulk.iterdir())

        self.run_script("--pl", PLAYLIST_URL)
        self.assertEqual(len(self.calls("mw")), 3)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)
        self.assertEqual(sorted(f.name for f in bulk.iterdir()), names)
        self.assert_bulk_srt_comes_from("YouTube_Manual_LingQ_SRT")

        self.run_script("--pl", PLAYLIST_URL, "--force")
        self.assertEqual(len(self.calls("mw")), 6)
        # --force must not replace manual captions with MacWhisper.
        self.assert_bulk_srt_comes_from("YouTube_Manual_LingQ_SRT")

    def test_failed_episode_does_not_stop_others_and_can_be_retried(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "[auto]"
        self.run_script("--pl", PLAYLIST_URL, expect=1)

        report = self.read_json(self.playlist_folder() / "Reports/_playlist_report.json")
        self.assertEqual(report["partial_or_failed"], 1)
        self.assertEqual(self.count("YouTube_Auto_Original_SRT", "*.srt"), 2)
        self.assertEqual(self.count("LingQ_Bulk_Import", "*.mp3"), 2)
        self.assertEqual(self.count("LingQ_Bulk_Import", "*.srt"), 2)

        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]
        self.run_script("--playlist", PLAYLIST_URL)
        self.assertEqual(self.count("LingQ_Bulk_Import", "*.mp3"), 3)
        self.assertEqual(self.count("LingQ_Bulk_Import", "*.srt"), 3)

    def test_failed_manual_captions_fall_back_to_macwhisper(self):
        self.env["FAKE_MANUAL_FAIL"] = "1"
        self.run_script("--pl", PLAYLIST_URL, expect=1)

        self.assertEqual(self.count("LingQ_Bulk_Import", "*.mp3"), 3)
        self.assertEqual(self.count("LingQ_Bulk_Import", "*.srt"), 3)
        self.assert_bulk_srt_comes_from("MacWhisper_LingQ_SRT")
        report = self.read_json(self.playlist_folder() / "Reports" / f"{MANUAL_STEM}.json")
        self.assertEqual(report["import_source"], "MACWHISPER")
        self.assertEqual(report["sources"]["YOUTUBE_MANUAL"]["status"], "failed")
        self.assertEqual(report["status"], "partial")

    def test_failed_macwhisper_still_imports_manual_captions(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = f"/{MANUAL_STEM}.mp3"
        self.run_script("--playlist", PLAYLIST_URL, expect=1)

        self.assertEqual(self.count("LingQ_Bulk_Import", "*.srt"), 3)
        self.assert_bulk_srt_comes_from("YouTube_Manual_LingQ_SRT")
        report = self.read_json(self.playlist_folder() / "Reports" / f"{MANUAL_STEM}.json")
        self.assertEqual(report["import_source"], "YOUTUBE_MANUAL")
        self.assertEqual(report["sources"]["MACWHISPER"]["status"], "failed")
        self.assertEqual(report["status"], "partial")


class PlaylistNamingTests(unittest.TestCase):
    def test_duplicate_titles_get_stable_filenames(self):
        names = {}
        first = lingq.choose_episode_stem("abc1", "Conversation One", names)
        second = lingq.choose_episode_stem("abc2", "Conversation One", names)

        self.assertEqual(first, "Conversation One")
        self.assertEqual(second, "Conversation One [abc2]")
        self.assertEqual(lingq.choose_episode_stem("abc1", "Renamed Video", names), first)

    def test_refuses_to_mix_languages_in_one_playlist_folder(self):
        info = {"id": "PLTEST123", "title": "Renamed Playlist"}
        entries = [{"id": "abc", "title": "Episode", "url": "https://youtube.com/watch?v=abc"}]

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            reports = base / "Old Playlist Title__PLTEST123" / "Reports"
            reports.mkdir(parents=True)
            (reports / "_playlist_config.json").write_text(json.dumps({"language": "ko"}))

            with (
                patch.object(lingq, "get_playlist_info", return_value=(info, entries)),
                self.assertRaisesRegex(lingq.WorkflowError, "already contains ko transcripts"),
            ):
                lingq.process_playlist(PLAYLIST_URL, base, "es", [], False, None)


if __name__ == "__main__":
    unittest.main()
