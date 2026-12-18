"""End-to-end and unit tests for playlist mode, with external tools faked."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import FakeToolsTestCase

from immersion_extract import limits
from immersion_extract.naming import names as naming
from immersion_extract import errors, history, runs, run_options
from immersion_extract.sources import youtube


PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLTEST123"
# The first episode keeps the plain title and is the only one with manual captions.
# The others share its title, so they get a video ID suffix.
MANUAL_STEM = "Mi Historia 오늘의 이야기"


LONG_TITLE_STEMS = {
    "Podcast de Historia y Cultura. La conquista de Tenochtitlan",
    "Podcast de Historia y Cultura. El virreinato de la Nueva",
    "Podcast de Historia y Cultura. La independencia",
}


class PlaylistTests(FakeToolsTestCase):
    def playlist_folder(self):
        matches = list(self.out.glob("*__PLTEST123"))
        self.assertEqual(len(matches), 1, matches)
        return matches[0]

    def bulk_names(self):
        return sorted(f.name for f in (self.playlist_folder() / "LingQ_Bulk_Import").iterdir())

    def report(self, stem):
        return self.read_json(self.playlist_folder() / "Extras" / stem / "report.json")

    def summary(self):
        return self.read_json(self.playlist_folder() / "report.json")

    def bulk_srt(self, stem=MANUAL_STEM):
        path = self.playlist_folder() / "LingQ_Bulk_Import" / f"{stem}.srt"
        return path.read_text(encoding="utf-8")

    def test_layout_has_matching_pairs_an_episode_list_and_extras(self):
        self.run_script("--playlist", PLAYLIST_URL)

        folder = self.playlist_folder()
        self.assertEqual(
            sorted(f.name for f in folder.iterdir()),
            ["Extras", "LingQ_Bulk_Import", "episodes.txt", "report.json"],
        )
        bulk = folder / "LingQ_Bulk_Import"
        stems = {f.stem for f in bulk.glob("*.mp3")}
        self.assertEqual(len(self.bulk_names()), 6)  # nothing but audio/SRT pairs
        self.assertEqual(len(stems), 3)
        self.assertEqual(stems, {f.stem for f in bulk.glob("*.srt")})
        self.assertIn(MANUAL_STEM, stems)
        self.assertEqual(list((folder / "Extras").rglob("*.mp3")), [])

        episodes = (folder / "episodes.txt").read_text(encoding="utf-8").split("\n\n")
        self.assertEqual(len(episodes), 3)
        for block, video_id in zip(episodes, ("both", "auto", "missing"), strict=True):
            title, url = block.strip().split("\n")
            self.assertEqual(title, "Title: Mi Historia / 오늘의 이야기")
            self.assertEqual(url, f"URL: https://www.youtube.com/watch?v={video_id}")

        self.assertEqual((self.summary()["complete"], self.summary()["partial_or_failed"]), (3, 0))
        self.assertEqual(self.report(MANUAL_STEM)["import_source"], "manual")
        self.assertIn("MANUAL:", self.bulk_srt())
        self.assertEqual(len(self.calls("mw")), 2)  # the manual episode needs none

    def test_rerun_reuses_files_and_force_retranscribes(self):
        self.run_script("--playlist", PLAYLIST_URL)
        names = self.bulk_names()

        self.run_script("--pl", PLAYLIST_URL)
        self.assertEqual(len(self.calls("mw")), 2)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)
        self.assertEqual(self.bulk_names(), names)

        self.run_script("--pl", PLAYLIST_URL, "--force")
        self.assertEqual(len(self.calls("mw")), 4)

    def test_failed_episode_is_left_out_then_filled_in_on_retry(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "[auto]"
        self.write_config(**{"import": {"priority": "manual, macwhisper"}})
        self.run_script("--pl", PLAYLIST_URL, expect=1)

        self.assertEqual(self.summary()["partial_or_failed"], 1)
        self.assertEqual(len(self.bulk_names()), 4)  # no unpaired MP3
        extras = self.playlist_folder() / "Extras"
        self.assertEqual(len(list(extras.rglob("*.mp3"))), 1)

        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]
        self.run_script("--playlist", PLAYLIST_URL)
        self.assertEqual(len(self.bulk_names()), 6)
        self.assertEqual(list(extras.rglob("*.mp3")), [])
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)

    def test_episode_without_an_allowed_source_leaves_bulk_import_and_can_return(self):
        self.run_script("--pl", PLAYLIST_URL)
        names = self.bulk_names()
        self.assertEqual(len(names), 6)
        extras = self.playlist_folder() / "Extras"

        # Only one episode has manual captions, so the other two no longer qualify.
        self.write_config(**{"import": {"priority": "manual"}})
        self.run_script("--pl", PLAYLIST_URL, "--rebuild", expect=1)

        self.assertEqual(self.bulk_names(), [f"{MANUAL_STEM}.mp3", f"{MANUAL_STEM}.srt"])
        self.assertEqual(len(list(extras.rglob("*.mp3"))), 2)

        self.write_config(**{"import": {"priority": "manual, macwhisper"}})
        self.run_script("--pl", PLAYLIST_URL, "--rebuild")

        self.assertEqual(self.bulk_names(), names)
        self.assertEqual(list(extras.rglob("*.mp3")), [])
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)
        self.assertEqual(len(self.calls("mw")), 2)

    def test_episode_layout_gives_each_video_its_own_folder(self):
        self.write_config(output={"playlist_layout": "episode"})

        self.run_script("--pl", PLAYLIST_URL)

        folder = self.playlist_folder()
        self.assertEqual(
            sorted(f.name for f in folder.iterdir()),
            sorted(
                [
                    "Extras",
                    "episodes.txt",
                    "report.json",
                    MANUAL_STEM,
                    f"{MANUAL_STEM} [auto]",
                    f"{MANUAL_STEM} [missing]",
                ]
            ),
        )
        episode = folder / MANUAL_STEM
        self.assertEqual(
            sorted(f.name for f in episode.iterdir()),
            sorted(["Extras", "info.txt", f"{MANUAL_STEM}.mp3", f"{MANUAL_STEM}.srt"]),
        )
        self.assertIn(
            "URL: https://www.youtube.com/watch?v=both", (episode / "info.txt").read_text()
        )

    def test_layout_option_overrides_the_config(self):
        self.write_config(output={"playlist_layout": "episode"})

        self.run_script("--pl", PLAYLIST_URL, "--layout", "bulk")

        self.assertEqual(len(self.bulk_names()), 6)

    def test_limit_processes_the_next_unprocessed_videos(self):
        self.run_script("--pl", PLAYLIST_URL, "--limit", "2")
        self.assertEqual(len(self.bulk_names()), 4)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 2)

        self.run_script("--pl", PLAYLIST_URL, "--limit", "2")
        self.assertEqual(len(self.bulk_names()), 6)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)

        report = self.summary()
        self.assertEqual((report["total"], report["processed"]), (3, 1))
        self.assertEqual(report["skipped_already_processed"], 2)

    def info_lookups(self):
        """The calls that ask YouTube about one video."""
        return [c for c in self.calls("yt-dlp") if "-J" in c and "--no-playlist" in c]

    def test_a_second_run_without_a_limit_skips_finished_episodes_without_asking_youtube(self):
        self.run_script("--pl", PLAYLIST_URL)
        looked_up = len(self.info_lookups())
        files = self.bulk_names()

        result = self.run_script("--pl", PLAYLIST_URL)

        self.assertEqual(len(self.info_lookups()), looked_up)  # nothing was looked up again
        self.assertEqual(self.bulk_names(), files)
        self.assertEqual(result.stdout.count("Skipped download"), 3)
        self.assertIn("3 downloads skipped", result.stdout)
        report = self.summary()
        self.assertEqual((report["processed"], report["skipped_already_processed"]), (0, 3))

    def test_a_failed_episode_is_tried_again_by_a_run_without_a_limit(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "missing"  # one episode fails, with a report
        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "always", expect=1)
        self.assertEqual(len(self.bulk_names()), 4)
        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]

        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "always")

        self.assertEqual(len(self.bulk_names()), 6)
        report = self.summary()
        self.assertEqual(
            (report["processed"], report["skipped_already_processed"], report["complete"]),
            (1, 2, 1),
        )

    def test_with_a_limit_a_failed_episode_is_skipped_until_retry_is_given(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "missing"
        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "always", expect=1)
        del self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"]

        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "always", "--limit", "5")
        self.assertEqual(len(self.bulk_names()), 4)  # skipped, not tried again

        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "always", "--limit", "5", "--retry")
        self.assertEqual(len(self.bulk_names()), 6)

    def test_force_processes_finished_episodes_again_even_without_a_limit(self):
        self.run_script("--pl", PLAYLIST_URL)
        looked_up = len(self.info_lookups())

        result = self.run_script("--pl", PLAYLIST_URL, "--force")

        self.assertEqual(len(self.info_lookups()), looked_up + 3)
        self.assertNotIn("Skipped download", result.stdout)

    def test_rebuild_processes_finished_episodes_again_without_downloading_or_transcribing(self):
        self.run_script("--pl", PLAYLIST_URL)
        looked_up = len(self.info_lookups())
        audio = len(self.calls("yt-dlp", "--extract-audio"))
        transcripts = len(self.calls("mw"))

        result = self.run_script("--pl", PLAYLIST_URL, "--rebuild")

        self.assertNotIn("Skipped download", result.stdout)
        self.assertEqual(len(self.info_lookups()), looked_up + 3)  # each was looked at again
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), audio)  # not downloaded
        self.assertEqual(len(self.calls("mw")), transcripts)  # not transcribed again

    def test_rebuild_applies_to_finished_episodes_even_when_a_limit_is_set(self):
        self.run_script("--pl", PLAYLIST_URL)

        result = self.run_script("--pl", PLAYLIST_URL, "--rebuild", "--limit", "2")

        self.assertNotIn("Skipped download", result.stdout)
        self.assertIn("Reached --limit 2", result.stdout)  # the limit still caps the run

    def test_new_episodes_are_processed_after_the_finished_ones_are_skipped(self):
        self.run_script("--pl", PLAYLIST_URL, "--limit", "2")  # two of the three

        result = self.run_script("--pl", PLAYLIST_URL)  # no limit

        self.assertEqual(len(self.bulk_names()), 6)
        self.assertEqual(result.stdout.count("Skipped download"), 2)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)

    def test_playlist_limit_comes_from_the_config_file(self):
        self.write_config(limits={"playlist": 2})

        self.run_script("--pl", PLAYLIST_URL)

        self.assertEqual(len(self.bulk_names()), 4)

    def test_an_episode_whose_details_fail_does_not_stop_the_others(self):
        self.env["FAKE_METADATA_FAIL"] = "v=auto"

        result = self.run_script("--pl", PLAYLIST_URL, expect=1)

        self.assertEqual(len(self.bulk_names()), 4)
        self.assertEqual((self.summary()["complete"], self.summary()["partial_or_failed"]), (2, 1))
        self.assertIn("Video unavailable", result.stderr)

    def test_json_without_pro_stops_a_playlist_run(self):
        self.env["FAKE_MW_NO_PRO"] = "1"
        self.write_config(transcription={"format": "json", "macwhisper": "always"})

        result = self.run_script("--pl", PLAYLIST_URL, expect=2)

        self.assertIn("not available in the free version", result.stderr)
        self.assertEqual(len(self.calls("mw")), 1)

    def test_reversed_playlist_is_processed_last_to_first_with_the_list_in_order(self):
        self.write_config(order={"reverse_playlist": "yes"})

        self.run_script("--pl", PLAYLIST_URL)

        audio = [call[-1].rsplit("=", 1)[1] for call in self.calls("yt-dlp", "--extract-audio")]
        self.assertEqual(audio, ["missing", "auto", "both"])
        listed = (self.playlist_folder() / "episodes.txt").read_text(encoding="utf-8")
        self.assertEqual(
            [line.rsplit("=", 1)[1] for line in listed.splitlines() if line.startswith("URL:")],
            ["both", "auto", "missing"],
        )
        self.assertEqual(len(self.bulk_names()), 6)

    def test_reverse_option_and_no_reverse_override_the_config(self):
        self.run_script("--pl", PLAYLIST_URL, "--reverse")
        reversed_order = [c[-1].rsplit("=", 1)[1] for c in self.calls("yt-dlp", "--extract-audio")]

        self.write_config(order={"reverse_playlist": "yes"})
        self.out = self.root / "normal"
        self.log.unlink()
        self.run_script("--pl", PLAYLIST_URL, "--no-reverse")
        normal_order = [c[-1].rsplit("=", 1)[1] for c in self.calls("yt-dlp", "--extract-audio")]

        self.assertEqual(reversed_order, ["missing", "auto", "both"])
        self.assertEqual(normal_order, ["both", "auto", "missing"])

    def test_long_titles_get_short_matching_names_that_stay_the_same_on_rerun(self):
        self.env["FAKE_LONG_TITLES"] = "1"
        self.run_script("--pl", PLAYLIST_URL)
        folder = self.playlist_folder()
        bulk = folder / "LingQ_Bulk_Import"

        self.assertEqual({f.stem for f in bulk.glob("*.mp3")}, LONG_TITLE_STEMS)
        self.assertEqual({f.stem for f in bulk.glob("*.srt")}, LONG_TITLE_STEMS)
        self.assertTrue(
            all(naming.byte_size(f.stem) <= limits.MAX_TITLE_BYTES for f in bulk.iterdir())
        )
        # The full titles are kept where nothing limits them.
        listed = (folder / "episodes.txt").read_text(encoding="utf-8")
        self.assertIn("Podcast de Historia y Cultura de México y el Mundo", listed)
        self.assertIn("La independencia y sus héroes", listed)

        # Every name is final: saved under its video ID, and nothing is left waiting to be renamed.
        extras = folder / "Extras"
        self.assertEqual(set(self.read_json(extras / "filenames.json").values()), LONG_TITLE_STEMS)
        self.assertEqual(self.read_json(extras / "pending_names.json"), {})
        self.assertEqual(
            {self.read_json(r)["filename_stem"] for r in extras.glob("*/report.json")},
            LONG_TITLE_STEMS,
        )

        self.run_script("--pl", PLAYLIST_URL)
        self.assertEqual({f.stem for f in bulk.glob("*.mp3")}, LONG_TITLE_STEMS)
        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 3)

    def test_episodes_using_automatic_captions_are_listed(self):
        self.run_script("--pl", PLAYLIST_URL, "--macwhisper", "never", expect=1)

        self.assertEqual(len(self.summary()["used_automatic_captions"]), 1)
        self.assertEqual(len(self.bulk_names()), 4)

    def test_old_layout_folder_is_left_untouched(self):
        folder = self.out / "Korean__PLTEST123"
        (folder / "Reports").mkdir(parents=True)
        (folder / "Reports" / "_playlist_config.json").write_text('{"language": "ko"}')

        result = self.run_script("--pl", PLAYLIST_URL, expect=2)

        self.assertIn("old layout", result.stderr)
        self.assertEqual([f.name for f in folder.iterdir()], ["Reports"])


class PlaylistNamingTests(unittest.TestCase):
    def test_duplicate_titles_get_stable_filenames(self):
        names = {}
        first = history.choose_episode_stem("abc1", "Conversation One", names)
        second = history.choose_episode_stem("abc2", "Conversation One", names)

        self.assertEqual(first, "Conversation One")
        self.assertEqual(second, "Conversation One [abc2]")
        self.assertEqual(history.choose_episode_stem("abc1", "Renamed Video", names), first)

    def test_refuses_to_mix_languages_in_one_playlist_folder(self):
        info = {"id": "PLTEST123", "title": "Renamed Playlist"}
        options = run_options.Options("es", [], False, None, "never", ("manual",), "srt", "bulk")
        entries = [{"id": "abc", "title": "Episode", "url": "https://youtube.com/watch?v=abc"}]

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            extras = base / "Old Playlist Title__PLTEST123" / "Extras"
            extras.mkdir(parents=True)
            (extras / "folder.json").write_text(json.dumps({"language": "ko"}))

            with (
                patch.object(youtube, "get_playlist_info", return_value=(info, entries)),
                self.assertRaisesRegex(errors.WorkflowError, "already contains ko transcripts"),
            ):
                runs.process_playlist(PLAYLIST_URL, base, options)


if __name__ == "__main__":
    unittest.main()
