"""End-to-end tests: running the command on a podcast show, from a feed or Apple."""

from fake_podcast import episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)
from podcast_case import APPLE_SHOW, OLDEST_FIRST, PodcastRunTestCase

from immersion_extract.sources import podcast_links


class FeedRunTests(PodcastRunTestCase):
    def test_a_feed_becomes_pairs_of_mp3_and_srt_without_youtube_tools(self):
        self.run_script("--pl", self.feed)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2", "Episodio 3"])
        bulk = self.show_folder() / "LingQ_Bulk_Import"
        self.assertEqual(len(list(bulk.glob("*.srt"))), 3)
        self.assertEqual(self.calls("yt-dlp"), [])  # no YouTube tools were needed
        self.assertEqual(len(self.calls("mw")), 3)

    def test_a_feed_at_an_ordinary_address_is_read_as_a_feed(self):
        plain = self.host.add_feed([episode(1)], path="/shows/perseguidos", title="Plano")

        self.run_script("--pl", plain)

        self.assertEqual(self.stems(), ["Episodio 1"])
        self.assertEqual(self.calls("yt-dlp"), [])

    def test_each_mp3_is_the_episodes_own_audio(self):
        self.run_script("--pl", self.feed)

        mp3 = self.show_folder() / "LingQ_Bulk_Import" / "Episodio 2.mp3"
        self.assertEqual(mp3.read_bytes(), b"FAKE MP3 /audio/ep2.mp3")

    def test_episodes_are_processed_oldest_first_though_the_feed_lists_newest_first(self):
        self.run_script("--pl", self.feed)

        self.assertEqual(self.audio_requests(), OLDEST_FIRST)

    def test_the_folder_is_named_after_the_show_with_a_short_code(self):
        self.run_script("--pl", self.feed)

        self.assertEqual(
            self.show_folder().name, f"Mi Podcast__{podcast_links.short_code(self.feed)}"
        )

    def test_the_episode_list_keeps_page_links_without_tracking_and_each_ones_id(self):
        self.run_script("--pl", self.feed)

        listed = (self.show_folder() / "episodes.txt").read_text(encoding="utf-8")
        self.assertIn("URL: https://example.org/episodes/1\n", listed)
        self.assertNotIn("utm_", listed)
        for guid in ("guid-1", "guid-2", "guid-3"):
            self.assertIn(f"ID: {podcast_links.short_code(guid)}", listed)

    def test_the_show_is_not_asked_about_each_episode_again(self):
        self.run_script("--pl", self.feed)

        self.assertEqual([p for _, p in self.host.requests].count("/feed.xml"), 1)

    def test_a_second_run_skips_finished_episodes_without_fetching_any_audio(self):
        self.run_script("--pl", self.feed)
        fetched = len(self.audio_requests())

        result = self.run_script("--pl", self.feed)

        self.assertEqual(len(self.audio_requests()), fetched)
        self.assertEqual(self.skipped(result), 3)
        self.assertEqual(len(self.calls("mw")), 3)  # nothing was transcribed again

    def test_a_limit_does_the_oldest_first_and_the_next_run_continues(self):
        self.run_script("--pl", self.feed, "--limit", "2")
        self.assertEqual(self.audio_requests(), OLDEST_FIRST[:2])

        self.run_script("--pl", self.feed, "--limit", "2")
        self.assertEqual(self.audio_requests(), OLDEST_FIRST)

    def test_reverse_starts_with_the_newest(self):
        self.run_script("--pl", self.feed, "--reverse")

        self.assertEqual(self.audio_requests(), OLDEST_FIRST[::-1])

    def test_an_episode_that_fails_to_download_fails_alone(self):
        self.host.audio_status["/audio/ep2.mp3"] = 404

        result = self.run_script("--pl", self.feed, expect=1)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])
        self.assertIn("answered with HTTP 404", result.stderr)

    def test_episodes_with_the_same_title_are_told_apart_by_their_date(self):
        self.host.add_feed(
            [
                episode(2, title="Charla", date="Fri, 05 Jan 2024 08:00:00 +0000"),
                episode(1, title="Charla", date="Wed, 03 Jan 2024 08:00:00 +0000"),
            ]
        )

        self.run_script("--pl", self.feed)

        self.assertEqual(self.stems(), ["Charla", "Charla [2024-01-05]"])

    def test_a_link_to_one_episode_is_not_a_playlist(self):
        result = self.run_script("--pl", f"{self.host.url}/audio/ep1.mp3", expect=2)

        self.assertIn("one episode", result.stderr)
        self.assertEqual(self.audio_requests(), [])


class AppleShowRunTests(PodcastRunTestCase):
    def setUp(self):
        super().setUp()
        self.apple_episodes = [
            self.host.apple_episode(episode(n), 1000 + n) for n in range(5, 0, -1)
        ]

    def test_an_apple_show_uses_the_feed_it_points_to_and_is_named_by_apples_number(self):
        self.host.set_apple("647849954", "Mi Podcast", 3, episodes=self.apple_episodes[:2])

        result = self.run_script("--pl", APPLE_SHOW)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2", "Episodio 3"])
        self.assertEqual(self.show_folder().name, "Mi Podcast__647849954")
        self.assertIn("Apple lists 2 episodes, the feed has 3; using the feed", result.stdout)

    def test_the_apple_list_is_used_when_it_has_more_episodes(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_episodes)

        result = self.run_script("--pl", APPLE_SHOW)

        self.assertEqual(len(self.stems()), 5)
        self.assertIn("using the Apple list", result.stdout)

    def test_the_choice_can_be_forced_from_the_command_line(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_episodes)

        self.run_script("--pl", APPLE_SHOW, "--episode-list", "rss")

        self.assertEqual(len(self.stems()), 3)

    def test_an_invalid_choice_is_refused(self):
        result = self.run_script("--pl", APPLE_SHOW, "--episode-list", "spotify", expect=2)

        self.assertIn("invalid choice", result.stderr)

    def test_a_show_with_no_public_feed_stops_the_run_with_the_reason(self):
        self.host.set_apple("647849954", "De Pago", 3, feed_path=None)

        result = self.run_script("--pl", APPLE_SHOW, expect=2)

        self.assertIn("no public feed", result.stderr)
        self.assertIn("subscription", result.stderr)
        self.assertFalse(list(self.out.glob("*__*")))

    def test_a_link_to_one_apple_episode_is_not_a_playlist(self):
        result = self.run_script("--pl", f"{APPLE_SHOW}?i=1000123", expect=2)

        self.assertIn("one episode", result.stderr)
