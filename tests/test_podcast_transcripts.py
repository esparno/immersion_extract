"""End-to-end tests: transcripts published in a feed, and each source's own settings."""

import json

from fake_podcast import episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from podcast_case import APPLE_SHOW, PodcastRunTestCase


SRT = (
    "1\n00:00:00,000 --> 00:00:02,000\nHola a todos\n\n"
    "2\n00:00:02,000 --> 00:00:04,000\nBienvenidos al podcast\n"
)


VTT = "WEBVTT\n\n00:00.000 --> 00:02.000\nHola a todos\n\n00:02.000 --> 00:04.000\nBienvenidos\n"


class FeedWithTranscripts(PodcastRunTestCase):
    """A feed where two of three episodes have a transcript, and the run is in Spanish."""

    def setUp(self):
        super().setUp()
        self.host.audio_bytes["/transcripts/ep1.srt"] = SRT.encode()
        self.host.audio_bytes["/transcripts/ep2.vtt"] = VTT.encode()
        self.host.add_feed(
            [
                episode(3),
                episode(2, transcript="/transcripts/ep2.vtt", transcript_type="text/vtt"),
                episode(1, transcript="/transcripts/ep1.srt"),
            ],
            title="Mi Podcast",
        )

    def reports(self):
        found = {}
        for path in self.show_folder().rglob("report.json"):
            report = json.loads(path.read_text(encoding="utf-8"))
            if "filename_stem" in report:
                found[report["filename_stem"]] = report
        return found

    def srt(self, stem):
        return (self.show_folder() / "LingQ_Bulk_Import" / f"{stem}.srt").read_text(
            encoding="utf-8"
        )

    def run_in_spanish(self, *args, **more):
        return self.run_script(*args, "-l", "es", **more)


class FeedTranscriptTests(FeedWithTranscripts):
    """A transcript the feed publishes is the podcast's "manual" transcript."""

    def test_an_episode_with_a_feed_transcript_uses_it_and_skips_macwhisper(self):
        self.run_in_spanish("--pl", self.feed)

        reports = self.reports()
        self.assertEqual(reports["Episodio 1"]["import_source"], "manual")
        self.assertEqual(reports["Episodio 2"]["import_source"], "manual")
        self.assertEqual(reports["Episodio 3"]["import_source"], "macwhisper")
        self.assertIn("Hola a todos", self.srt("Episodio 1"))
        self.assertIn("Bienvenidos", self.srt("Episodio 2"))  # a VTT file, converted
        self.assertEqual(len(self.calls("mw")), 1)  # only the one without a transcript
        self.assertEqual(reports["Episodio 1"]["sources"]["auto"]["status"], "not_available")

    def test_a_transcript_in_another_language_is_not_used(self):
        self.host.add_feed(
            [episode(1, transcript="/transcripts/ep1.srt", transcript_language="en")],
            title="Mi Podcast",
        )

        self.run_in_spanish("--pl", self.feed)

        self.assertEqual(self.reports()["Episodio 1"]["import_source"], "macwhisper")

    def test_a_transcript_that_cannot_be_read_falls_back_to_macwhisper(self):
        self.host.audio_bytes["/transcripts/ep1.srt"] = b"this is not subtitles"

        result = self.run_in_spanish("--pl", self.feed, expect=1)

        self.assertEqual(self.reports()["Episodio 1"]["import_source"], "macwhisper")
        self.assertIn("FAILED [manual]", result.stderr)
        self.assertFalse(
            list(self.show_folder().rglob("Episodio 1/manual.srt"))
        )  # the bad text isn't kept

    def test_a_rerun_with_rebuild_reuses_the_saved_transcript(self):
        self.run_in_spanish("--pl", self.feed)
        before = [p for m, p in self.host.requests if p.startswith("/transcripts/")]

        self.run_in_spanish("--pl", self.feed, "--rebuild")

        after = [p for m, p in self.host.requests if p.startswith("/transcripts/")]
        self.assertEqual(after, before)

    def test_an_apple_show_gets_the_transcripts_of_its_feed(self):
        feed_episodes = [
            episode(2, transcript="/transcripts/ep2.vtt"),
            episode(1, transcript="/transcripts/ep1.srt"),
        ]
        self.host.set_apple(
            "647849954",
            "Mi Podcast",
            count=2,
            episodes=[self.host.apple_episode(ep, 1000 + i) for i, ep in enumerate(feed_episodes)],
        )

        self.run_in_spanish("--pl", APPLE_SHOW, "--episode-list", "apple")

        reports = self.reports()
        self.assertEqual(reports["Episodio 1"]["import_source"], "manual")
        self.assertEqual(reports["Episodio 2"]["import_source"], "manual")


class SourceSettingsTests(FeedWithTranscripts):
    """The settings of each source, and the command-line options that win over them."""

    def test_the_podcast_macwhisper_setting_applies_to_podcasts(self):
        self.write_config(sources__podcast={"macwhisper": "always"})

        self.run_in_spanish("--pl", self.feed)

        self.assertEqual(len(self.calls("mw")), 3)  # even where the feed has a transcript
        self.assertEqual(self.reports()["Episodio 1"]["macwhisper_setting"], "always")
        self.assertEqual(self.reports()["Episodio 1"]["import_source"], "manual")  # priority

    def test_the_podcast_priority_setting_applies_to_podcasts(self):
        self.write_config(
            sources__podcast={"macwhisper": "always", "priority": "macwhisper, manual"}
        )

        self.run_in_spanish("--pl", self.feed)

        reports = self.reports()
        self.assertEqual({r["import_source"] for r in reports.values()}, {"macwhisper"})
        self.assertEqual(reports["Episodio 1"]["priority"], ["macwhisper", "manual"])

    def test_the_youtube_section_does_not_touch_podcasts(self):
        self.write_config(sources__youtube={"macwhisper": "never", "priority": "auto"})

        self.run_in_spanish("--pl", self.feed)

        self.assertEqual(len(self.calls("mw")), 1)
        self.assertEqual(self.reports()["Episodio 1"]["priority"], ["manual", "macwhisper", "auto"])

    def test_a_command_line_option_wins_over_the_source_setting(self):
        self.write_config(sources__podcast={"macwhisper": "never", "priority": "manual"})

        self.run_in_spanish("--pl", self.feed, "--macwhisper", "always", "--priority", "macwhisper")

        reports = self.reports()
        self.assertEqual({r["import_source"] for r in reports.values()}, {"macwhisper"})
        self.assertEqual(reports["Episodio 1"]["macwhisper_setting"], "always")
        self.assertEqual(reports["Episodio 1"]["priority"], ["macwhisper"])
        self.assertEqual(len(self.calls("mw")), 3)

    def test_a_source_setting_wins_over_the_general_one(self):
        self.write_config(
            transcription={"macwhisper": "never"}, sources__podcast={"macwhisper": "always"}
        )

        self.run_in_spanish("--pl", self.feed)

        self.assertEqual(len(self.calls("mw")), 3)

    def test_the_general_setting_applies_when_the_source_sets_none(self):
        self.write_config(transcription={"macwhisper": "always"})

        self.run_in_spanish("--pl", self.feed)

        self.assertEqual(len(self.calls("mw")), 3)

    def test_missing_any_runs_a_podcast_as_no_manual(self):
        self.run_in_spanish("--pl", self.feed, "--macwhisper", "missing_any")

        self.assertEqual(self.reports()["Episodio 1"]["macwhisper_setting"], "no_manual")
        self.assertEqual(len(self.calls("mw")), 1)  # only the episode with no transcript

    def test_priority_is_checked(self):
        result = self.run_in_spanish("--pl", self.feed, "--priority", "manual,magic", expect=2)

        self.assertIn("priority must list some of", result.stderr)

    def test_the_podcast_episode_list_setting_applies_and_the_option_wins(self):
        self.host.set_apple(
            "647849954", "Mi Podcast", count=1, episodes=[self.host.apple_episode(episode(1), 1001)]
        )
        self.write_config(sources__podcast={"episode_list": "apple"})

        result = self.run_in_spanish("--pl", APPLE_SHOW)
        self.assertIn("Using the Apple list, as asked", result.stdout)

        result = self.run_in_spanish("--pl", APPLE_SHOW, "--episode-list", "rss")
        self.assertIn("Using the feed, as asked", result.stdout)
