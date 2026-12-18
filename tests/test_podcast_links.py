"""End-to-end tests: episode links in a list, which can mix YouTube, Apple and audio."""

from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.sources import podcast_links
from podcast_case import APPLE_SHOW, PodcastRunTestCase


class UrlListRunTests(PodcastRunTestCase):
    def setUp(self):
        super().setUp()
        self.env["FAKE_APPLE_AUDIO"] = f"{self.host.url}/audio/apple.mp3"
        self.urls = self.root / "urls.txt"
        self.urls.write_text(
            "https://youtube.com/watch?v=both\n"
            f"{self.host.url}/audio/Solo_Audio.mp3\n"
            f"{APPLE_SHOW}?i=1000999\n"
        )

    def folders(self):
        return sorted(self.out.glob("*__*"))

    def test_youtube_apple_and_audio_links_can_be_mixed_in_one_list(self):
        self.run_script(self.urls)

        folders = self.folders()
        self.assertEqual(len(folders), 3)
        for folder in folders:
            self.assertEqual(len(list(folder.glob("*.srt"))), 1, folder.name)
            self.assertEqual(len(list(folder.glob("*.mp3"))), 1, folder.name)

    def test_each_link_is_fetched_the_way_its_source_does_it(self):
        self.run_script(self.urls)

        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 1)  # only the YouTube one
        self.assertEqual(len([c for c in self.calls("yt-dlp") if "-J" in c]), 2)  # YouTube, Apple
        self.assertEqual(
            self.audio_requests(),  # the first is the look for a title tag at the start of the file
            ["/audio/Solo_Audio.mp3", "/audio/Solo_Audio.mp3", "/audio/apple.mp3"],
        )

    def test_a_direct_audio_link_is_named_by_its_file_and_an_apple_one_by_its_title(self):
        self.run_script(self.urls)

        names = [f.name for f in self.folders()]
        self.assertIn(
            f"Solo Audio__{podcast_links.short_code(f'{self.host.url}/audio/Solo_Audio.mp3')}",
            names,
        )
        self.assertIn("Episodio de Apple__1000999", names)

    def test_a_title_given_after_the_link_names_the_episode(self):
        self.urls.write_text(f"{self.host.url}/audio/Solo_Audio.mp3 | Mi título  elegido\n")

        self.run_script(self.urls)

        (folder,) = self.folders()
        self.assertTrue(folder.name.startswith("Mi título elegido__"))
        self.assertEqual(len(list(folder.glob("Mi título elegido.mp3"))), 1)

    def test_a_title_in_the_files_tags_names_the_episode_when_none_is_given(self):
        self.env["FAKE_AUDIO_TITLE"] = "El título del archivo"
        self.urls.write_text(f"{self.host.url}/audio/Solo_Audio.mp3\n")

        self.run_script(self.urls)

        (folder,) = self.folders()
        self.assertTrue(folder.name.startswith("El título del archivo__"))

    def test_a_given_title_wins_over_the_files_tags(self):
        self.env["FAKE_AUDIO_TITLE"] = "El título del archivo"
        self.urls.write_text(f"{self.host.url}/audio/Solo_Audio.mp3 | El mío\n")

        self.run_script(self.urls)

        (folder,) = self.folders()
        self.assertTrue(folder.name.startswith("El mío__"))
        self.assertEqual(self.audio_requests(), ["/audio/Solo_Audio.mp3"])  # no look for a tag

    def test_a_file_with_no_title_tag_keeps_its_file_name(self):
        self.urls.write_text(f"{self.host.url}/audio/Solo_Audio.mp3\n")

        self.run_script(self.urls)

        (folder,) = self.folders()
        self.assertTrue(folder.name.startswith("Solo Audio__"))

    def test_an_address_that_is_not_youtube_or_apple_is_an_episodes_audio_whatever_it_ends_with(
        self,
    ):
        self.urls.write_text(f"{self.host.url}/audio/no-extension\n")

        self.run_script(self.urls)

        self.assertEqual(
            self.audio_requests(), ["/audio/no-extension"] * 2
        )  # a tag look, a download
        self.assertEqual(len(self.folders()), 1)
        self.assertEqual(self.calls("yt-dlp"), [])

    def test_a_second_run_skips_all_three_without_asking_anyone_again(self):
        self.run_script(self.urls)
        lookups = len([c for c in self.calls("yt-dlp") if "-J" in c])
        fetched = len(self.audio_requests())

        result = self.run_script(self.urls)

        self.assertEqual(self.skipped(result), 3)
        self.assertEqual(len([c for c in self.calls("yt-dlp") if "-J" in c]), lookups)
        self.assertEqual(len(self.audio_requests()), fetched)

    def test_a_whole_feed_in_the_list_fails_its_line_and_the_rest_carry_on(self):
        self.urls.write_text(f"{self.feed}\n{self.host.url}/audio/Solo_Audio.mp3\n")

        result = self.run_script(self.urls, expect=1)

        self.assertIn("not an audio file", result.stderr)
        self.assertIn("--playlist", result.stderr)
        self.assertEqual(len(self.folders()) - 1, 1)  # the feed's line made no episode

    def test_the_bulk_layout_takes_a_mixed_list_too(self):
        self.run_script(self.urls, "--layout", "bulk", "--batch-name", "Mezcla")

        bulk = self.out / "Mezcla" / "LingQ_Bulk_Import"
        self.assertEqual(len(list(bulk.glob("*.mp3"))), 3)
