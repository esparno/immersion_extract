"""Tests for the podcast source: telling links apart, listing shows, and fetching audio."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fake_podcast import FakePodcastHost, episode
from helpers import ROOT  # noqa: F401  (makes lingq_videos importable)

from lingq_videos import apple, fetch, podcast, settings, sources, tools
from lingq_videos.errors import SkipEpisode, WorkflowError

APPLE_SHOW = "https://podcasts.apple.com/us/podcast/mi-podcast/id647849954"
APPLE_EPISODE = APPLE_SHOW + "?i=1000806903095"


def options(**more):
    return settings.Options("es", [], False, None, "never", ("manual",), "srt", "bulk", **more)


class FeedTranscriptChoiceTests(unittest.TestCase):
    def pick(self, *transcripts):
        return podcast._feed_transcript(list(transcripts), options().profile)

    def test_srt_is_preferred_over_vtt_and_other_formats_are_ignored(self):
        self.assertEqual(
            self.pick(
                ("http://h/a.json", "application/json", None),
                ("http://h/a.vtt", "text/vtt", None),
                ("http://h/a.srt", "application/x-subrip", None),
            ),
            ("http://h/a.srt", "srt"),
        )
        self.assertEqual(self.pick(("http://h/a.vtt", "text/vtt", None)), ("http://h/a.vtt", "vtt"))
        self.assertIsNone(self.pick(("http://h/a.html", "text/html", None)))
        self.assertIsNone(self.pick())

    def test_the_kind_can_come_from_the_address_when_the_type_is_missing_or_vague(self):
        self.assertEqual(self.pick(("http://h/a.SRT?x=1", "", None)), ("http://h/a.SRT?x=1", "srt"))
        self.assertEqual(
            self.pick(("http://h/a.vtt", "application/octet-stream", None)),
            ("http://h/a.vtt", "vtt"),
        )

    def test_a_transcript_in_another_language_is_ignored(self):
        self.assertIsNone(self.pick(("http://h/a.srt", "application/srt", "en")))
        self.assertEqual(
            self.pick(
                ("http://h/en.srt", "application/srt", "en-US"),
                ("http://h/es.srt", "application/srt", "es-MX"),
            ),
            ("http://h/es.srt", "srt"),
        )


class KindOfTests(unittest.TestCase):
    def test_podcast_links_are_told_apart(self):
        for url, kind in (
            (APPLE_SHOW, "apple-show"),
            (APPLE_EPISODE, "apple-episode"),
            ("https://podcasts.apple.com/us/browse", "apple-other"),
            ("https://example.org/ep/12.mp3", "audio"),
            ("https://example.org/ep/12.MP3?token=1", "audio"),
            ("https://example.org/ep/12.m4a", "audio"),
            # anything else is a feed (as a show) or an episode's audio (as an episode)
            ("https://charlashispanas.com/feed/podcast/", "other"),
            ("https://feeds.megaphone.fm/perseguidos", "other"),
            ("https://example.com/show", "other"),
            ("https://traffic.example.com/redirect/abc123?token=1", "other"),
            ("http://127.0.0.1:8000/anything", "other"),
        ):
            with self.subTest(url=url):
                self.assertEqual(podcast.kind_of(url), kind)

    def test_youtube_links_and_things_that_are_not_web_addresses_are_not_podcast_links(self):
        for url in (
            "https://www.youtube.com/watch?v=abc",
            "https://youtu.be/abc",
            "https://music.youtube.com/watch?v=abc",
            "https://www.youtube.com/feeds/videos.xml?channel_id=UC1",
            "ftp://example.org/feed.xml",
            "not a link",
            "",
        ):
            with self.subTest(url=url):
                self.assertIsNone(podcast.kind_of(url))


class SourceForTests(unittest.TestCase):
    def test_links_go_to_the_source_they_belong_to(self):
        self.assertIs(sources.source_for(APPLE_EPISODE), podcast.PODCAST)
        self.assertIs(sources.source_for("https://example.org/feed.xml"), podcast.PODCAST)
        self.assertIs(sources.source_for("https://youtu.be/abc"), sources.YOUTUBE)
        self.assertIs(sources.source_for("https://example.com/pl"), podcast.PODCAST)

    def test_an_episode_remembers_its_source_even_when_its_link_is_a_web_page(self):
        info = {"source": "podcast", "webpage_url": "https://example.org/episodes/12"}

        self.assertIs(sources.source_for_info(info, info["webpage_url"]), podcast.PODCAST)
        self.assertIs(sources.source_for_info({"id": "x"}, "https://youtu.be/abc"), sources.YOUTUBE)

    def test_the_podcast_source_provides_everything_the_program_asks_of_a_source(self):
        self.assertIsInstance(podcast.PODCAST, sources.Source)


class HostTestCase(unittest.TestCase):
    def setUp(self):
        self.host = FakePodcastHost()
        self.addCleanup(self.host.close)
        patched = mock.patch.dict(os.environ, {apple.BASE_VARIABLE: self.host.url})
        patched.start()
        self.addCleanup(patched.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def listed(self, url, **more):
        """List a show, returning it and what was printed."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            show = podcast.PODCAST.list_show(url, options(**more))
        return show, out.getvalue()


class ListFeedTests(HostTestCase):
    def test_episodes_are_listed_oldest_first_whatever_order_the_feed_uses(self):
        url = self.host.add_feed([episode(3), episode(2), episode(1)], title="Charlas")

        show, _ = self.listed(url)

        self.assertEqual(
            [e["title"] for e in show.episodes], ["Episodio 1", "Episodio 2", "Episodio 3"]
        )
        self.assertEqual(show.info["title"], "Charlas")
        self.assertEqual(show.info["id"], podcast.short_code(url))

    def test_each_episode_has_a_code_from_its_guid_and_its_audio_address_as_its_link(self):
        url = self.host.add_feed([episode(1)])

        (entry,) = self.listed(url)[0].episodes

        self.assertEqual(entry["id"], podcast.short_code("guid-1"))
        self.assertEqual(entry["url"], f"{self.host.url}/audio/ep1.mp3")
        self.assertRegex(entry["id"], r"^[0-9a-f]{8}$")

    def test_what_the_feed_knows_of_each_episode_is_kept_so_it_is_not_asked_again(self):
        url = self.host.add_feed([episode(1, duration="01:02:03")], language="es-MX")

        show, _ = self.listed(url)
        info = show.details[f"{self.host.url}/audio/ep1.mp3"]

        self.assertEqual(info["source"], "podcast")
        self.assertEqual(
            (info["title"], info["duration"], info["language"]), ("Episodio 1", 3723, "es-MX")
        )
        self.assertEqual(info["webpage_url"], "https://example.org/episodes/1")  # no utm_ parts
        self.assertEqual(info["audio_url"], f"{self.host.url}/audio/ep1.mp3")

    def test_an_episode_without_a_page_link_is_linked_by_its_audio(self):
        url = self.host.add_feed([episode(1, link="")])

        info = next(iter(self.listed(url)[0].details.values()))

        self.assertEqual(info["webpage_url"], info["audio_url"])

    def test_a_feed_without_dates_is_simply_turned_around(self):
        no_date = {"date": ""}
        url = self.host.add_feed(
            [episode(3, **no_date), episode(2, **no_date), episode(1, **no_date)]
        )

        show, _ = self.listed(url)

        self.assertEqual(
            [e["title"] for e in show.episodes], ["Episodio 1", "Episodio 2", "Episodio 3"]
        )

    def test_a_feed_with_no_audio_is_explained(self):
        url = self.host.add_feed([episode(1, audio="")])

        with self.assertRaisesRegex(WorkflowError, "no episodes with audio"):
            self.listed(url)

    def test_a_page_that_is_not_a_feed_is_explained(self):
        with self.assertRaisesRegex(WorkflowError, "not a podcast feed"):
            self.listed(f"{self.host.url}/audio/feed.mp3".replace(".mp3", "/rss"))

    def test_a_link_to_one_episode_is_not_a_show(self):
        for url in (APPLE_EPISODE, "https://example.org/ep/12.mp3"):
            with self.subTest(url=url), self.assertRaisesRegex(WorkflowError, "one episode"):
                self.listed(url)

    def test_an_address_that_is_not_a_podcast_at_all_is_explained(self):
        with self.assertRaisesRegex(WorkflowError, "not a podcast show"):
            self.listed("https://podcasts.apple.com/us/browse")


class ListAppleShowTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self.feed_episodes = [episode(n) for n in range(5, 0, -1)]  # a feed of 5
        self.host.add_feed(self.feed_episodes, title="Mi Podcast")

    def apple_list(self, count):
        return [self.host.apple_episode(episode(n), 1000 + n) for n in range(count, 0, -1)]

    def test_the_feed_wins_when_it_lists_more_and_the_choice_is_said(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_list(3))

        show, printed = self.listed(APPLE_SHOW)

        self.assertEqual(len(show.episodes), 5)
        self.assertIn("Apple lists 3 episodes, the feed has 5; using the feed", printed)
        self.assertEqual(show.info["id"], "647849954")  # the show's Apple number names its folder

    def test_apple_wins_when_it_lists_more(self):
        self.host.set_apple("647849954", "Mi Podcast", 8, episodes=self.apple_list(8))

        show, printed = self.listed(APPLE_SHOW)

        self.assertEqual(len(show.episodes), 8)
        self.assertIn("Apple lists 8 episodes, the feed has 5; using the Apple list", printed)

    def test_a_tie_goes_to_the_feed(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_list(5))

        _, printed = self.listed(APPLE_SHOW)

        self.assertIn("using the feed", printed)

    def test_the_choice_can_be_forced_either_way(self):
        self.host.set_apple("647849954", "Mi Podcast", 8, episodes=self.apple_list(8))

        by_rss, said_rss = self.listed(APPLE_SHOW, episode_list="rss")
        by_apple, said_apple = self.listed(APPLE_SHOW, episode_list="apple")

        self.assertEqual((len(by_rss.episodes), len(by_apple.episodes)), (5, 8))
        self.assertIn("Using the feed, as asked", said_rss)
        self.assertIn("Using the Apple list, as asked", said_apple)

    def test_when_the_feed_is_forced_apples_episode_list_is_not_even_asked_for(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_list(5))

        self.listed(APPLE_SHOW, episode_list="rss")

        self.assertFalse([p for _, p in self.host.requests if "podcastEpisode" in p])

    def test_episodes_taken_from_apple_are_described_from_apples_records(self):
        self.host.set_apple("647849954", "Mi Podcast", 6, episodes=self.apple_list(6))

        show, _ = self.listed(APPLE_SHOW)
        info = show.details[f"{self.host.url}/audio/ep1.mp3"]

        self.assertEqual(info["id"], podcast.short_code("guid-1"))  # the same code the feed gives
        self.assertEqual((info["title"], info["duration"]), ("Episodio 1", 5))
        self.assertEqual(info["source"], "podcast")
        self.assertEqual(info["series"], "Mi Podcast")

    def test_a_shortfall_against_apples_own_count_is_said(self):
        self.host.set_apple("647849954", "Mi Podcast", 380, episodes=self.apple_list(3))

        _, printed = self.listed(APPLE_SHOW)

        self.assertIn(
            "Apple reports 380 episodes for this show, but only 5 could be listed", printed
        )

    def test_no_note_when_everything_apple_reports_was_listed(self):
        self.host.set_apple("647849954", "Mi Podcast", 5, episodes=self.apple_list(5))

        _, printed = self.listed(APPLE_SHOW)

        self.assertNotIn("Apple reports", printed)

    def test_a_show_with_no_public_feed_cannot_be_used(self):
        self.host.set_apple("647849954", "De Pago", 5, feed_path=None)

        with self.assertRaisesRegex(WorkflowError, "no public feed.*subscription"):
            self.listed(APPLE_SHOW)


class GetInfoTests(HostTestCase):
    def test_a_direct_audio_link_is_named_by_its_file(self):
        info = podcast.PODCAST.get_info("https://example.org/audio/Charla_de_Prueba.mp3", options())

        self.assertEqual(info["title"], "Charla de Prueba")
        self.assertEqual(info["audio_url"], "https://example.org/audio/Charla_de_Prueba.mp3")
        self.assertEqual(info["source"], "podcast")

    def test_the_same_audio_link_always_gets_the_same_id_whatever_tracking_it_carries(self):
        plain = podcast.PODCAST.get_info("https://example.org/a.mp3", options())
        tracked = podcast.PODCAST.get_info("https://example.org/a.mp3?utm_source=x", options())
        other = podcast.PODCAST.get_info("https://example.org/b.mp3", options())

        self.assertEqual(plain["id"], tracked["id"])
        self.assertNotEqual(plain["id"], other["id"])

    def test_an_apple_episode_link_is_read_by_yt_dlp(self):
        ytdlp = {
            "id": 1000806903095,
            "title": "Programa 635",
            "ext": "mp3",
            "duration": 7944,
            "series": "La escóbula",
            "url": "https://traffic.example.org/a.mp3",
            "webpage_url": APPLE_EPISODE,
        }
        with mock.patch.object(tools, "run", return_value=json.dumps(ytdlp)) as run:
            info = podcast.PODCAST.get_info(APPLE_EPISODE, options())

        self.assertEqual(run.call_args.args[0][0], "yt-dlp")
        self.assertEqual(run.call_args.args[0][-1], APPLE_EPISODE)
        self.assertEqual(
            (info["id"], info["title"], info["duration"], info["series"]),
            ("1000806903095", "Programa 635", 7944, "La escóbula"),
        )
        self.assertEqual(
            (info["audio_url"], info["audio_type"]),
            ("https://traffic.example.org/a.mp3", "audio/mpeg"),
        )

    def test_an_apple_episode_whose_audio_cannot_be_found_is_explained(self):
        with (
            mock.patch.object(tools, "run", return_value=json.dumps({"id": 1})),
            self.assertRaisesRegex(WorkflowError, "Could not find the audio"),
        ):
            podcast.PODCAST.get_info(APPLE_EPISODE, options())

    def test_garbage_from_yt_dlp_is_explained(self):
        with (
            mock.patch.object(tools, "run", return_value="not json"),
            self.assertRaisesRegex(WorkflowError, "invalid episode metadata"),
        ):
            podcast.PODCAST.get_info(APPLE_EPISODE, options())

    def test_other_links_are_not_podcast_episodes(self):
        for url in ("https://youtu.be/abc", APPLE_SHOW):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(WorkflowError, "not a podcast episode"),
            ):
                podcast.PODCAST.get_info(url, options())


class EpisodeIdTests(unittest.TestCase):
    def test_apple_episode_links_have_apples_number_and_audio_links_a_code(self):
        self.assertEqual(podcast.PODCAST.episode_id(APPLE_EPISODE), "1000806903095")
        self.assertEqual(
            podcast.PODCAST.episode_id("https://example.org/a.mp3"),
            podcast.short_code("https://example.org/a.mp3"),
        )

    def test_any_other_web_address_has_a_code_made_from_it(self):
        self.assertEqual(
            podcast.PODCAST.episode_id("https://example.org/ep?id=7&utm_source=x"),
            podcast.short_code("https://example.org/ep?id=7"),
        )

    def test_other_links_have_none(self):
        for url in (APPLE_SHOW, "https://youtu.be/abc"):
            with self.subTest(url=url):
                self.assertIsNone(podcast.PODCAST.episode_id(url))

    def test_a_direct_m4a_link_is_described_as_m4a(self):
        info = podcast.PODCAST.get_info("https://example.org/ep/Mi_Episodio.m4a", options())

        self.assertEqual(info["audio_type"], "audio/x-m4a")
        self.assertEqual(info["title"], "Mi Episodio")

    def test_the_module_function_finds_ids_for_every_source(self):
        self.assertEqual(sources.episode_id("https://youtu.be/abc_1"), "abc_1")
        self.assertEqual(sources.episode_id(APPLE_EPISODE), "1000806903095")


class DownloadAudioTests(HostTestCase):
    def info(self, **more):
        return {"audio_url": f"{self.host.url}/audio/ep1.mp3", "audio_type": "audio/mpeg"} | more

    def download(self, run=None, **more):
        with contextlib.redirect_stdout(io.StringIO()):
            return podcast.PODCAST.download_audio(
                "ignored", self.info(**more), self.folder, "a.mp3", run or options()
            )

    def test_the_audio_is_saved_under_the_name_given(self):
        path = self.download()

        self.assertEqual(path, self.folder / "a.mp3")
        self.assertEqual(path.read_bytes(), b"FAKE MP3 /audio/ep1.mp3")

    def test_the_folder_is_made_if_it_is_missing(self):
        self.folder = self.folder / "deeper" / "still"

        self.assertTrue(self.download().is_file())

    def test_redirects_are_followed(self):
        path = self.download(audio_url=f"{self.host.url}/go/audio/ep1.mp3")

        self.assertEqual(path.read_bytes(), b"FAKE MP3 /audio/ep1.mp3")

    def test_an_unknown_type_is_tried_but_a_type_that_is_not_mp3_or_m4a_is_left_out(self):
        self.assertTrue(self.download(audio_type=None).is_file())
        self.assertIsNone(podcast.PODCAST.skip_reason(self.info(audio_type=None), options()))
        for kind in ("audio/wav", "audio/ogg", "audio/aac", "video/mp4", "video/x-mp4"):
            with self.subTest(kind=kind):
                reason = podcast.PODCAST.skip_reason(self.info(audio_type=kind), options())
                self.assertIn("only MP3 and M4A", reason)

    def test_mp3_and_m4a_are_both_accepted_whatever_the_feed_calls_them(self):
        for kind in ("audio/mpeg", "audio/MP3", "audio/x-m4a", "audio/m4a", "audio/mp4"):
            with self.subTest(kind=kind):
                self.assertIsNone(
                    podcast.PODCAST.skip_reason(self.info(audio_type=kind), options())
                )

    def test_the_file_gets_the_extension_of_its_type(self):
        for kind, suffix in (
            ("audio/mpeg", ".mp3"),
            (None, ".mp3"),
            ("audio/x-m4a", ".m4a"),
            ("audio/m4a", ".m4a"),
            ("AUDIO/MP4", ".m4a"),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(podcast.PODCAST.audio_suffix(self.info(audio_type=kind)), suffix)
        self.assertEqual(sources.YOUTUBE.audio_suffix({"id": "x"}), ".mp3")

    def test_a_server_announcing_another_audio_type_is_left_out_before_the_audio_comes(self):
        self.host.audio_types["/audio/ep1.mp3"] = "audio/ogg"

        with self.assertRaisesRegex(SkipEpisode, "only MP3 and M4A"):
            self.download()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_download_that_needs_a_login_is_left_out_with_that_reason(self):
        self.host.audio_status["/audio/ep1.mp3"] = 403

        with self.assertRaisesRegex(SkipEpisode, "needs a login"):
            self.download()
        self.assertFalse((self.folder / "a.mp3").exists())

    def test_a_file_is_judged_by_its_first_bytes_not_by_the_type_the_server_gives(self):
        self.host.audio_types["/audio/ep1.mp3"] = "text/plain"  # a host that gets this wrong

        self.assertEqual(self.download().read_bytes(), b"FAKE MP3 /audio/ep1.mp3")

    def test_json_and_bom_prefixed_pages_are_not_audio_either(self):
        for body in (b'{"error": "nope"}', b"\xef\xbb\xbf  <html>", b"\n<?xml version='1.0'?>"):
            with self.subTest(body):
                self.host.audio_bytes["/audio/ep1.mp3"] = body
                with self.assertRaisesRegex(WorkflowError, "not an audio file"):
                    self.download()
                self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_web_page_or_a_feed_is_not_audio(self):
        self.host.add_feed([episode(1)], path="/page")

        with self.assertRaisesRegex(WorkflowError, "not an audio file") as caught:
            self.download(audio_url=f"{self.host.url}/page")
        self.assertNotIsInstance(caught.exception, SkipEpisode)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_other_http_errors_are_still_failures(self):
        self.host.audio_status["/audio/ep1.mp3"] = 404

        with self.assertRaises(WorkflowError) as caught:
            self.download()
        self.assertNotIsInstance(caught.exception, SkipEpisode)

    def test_audio_over_lingqs_limit_is_left_out_from_the_size_the_feed_gives(self):
        big = podcast.MAX_AUDIO_BYTES + 10 * 1024 * 1024

        reason = podcast.PODCAST.skip_reason(self.info(audio_size=big), options())

        self.assertIn("210 MiB", reason)
        self.assertIn("200 MiB limit", reason)
        self.assertIsNone(
            podcast.PODCAST.skip_reason(self.info(audio_size=podcast.MAX_AUDIO_BYTES), options())
        )

    def test_audio_the_server_announces_as_too_big_is_never_downloaded(self):
        with (
            mock.patch.object(podcast, "MAX_AUDIO_BYTES", 10),
            self.assertRaisesRegex(SkipEpisode, "over LingQ"),
        ):
            self.download()

        self.assertEqual(list(self.folder.iterdir()), [])  # not even a partial file

    def test_a_file_that_turns_out_too_big_is_removed(self):
        with (
            mock.patch.object(podcast, "MAX_AUDIO_BYTES", 10),
            mock.patch.object(
                fetch, "download", lambda url, target, *checks: target.write_bytes(b"x" * 11)
            ),
            self.assertRaisesRegex(SkipEpisode, "over LingQ"),
        ):
            self.download()

        self.assertFalse((self.folder / "a.mp3").exists())

    def test_audio_much_smaller_than_the_feed_says_is_left_out(self):
        with self.assertRaisesRegex(SkipEpisode, "much shorter than the feed says"):
            self.download(audio_size=1000)  # the host serves 23 bytes

        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_short_audio_message_says_what_was_measured(self):
        with self.assertRaisesRegex(SkipEpisode, r"server sends 0 KB, the feed says 1 KB"):
            self.download(audio_size=1000)
        with (
            mock.patch.object(tools, "audio_duration_ms", return_value=190_000),
            self.assertRaisesRegex(SkipEpisode, r"lasts 3:10, the feed says 1:02:00"),
        ):
            self.download(duration=3720)

    def test_allow_short_audio_turns_both_length_checks_off(self):
        keep = options(allow_short_audio=True)

        self.assertTrue(self.download(keep, audio_size=1000).is_file())
        with mock.patch.object(tools, "audio_duration_ms", return_value=30_000):
            self.assertTrue(self.download(keep, duration=600).is_file())

    def test_audio_of_about_the_declared_size_is_kept(self):
        self.assertTrue(self.download(audio_size=30).is_file())

    def test_audio_much_shorter_than_the_feed_says_is_left_out_and_removed(self):
        with (
            mock.patch.object(tools, "audio_duration_ms", return_value=30_000),
            self.assertRaisesRegex(SkipEpisode, "much shorter than the feed says"),
        ):
            self.download(duration=600)

        self.assertFalse((self.folder / "a.mp3").exists())

    def test_audio_of_about_the_declared_length_or_of_unknown_length_is_kept(self):
        with mock.patch.object(tools, "audio_duration_ms", return_value=590_000):
            self.assertTrue(self.download(duration=600).is_file())
        with mock.patch.object(tools, "audio_duration_ms", return_value=None):
            self.assertTrue(self.download(duration=600).is_file())
        with mock.patch.object(tools, "audio_duration_ms", return_value=1_000):
            self.assertTrue(self.download(duration=None).is_file())


class CaptionsAndNoticesTests(unittest.TestCase):
    def test_a_podcast_has_no_youtube_style_captions(self):
        found = mock.Mock(sources={})

        podcast.PODCAST.collect_captions(found, "u", {}, Path("e"), options())

        self.assertEqual(
            found.sources,
            {"manual": {"status": "not_available"}, "auto": {"status": "not_available"}},
        )

    def test_an_ordinary_episode_has_nothing_to_warn_about(self):
        self.assertEqual(
            podcast.PODCAST.notices({"title": "Episodio 4", "language": "es"}, options()), []
        )

    def test_a_title_that_looks_like_a_preview_gets_a_warning_only(self):
        for title in ("Avance exclusivo (PREVIEW)", "Trailer de la temporada", "Para suscriptores"):
            with self.subTest(title):
                (message,) = podcast.PODCAST.notices({"title": title}, options())
                self.assertIn("preview or a subscribers-only", message)
                self.assertIsNone(podcast.PODCAST.skip_reason({"title": title}, options()))


class LanguageTests(unittest.TestCase):
    def test_the_same_language_in_another_region_or_an_unknown_language_is_fine(self):
        for written in ("es-MX", "ES", None, ""):
            with self.subTest(written):
                podcast.check_show_language(written, options())

    def test_a_language_that_is_not_a_clear_code_counts_as_unknown(self):
        for written in (
            "Spanish",
            "spa",
            "español",
            "es_MX",
            " ES-mx ",
            "Spanish (Mexico)",
            "",
            "-",
        ):
            with self.subTest(written):
                podcast.check_show_language(written, options())

    def test_a_clear_code_in_another_language_still_counts_whatever_its_spelling(self):
        for written in ("en", "EN-us", "en_GB", "zh-Hans-CN"):
            with self.subTest(written), self.assertRaisesRegex(WorkflowError, "--any-language"):
                podcast.check_show_language(written, options())

    def test_the_warning_is_given_once_for_the_show_not_for_each_episode(self):
        info = {"title": "Episodio 1", "language": "en"}

        self.assertEqual(podcast.PODCAST.notices(info, options(any_language=True)), [])

    def test_a_whole_show_in_another_language_stops_the_run(self):
        with self.assertRaisesRegex(WorkflowError, "--any-language"):
            podcast.check_show_language("en", options())

        podcast.check_show_language("es-ES", options())
        podcast.check_show_language(None, options())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            podcast.check_show_language("en", options(any_language=True))
        self.assertIn("processing it anyway", out.getvalue())


class ChooseListTests(unittest.TestCase):
    def test_auto_takes_whichever_lists_more_and_a_tie_goes_to_the_feed(self):
        self.assertEqual(podcast.choose_list("auto", 200, 380), "rss")
        self.assertEqual(podcast.choose_list("auto", 200, 100), "apple")
        self.assertEqual(podcast.choose_list("auto", 5, 5), "rss")

    def test_a_forced_choice_ignores_the_counts(self):
        self.assertEqual(podcast.choose_list("apple", 0, 999), "apple")
        self.assertEqual(podcast.choose_list("rss", 999, 0), "rss")


class ShortCodeTests(unittest.TestCase):
    def test_codes_are_stable_short_and_safe_for_file_names(self):
        code = podcast.short_code("https://charlashispanas.com/?p=23849")

        self.assertEqual(code, podcast.short_code("https://charlashispanas.com/?p=23849"))
        self.assertRegex(code, r"^[0-9a-f]{8}$")
        self.assertNotEqual(code, podcast.short_code("https://charlashispanas.com/?p=23843"))


if __name__ == "__main__":
    unittest.main()
