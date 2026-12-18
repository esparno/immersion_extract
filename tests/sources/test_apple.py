"""Tests for Apple Podcasts links and lookups."""

import os
import unittest
from unittest import mock

from fake_podcast import FakePodcastHost, episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.sources import apple
from immersion_extract.errors import WorkflowError


class ParseLinkTests(unittest.TestCase):
    def test_a_show_link_in_its_usual_forms(self):
        for url, show, country in (
            (
                "https://podcasts.apple.com/us/podcast/radio-ambulante/id527614348",
                "527614348",
                "us",
            ),
            (
                "https://podcasts.apple.com/es/podcast/la-esc%C3%B3bula/id647849954?l=es",
                "647849954",
                "es",
            ),
            ("https://podcasts.apple.com/podcast/id527614348", "527614348", None),
            ("https://itunes.apple.com/mx/podcast/x/id557245173?mt=2", "557245173", "mx"),
            ("  https://podcasts.apple.com/us/podcast/x/id1?utm_source=chatgpt.com  ", "1", "us"),
        ):
            with self.subTest(url=url):
                link = apple.parse_link(url)
                self.assertEqual(
                    (link.show_id, link.episode_id, link.country), (show, None, country)
                )

    def test_an_episode_link_has_the_episode_too(self):
        link = apple.parse_link(
            "https://podcasts.apple.com/es/podcast/programa-635/id647849954?i=1000806903095"
        )

        self.assertEqual((link.show_id, link.episode_id), ("647849954", "1000806903095"))

    def test_other_addresses_are_not_apple_links(self):
        for url in (
            "https://www.youtube.com/watch?v=abc",
            "https://example.org/feed.xml",
            "https://podcasts.apple.com/us/browse",
            "https://notpodcasts.apple.com.evil.org/us/podcast/x/id1",
            "not a link",
            "",
        ):
            with self.subTest(url=url):
                self.assertIsNone(apple.parse_link(url))


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.host = FakePodcastHost()
        self.addCleanup(self.host.close)
        patched = mock.patch.dict(os.environ, {apple.BASE_VARIABLE: self.host.url})
        patched.start()
        self.addCleanup(patched.stop)
        self.link = apple.AppleLink("647849954", None, "es")

    def test_a_show_is_found_with_its_title_count_and_feed_address(self):
        self.host.add_feed([episode(1)])
        self.host.set_apple("647849954", "La escóbula", 717)

        show = apple.lookup_show(self.link)

        self.assertEqual(
            (show["collectionName"], show["trackCount"], show["feedUrl"]),
            ("La escóbula", 717, f"{self.host.url}/feed.xml"),
        )

    def test_the_store_in_the_address_is_tried_when_the_default_one_knows_nothing(self):
        self.host.set_apple("647849954", "Solo en España", 5, country="es")

        show = apple.lookup_show(self.link)

        self.assertEqual(show["collectionName"], "Solo en España")
        asked = [path for _, path in self.host.requests]
        self.assertNotIn("country", asked[0])
        self.assertIn("country=es", asked[1])

    def test_an_unknown_show_is_explained(self):
        with self.assertRaisesRegex(WorkflowError, "no show with the number 647849954"):
            apple.lookup_show(self.link)

    def test_a_show_without_a_public_feed_is_said_to_need_a_subscription(self):
        self.host.set_apple("647849954", "De Pago", 10, feed_path=None)

        with self.assertRaisesRegex(WorkflowError, "De Pago has no public feed.*subscription"):
            apple.lookup_show(self.link)

    def test_the_episodes_apple_lists_are_the_episodes_only_up_to_the_limit(self):
        episodes = [self.host.apple_episode(episode(n), 1000 + n) for n in range(1, 6)]
        self.host.set_apple("647849954", "Show", 5, episodes=episodes)

        listed = apple.list_episodes(self.link)

        self.assertEqual([e["trackName"] for e in listed], [f"Episodio {n}" for n in range(1, 6)])
        self.assertIn("limit=200", self.host.requests[0][1])
        self.assertIn("entity=podcastEpisode", self.host.requests[0][1])

    def test_lookups_go_only_to_https_addresses_or_localhost(self):
        for base, fine in (
            ("https://itunes.apple.com", True),
            ("http://localhost:5000", True),
            ("http://itunes.example.org", False),
            ("ftp://itunes.apple.com", False),
        ):
            with self.subTest(base=base), mock.patch.dict(os.environ, {apple.BASE_VARIABLE: base}):
                if fine:
                    self.assertEqual(apple._base(), base)
                else:
                    with self.assertRaises(WorkflowError):
                        apple._base()


if __name__ == "__main__":
    unittest.main()
