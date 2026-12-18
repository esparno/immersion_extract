"""What the podcast run tests share: a fake podcast host and LingQ, and a feed to run against."""

from fake_lingq import UploadTestCase
from fake_podcast import FakePodcastHost, episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)


APPLE_SHOW = "https://podcasts.apple.com/us/podcast/mi-podcast/id647849954"


OLDEST_FIRST = ["/audio/ep1.mp3", "/audio/ep2.mp3", "/audio/ep3.mp3"]


class PodcastRunTestCase(UploadTestCase):
    def setUp(self):
        super().setUp()
        self.host = FakePodcastHost()
        self.addCleanup(self.host.close)
        self.env["APPLE_PODCASTS_API"] = self.host.url
        self.feed = self.host.add_feed([episode(3), episode(2), episode(1)], title="Mi Podcast")

    def write_config(self, **sections):
        sections["output"] = {"language": "es", **sections.get("output", {})}  # the feeds are
        super().write_config(**sections)

    def show_folder(self):
        (folder,) = self.out.glob("*__*")
        return folder

    def stems(self):
        return sorted(p.stem for p in (self.show_folder() / "LingQ_Bulk_Import").glob("*.mp3"))

    def audio_requests(self):
        return [p for m, p in self.host.requests if m == "GET" and p.startswith("/audio/")]

    def skipped(self, result):
        return result.stdout.count("Skipped download")
