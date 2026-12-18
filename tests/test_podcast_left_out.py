"""End-to-end tests: podcast episodes that are left out, and the language checks."""

import json

from fake_lingq import COURSE_ID
from fake_podcast import episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from podcast_case import PodcastRunTestCase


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
