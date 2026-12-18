"""End-to-end tests: the command run on podcasts, against stand-ins for the hosts and LingQ."""

import json
import unittest
from pathlib import Path

from fake_lingq import COURSE_ID, UploadTestCase
from fake_podcast import FakePodcastHost, episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.lingq import api, reading
from immersion_extract.sources import podcast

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


class LeftOutTests(PodcastRunTestCase):
    """Episodes skipped on purpose are told about, are not failures, and are looked at again."""

    def report_of(self, stem):
        for path in self.show_folder().rglob("report.json"):
            report = json.loads(path.read_text(encoding="utf-8"))
            if report.get("filename_stem") == stem:
                return report
        raise AssertionError(f"no report for {stem}")

    def test_an_episode_that_needs_a_login_is_left_out_and_the_run_succeeds(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403

        result = self.run_script("--pl", self.feed)  # exit status 0: not a failure

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])
        self.assertIn("SKIPPED: the audio needs a login", result.stdout)
        self.assertIn("2 fully complete; 0 partial/failed; 1 left out", result.stdout)
        self.assertIn("Left out: Episodio 2: the audio needs a login", result.stdout)
        report = self.report_of("Episodio 2")
        self.assertEqual(report["status"], "skipped")
        self.assertIn("login", report["skip_reason"])
        run = json.loads((self.show_folder() / "report.json").read_text(encoding="utf-8"))
        self.assertEqual([x["title"] for x in run["left_out"]], ["Episodio 2"])

    def test_a_left_out_episode_stays_left_out_and_nothing_is_asked_of_its_host_again(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403
        self.run_script("--pl", self.feed)
        del self.host.audio_status["/audio/ep2.mp3"]
        asked = len(self.audio_requests())

        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])
        self.assertEqual(self.skipped(result), 3)
        self.assertIn("left out earlier: the audio needs a login", result.stdout)
        self.assertEqual(len(self.audio_requests()), asked)

    def test_retry_looks_at_left_out_episodes_again(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403
        self.run_script("--pl", self.feed)
        del self.host.audio_status["/audio/ep2.mp3"]

        result = self.run_script("--pl", self.feed, "--retry")

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2", "Episodio 3"])
        self.assertEqual(self.skipped(result), 2)  # the finished two
        self.assertEqual(self.report_of("Episodio 2")["status"], "complete")

    def test_many_left_out_episodes_do_not_make_a_limited_run_walk_through_them_again(self):
        for n in (1, 2):
            self.host.audio_status[f"/audio/ep{n}.mp3"] = 403
        self.run_script("--pl", self.feed)  # ep1 and ep2 are left out, ep3 is done
        asked = len(self.audio_requests())

        self.run_script("--pl", self.feed, "--limit", "1")

        self.assertEqual(len(self.audio_requests()), asked)  # none of them was asked about

    def test_a_left_out_episode_uses_up_the_limit_and_the_next_run_goes_on(self):
        self.host.audio_status["/audio/ep1.mp3"] = 403  # the oldest

        self.run_script("--pl", self.feed, "--limit", "1")
        self.assertEqual(self.stems(), [])

        self.run_script("--pl", self.feed, "--limit", "1")
        self.assertEqual(self.stems(), ["Episodio 2"])

    def test_an_episode_that_is_not_mp3_or_m4a_is_left_out_without_asking_for_its_audio(self):
        self.host.add_feed(
            [episode(3), episode(2, type="audio/wav"), episode(1)], title="Mi Podcast"
        )

        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])
        self.assertIn(
            "SKIPPED: its audio is audio/wav; only MP3 and M4A are supported", result.stdout
        )
        self.assertNotIn("/audio/ep2.mp3", self.audio_requests())

    def test_an_episode_over_lingqs_size_limit_is_downloaded_not_left_out(self):
        self.host.add_feed(
            [episode(3), episode(2, size=250 * 1024 * 1024), episode(1)], title="Mi Podcast"
        )  # the feed says 250 MB; the host serves a few bytes, so the short-audio check is off

        result = self.run_script("--pl", self.feed, "--allow-short-audio")

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2", "Episodio 3"])
        self.assertNotIn("SKIPPED", result.stdout)

    def test_audio_much_shorter_than_the_feed_says_is_left_out_and_not_kept(self):
        self.host.add_feed(
            [episode(3), episode(2, size=5_000_000), episode(1)], title="Mi Podcast"
        )  # the feed says 5 MB; the host serves a few bytes

        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])
        self.assertIn(
            "SKIPPED: the audio is much shorter than the feed says: the server sends", result.stdout
        )
        self.assertEqual(list(self.show_folder().rglob("*.part")), [])

    def test_the_message_says_what_was_measured_and_allow_short_audio_overrides_it(self):
        self.host.add_feed([episode(3), episode(2, size=5_000_000), episode(1)], title="Mi Podcast")

        result = self.run_script("--pl", self.feed)
        self.assertIn("the server sends 0 KB, the feed says 4.8 MB", result.stdout)
        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 3"])

        self.run_script("--pl", self.feed, "--allow-short-audio")
        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2", "Episodio 3"])

    def test_a_title_that_looks_like_a_preview_is_only_warned_about(self):
        self.host.add_feed([episode(1, title="Avance (preview)")], title="Mi Podcast")

        result = self.run_script("--pl", self.feed)

        self.assertIn("looks like a preview", result.stdout)
        self.assertEqual(self.stems(), ["Avance (preview)"])

    def test_left_out_episodes_in_a_url_list_are_listed_and_are_not_failures(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403
        urls = self.root / "urls.txt"
        urls.write_text(f"{self.host.url}/audio/ep2.mp3\n{self.host.url}/audio/ep1.mp3\n")

        result = self.run_script(urls)

        self.assertIn("1 succeeded; 0 failed; 1 left out", result.stdout)
        self.assertIn("Left out: ", result.stdout)

    def test_left_out_episodes_are_not_uploaded_and_do_not_break_uploading(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403

        result = self.run_script("--pl", self.feed, "--upload")

        titles = self.lingq.titles(COURSE_ID)
        self.assertEqual(sorted(titles), ["Episodio 1", "Episodio 3"])
        self.assertIn("Success: 2 lessons uploaded", result.stdout)


class LanguageRunTests(PodcastRunTestCase):
    def setUp(self):
        super().setUp()
        self.english = self.host.add_feed(
            [episode(2), episode(1)], path="/en.xml", title="Mi Podcast", language="en"
        )

    def test_a_show_in_another_language_stops_before_anything_is_fetched(self):
        result = self.run_script("--pl", self.english, expect=2)

        self.assertIn("--any-language", result.stderr)
        self.assertEqual(self.audio_requests(), [])

    def test_any_language_processes_it_with_a_warning(self):
        result = self.run_script("--pl", self.english, "--any-language")

        self.assertEqual(result.stdout.count("processing it anyway"), 1)  # once, not per episode
        self.assertNotIn("this episode seems", result.stdout)
        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2"])

    def test_another_regional_variant_of_the_language_is_accepted(self):
        mexican = self.host.add_feed(
            [episode(1)], path="/mx.xml", title="Mi Podcast", language="es-MX"
        )

        self.run_script("--pl", mexican)

        self.assertEqual(self.stems(), ["Episodio 1"])

    def test_the_language_option_can_name_the_shows_language(self):
        self.run_script("--pl", self.english, "-l", "en")

        self.assertEqual(self.stems(), ["Episodio 1", "Episodio 2"])


class M4ARunTests(PodcastRunTestCase):
    """M4A episodes are kept as M4A: nothing is converted."""

    def setUp(self):
        super().setUp()
        self.host.add_feed(
            [
                episode(3),
                episode(2, audio="/audio/ep2.m4a", type="audio/x-m4a"),
                episode(1, audio="/audio/ep1.m4a", type="audio/mp4"),
            ],
            title="Mi Podcast",
        )

    def bulk(self):
        return self.show_folder() / "LingQ_Bulk_Import"

    def test_m4a_episodes_are_delivered_as_m4a_beside_their_srt(self):
        self.run_script("--pl", self.feed)

        self.assertEqual(
            sorted(p.name for p in self.bulk().iterdir()),
            [
                "Episodio 1.m4a",
                "Episodio 1.srt",
                "Episodio 2.m4a",
                "Episodio 2.srt",
                "Episodio 3.mp3",
                "Episodio 3.srt",
            ],
        )
        self.assertEqual((self.bulk() / "Episodio 2.m4a").read_bytes(), b"FAKE MP3 /audio/ep2.m4a")
        self.assertEqual(self.calls("ffmpeg"), [])  # nothing was converted

    def test_macwhisper_is_given_the_m4a_file(self):
        self.run_script("--pl", self.feed)

        audio = [c[c.index("transcribe") + 1] for c in self.calls("mw")]
        self.assertEqual(sorted(Path(a).suffix for a in audio), [".m4a", ".m4a", ".mp3"])

    def test_a_rerun_skips_m4a_episodes_without_fetching_them_again(self):
        self.run_script("--pl", self.feed)
        asked = len(self.audio_requests())

        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.skipped(result), 3)
        self.assertEqual(len(self.audio_requests()), asked)

    def test_m4a_episodes_are_uploaded_with_their_srt_in_order(self):
        self.run_script("--pl", self.feed, "--upload")

        sent = [name for r in self.lingq.requests for name, _ in r["files"]]
        self.assertEqual(
            sent,
            [
                "Episodio 1.m4a",
                "Episodio 1.srt",
                "Episodio 2.m4a",
                "Episodio 2.srt",
                "Episodio 3.mp3",
                "Episodio 3.srt",
            ],
        )
        self.assertEqual(
            sorted(self.lingq.titles(COURSE_ID)), ["Episodio 1", "Episodio 2", "Episodio 3"]
        )

    def test_episodes_with_the_same_title_keep_their_m4a_when_told_apart_by_date(self):
        self.host.add_feed(
            [
                episode(2, title="Igual", audio="/audio/a.m4a", type="audio/x-m4a"),
                episode(1, title="Igual", audio="/audio/b.m4a", type="audio/x-m4a"),
            ],
            title="Mi Podcast",
        )

        self.run_script("--pl", self.feed)

        self.assertEqual(
            sorted(p.name for p in self.bulk().glob("*.m4a")),
            ["Igual [2024-01-02].m4a", "Igual.m4a"],  # the older keeps the plain title,
        )

    def test_a_direct_m4a_link_in_the_list_makes_an_m4a_in_its_folder_and_uploads_it(self):
        urls = self.root / "urls.txt"
        urls.write_text(f"{self.host.url}/audio/Solo_Audio.m4a\n")

        self.run_script(urls, "--upload", "--course-name", "Mi Curso")

        (folder,) = self.folders_of_list()
        self.assertEqual(
            [name for r in self.lingq.requests for name, _ in r["files"]],
            ["Solo Audio.m4a", "Solo Audio.srt"],
        )
        self.assertEqual(
            sorted(p.suffix for p in folder.iterdir() if p.suffix != ".txt" and p.is_file()),
            [".m4a", ".srt"],
        )

    def folders_of_list(self):
        return sorted(self.out.glob("*__*"))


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

        self.assertEqual(self.show_folder().name, f"Mi Podcast__{podcast.short_code(self.feed)}")

    def test_the_episode_list_keeps_page_links_without_tracking_and_each_ones_id(self):
        self.run_script("--pl", self.feed)

        listed = (self.show_folder() / "episodes.txt").read_text(encoding="utf-8")
        self.assertIn("URL: https://example.org/episodes/1\n", listed)
        self.assertNotIn("utm_", listed)
        for guid in ("guid-1", "guid-2", "guid-3"):
            self.assertIn(f"ID: {podcast.short_code(guid)}", listed)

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
            f"Solo Audio__{podcast.short_code(f'{self.host.url}/audio/Solo_Audio.mp3')}", names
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


class ToolRequirementTests(PodcastRunTestCase):
    """A podcast needs no yt-dlp or ffmpeg, so a run without them still works."""

    def setUp(self):
        super().setUp()
        bin_dir = self.root / "bin"
        for tool in ("yt-dlp", "ffmpeg"):
            (bin_dir / tool).unlink()
        self.env["PATH"] = f"{bin_dir}:/usr/bin:/bin"  # no real yt-dlp or ffmpeg either

    def test_a_feed_runs_without_yt_dlp_and_ffmpeg(self):
        self.run_script("--pl", self.feed)

        self.assertEqual(len(self.stems()), 3)

    def test_a_direct_audio_link_runs_without_them_too(self):
        urls = self.root / "urls.txt"
        urls.write_text(f"{self.host.url}/audio/ep1.mp3\n")

        self.run_script(urls)

    def test_splitting_needs_ffmpeg_and_says_so_before_anything_is_downloaded(self):
        result = self.run_script("--pl", self.feed, "--split", expect=2)

        self.assertIn("Install these tools first: ffmpeg", result.stderr)
        self.assertEqual(self.audio_requests(), [])

    def remove_mw(self):
        (self.root / "bin" / "mw").unlink()

    def test_without_mw_always_stops_the_run_before_anything_is_downloaded(self):
        self.remove_mw()

        result = self.run_script("--pl", self.feed, "--macwhisper", "always", expect=2)

        self.assertIn("'mw' isn't installed", result.stderr)
        self.assertIn("macwhisper = always needs it", result.stderr)
        self.assertEqual(self.audio_requests(), [])

    def test_without_mw_other_modes_go_on_with_a_note_and_each_episode_says_why_it_failed(self):
        self.remove_mw()

        result = self.run_script("--pl", self.feed, expect=1)

        self.assertIn("Note: MacWhisper's command-line tool 'mw' isn't installed", result.stdout)
        self.assertIn("will fail", result.stdout)
        self.assertIn("so this episode can't be transcribed", result.stderr)

    def test_without_mw_there_is_no_note_when_transcribing_is_off(self):
        self.remove_mw()

        result = self.run_script("--pl", self.feed, "--macwhisper", "never", expect=1)

        self.assertNotIn("isn't installed", result.stdout)

    def test_with_mw_there_is_no_note(self):
        result = self.run_script("--pl", self.feed)

        self.assertNotIn("isn't installed", result.stdout)

    def test_a_youtube_link_needs_yt_dlp_and_ffmpeg(self):
        result = self.run_script(self.write_urls("both"), expect=2)

        self.assertIn("Install these tools first: ffmpeg, yt-dlp", result.stderr)

    def test_an_apple_episode_link_needs_yt_dlp(self):
        urls = self.root / "urls.txt"
        urls.write_text(f"{APPLE_SHOW}?i=1000999\n")

        result = self.run_script(urls, expect=2)

        self.assertIn("Install these tools first: yt-dlp", result.stderr)


class CounterTests(PodcastRunTestCase):
    """The [n/total] in front of each episode counts the episodes the run works on."""

    def numbers(self, result):
        return [line.split()[0] for line in result.stdout.splitlines() if line.startswith("[")]

    def test_the_total_is_the_limit_when_there_is_more_to_do(self):
        result = self.run_script("--pl", self.feed, "--limit", "2")

        self.assertEqual(self.numbers(result), ["[1/2]", "[2/2]"])

    def test_without_a_limit_the_total_is_everything_to_do(self):
        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.numbers(result), ["[1/3]", "[2/3]", "[3/3]"])

    def test_a_later_run_starts_again_from_one_with_what_is_left(self):
        self.run_script("--pl", self.feed, "--limit", "2")

        result = self.run_script("--pl", self.feed, "--limit", "2")

        self.assertEqual(self.numbers(result), ["[1/1]"])

    def test_finished_episodes_are_skipped_without_a_number(self):
        self.run_script("--pl", self.feed, "--limit", "2")

        result = self.run_script("--pl", self.feed)

        skipped = [line for line in result.stdout.splitlines() if "Skipped download" in line]
        self.assertEqual(len(skipped), 2)
        self.assertTrue(all(not line.startswith("[") for line in skipped))

    def test_a_left_out_episode_has_a_number_like_any_other(self):
        self.host.audio_status["/audio/ep2.mp3"] = 403

        result = self.run_script("--pl", self.feed)

        self.assertEqual(self.numbers(result), ["[1/3]", "[2/3]", "[3/3]"])
        self.assertIn("Left out:", result.stdout)

    def test_a_url_list_is_counted_the_same_way(self):
        urls = self.root / "urls.txt"
        urls.write_text("".join(f"{self.host.url}/audio/ep{n}.mp3\n" for n in (1, 2, 3)))

        first = self.run_script(urls, "--limit", "2")
        second = self.run_script(urls, "--limit", "2")

        self.assertEqual(self.numbers(first), ["[1/2]", "[2/2]"])
        self.assertEqual(self.numbers(second), ["[1/1]"])


class UploadRunTests(PodcastRunTestCase):
    def setUp(self):
        super().setUp()
        # Numbered so that date order and alphabetical order differ: 10, 9, 2.
        self.feed = self.host.add_feed(
            [
                episode(3, title="Episodio 2", date="Wed, 03 Jan 2024 08:00:00 +0000"),
                episode(2, title="Episodio 9", date="Tue, 02 Jan 2024 08:00:00 +0000"),
                episode(1, title="Episodio 10", date="Mon, 01 Jan 2024 08:00:00 +0000"),
            ],
            title="Mi Podcast",
        )

    def sent_titles(self):
        return [lesson["title"] for r in self.lingq.requests for lesson in r["lessons"]]

    def test_a_podcast_is_uploaded_in_the_order_of_its_dates(self):
        self.run_script("--pl", self.feed, "--upload")

        self.assertEqual(self.sent_titles(), ["Episodio 10", "Episodio 9", "Episodio 2"])

    def test_the_lessons_found_in_the_folder_are_in_that_order_and_carry_no_youtube_link(self):
        self.run_script("--pl", self.feed)

        lessons, _ = reading.find_lessons(self.show_folder())

        self.assertEqual([x.title for x in lessons], ["Episodio 10", "Episodio 9", "Episodio 2"])
        self.assertEqual([x.link for x in lessons], [None, None, None])

    def test_no_video_is_put_on_a_podcast_lesson_and_the_summary_does_not_ask_for_one(self):
        result = self.run_script("--pl", self.feed, "--upload")

        self.assertTrue(all("video" not in body for _, body, _ in self.lingq.patches))
        self.assertNotIn("Adding YouTube videos", result.stdout)
        self.assertNotIn("no YouTube video", result.stdout)
        self.assertIn("Success: 3 lessons uploaded", result.stdout)

    def test_each_lesson_gets_the_episodes_page_as_its_source_without_tracking(self):
        result = self.run_script("--pl", self.feed, "--upload")

        sources = {x["title"]: x.get("source") for x in self.lingq.lessons}
        self.assertEqual(
            sources,
            {
                "Episodio 10": "https://example.org/episodes/1",
                "Episodio 9": "https://example.org/episodes/2",
                "Episodio 2": "https://example.org/episodes/3",
            },
        )
        self.assertEqual({tuple(body) for _, body, _ in self.lingq.patches}, {("originalUrl",)})
        self.assertIn("Added source links to 3 lessons.", result.stdout)

    def test_lessons_lingq_is_still_reading_get_their_source_link_once_it_is_ready(self):
        self.lingq.locked_updates = 10  # "locked" for a good while: LingQ reads each lesson's text

        result = self.run_script("--pl", self.feed, "--upload")

        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertEqual({x.get("source") is not None for x in self.lingq.lessons}, {True})

    def test_a_lesson_locked_when_it_is_checked_still_gets_its_source_link(self):
        self.lingq.locked_reads = 6  # LingQ accepts the link, then won't show the lesson yet

        result = self.run_script("--pl", self.feed, "--upload")

        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertIn("LingQ is still working on a lesson; trying again", result.stdout)
        self.assertEqual({x.get("source") is not None for x in self.lingq.lessons}, {True})

    def test_lessons_that_never_unlock_are_each_reported_when_the_waiting_is_used_up(self):
        self.lingq.locked_updates = 10_000

        result = self.run_script("--pl", self.feed, "--upload", expect=1)

        self.assertEqual(result.stdout.count("LINK NOT ADDED"), 3)
        self.assertIn("still working on the lesson", result.stdout)
        self.assertIn("LingQ is still working on a lesson; trying again in 2 s", result.stdout)
        self.assertIn("(0 s of waiting left)", result.stdout)  # it waited until it was used up
        self.assertNotIn("not tried", result.stdout)
        # The first lesson used up all the waiting; each of the others was still tried once.
        self.assertEqual(len(self.lingq.patches), len(api.LOCK_WAITS) + 8 + 1 + 2)

    def test_the_lessons_found_in_the_folder_carry_the_page_as_their_source(self):
        self.run_script("--pl", self.feed)

        lessons, _ = reading.find_lessons(self.show_folder())

        self.assertEqual(
            [x.source_url for x in lessons],
            [f"https://example.org/episodes/{n}" for n in (1, 2, 3)],
        )

    def test_when_lingq_keeps_no_source_link_the_rest_are_not_tried(self):
        self.lingq.lose_updates = 100

        result = self.run_script("--pl", self.feed, "--upload", expect=1)

        self.assertEqual(len(self.lingq.patches), 4)  # one lesson, four tries
        self.assertIn("LingQ did not keep the source link", result.stdout)
        self.assertIn("not tried", result.stdout)
        self.assertEqual(result.stdout.count("LINK NOT ADDED"), 1)

    def test_a_rerun_with_upload_all_finds_everything_already_in_the_course(self):
        self.run_script("--pl", self.feed, "--upload")
        self.lingq.requests.clear()
        self.lingq.patches.clear()

        result = self.run_script("--pl", self.feed, "--upload-all")

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(self.lingq.patches, [])
        self.assertEqual(len(self.lingq.titles(COURSE_ID)), 3)
        self.assertIn("Skipped (already in the course): 3 lessons", result.stdout)

    def test_the_course_is_named_after_the_show(self):
        result = self.run_script("--pl", self.feed, "--upload")

        self.assertIn('saving to LingQ course name = "Mi Podcast"', result.stdout)


if __name__ == "__main__":
    unittest.main()
