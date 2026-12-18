"""Tests for the plain web requests behind podcast support."""

import tempfile
import unittest
from pathlib import Path

from fake_podcast import FakePodcastHost, episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.sources import fetch
from immersion_extract.errors import WorkflowError


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.host = FakePodcastHost()
        self.addCleanup(self.host.close)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def test_a_web_address_gives_its_body_and_says_who_is_asking(self):
        url = self.host.add_feed([episode(1)])

        self.assertIn(b"<channel>", fetch.get_bytes(url))
        self.assertEqual(self.host.requests, [("GET", "/feed.xml")])

    def test_json_is_read_and_something_else_is_explained(self):
        self.host.set_apple("1", "Show", 1)

        data = fetch.get_json(f"{self.host.url}/lookup?id=1&entity=podcast")
        self.assertEqual(data["results"][0]["collectionName"], "Show")
        with self.assertRaisesRegex(WorkflowError, "did not answer with JSON"):
            fetch.get_json(f"{self.host.url}/audio/ep1.mp3")

    def test_a_download_is_saved_whole_and_leaves_no_partial_file(self):
        target = self.folder / "a.mp3"

        size = fetch.download(f"{self.host.url}/audio/ep1.mp3", target)

        self.assertEqual(target.read_bytes(), b"FAKE MP3 /audio/ep1.mp3")
        self.assertEqual(size, target.stat().st_size)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["a.mp3"])

    def test_redirects_are_followed(self):
        target = self.folder / "a.mp3"

        fetch.download(f"{self.host.url}/go/audio/ep1.mp3", target)

        self.assertEqual(target.read_bytes(), b"FAKE MP3 /audio/ep1.mp3")

    def test_a_refused_download_says_it_needs_a_login_and_saves_nothing(self):
        self.host.audio_status["/audio/ep1.mp3"] = 403
        target = self.folder / "a.mp3"

        with self.assertRaises(fetch.AccessDeniedError):
            fetch.download(f"{self.host.url}/audio/ep1.mp3", target)

        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_missing_file_is_an_ordinary_error_not_a_login_problem(self):
        with self.assertRaises(WorkflowError) as caught:
            fetch.get_bytes(f"{self.host.url}/nope")

        self.assertNotIsInstance(caught.exception, fetch.AccessDeniedError)
        self.assertIn("HTTP 404", str(caught.exception))

    def test_a_server_that_cannot_be_reached_is_explained(self):
        with self.assertRaisesRegex(WorkflowError, "Could not reach"):
            fetch.get_bytes("http://127.0.0.1:9/feed.xml", timeout=2)

    def test_only_web_addresses_are_fetched(self):
        for url in ("file:///etc/hosts", "ftp://example.org/a.mp3", "not a url"):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(WorkflowError, "Not a web address"),
            ):
                fetch.get_bytes(url)


if __name__ == "__main__":
    unittest.main()
