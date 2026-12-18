"""Tests for the layer that asks "where does this episode come from?" (YouTube or a podcast)."""

import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.transcripts import languages
from immersion_extract import sources, run_options
from immersion_extract.sources import youtube

COOKIES = ["--cookies-from-browser", "chrome"]
REAL = languages.resolve_profile("ko")
PROFILE = object()  # stands in for the run's language profile


def options(profile=PROFILE, **more):
    return run_options.Options(
        "ko", COOKIES, False, None, "never", ("manual",), "srt", "bulk", profile=profile, **more
    )


class SourceForTests(unittest.TestCase):
    def test_youtube_links_belong_to_the_youtube_source_and_other_web_addresses_do_not(self):
        for url in (
            "https://www.youtube.com/watch?v=abc123",
            "https://youtu.be/abc123",
            "https://www.youtube.com/playlist?list=PL123",
        ):
            with self.subTest(url=url):
                self.assertIs(sources.source_for(url), sources.YOUTUBE)
        self.assertIsNot(sources.source_for("https://example.com/anything"), sources.YOUTUBE)

    def test_the_youtube_source_provides_everything_the_program_asks_of_a_source(self):
        self.assertIsInstance(sources.YOUTUBE, sources.Source)
        self.assertEqual(sources.YOUTUBE.name, "youtube")


class ToolsNeededTests(unittest.TestCase):
    YOUTUBE = "https://www.youtube.com/watch?v=abc"
    APPLE_EPISODE = "https://podcasts.apple.com/us/podcast/x/id123?i=456"
    APPLE_SHOW = "https://podcasts.apple.com/us/podcast/x/id123"
    FEED = "https://example.org/feed.xml"
    AUDIO = "https://example.org/audio/ep.mp3"

    def needed(self, *urls, split=False):
        return sources.tools_needed(urls, split)

    def test_youtube_needs_all_three(self):
        self.assertEqual(self.needed(self.YOUTUBE), {"yt-dlp", "ffmpeg", "ffprobe"})

    def test_a_feed_a_show_and_an_audio_link_need_only_ffprobe(self):
        for url in (self.FEED, self.APPLE_SHOW, self.AUDIO):
            with self.subTest(url=url):
                self.assertEqual(self.needed(url), {"ffprobe"})

    def test_an_apple_episode_needs_yt_dlp_to_read_its_page(self):
        self.assertEqual(self.needed(self.APPLE_EPISODE), {"ffprobe", "yt-dlp"})

    def test_a_list_needs_what_each_link_needs(self):
        self.assertEqual(
            self.needed(self.AUDIO, self.APPLE_EPISODE, self.YOUTUBE),
            {"yt-dlp", "ffmpeg", "ffprobe"},
        )

    def test_splitting_needs_ffmpeg_too(self):
        self.assertEqual(self.needed(self.AUDIO, split=True), {"ffprobe", "ffmpeg"})


class EpisodeIdTests(unittest.TestCase):
    def test_a_video_link_has_its_id_in_any_form(self):
        for url in (
            "https://www.youtube.com/watch?v=abc_-123&list=PL1",
            "https://youtu.be/abc_-123",
            "https://www.youtube.com/shorts/abc_-123",
        ):
            with self.subTest(url=url):
                self.assertEqual(sources.episode_id(url), "abc_-123")

    def test_a_link_that_is_not_an_episode_has_no_id(self):
        self.assertIsNone(sources.episode_id("https://www.youtube.com/playlist?list=PL1"))
        self.assertIsNone(sources.episode_id("not a link"))

    def test_the_module_function_and_the_source_agree(self):
        url = "https://www.youtube.com/watch?v=abc123"

        self.assertEqual(sources.episode_id(url), sources.YOUTUBE.episode_id(url))


class YouTubeSourceTests(unittest.TestCase):
    """The source hands each job to the YouTube code with the run's own cookies and profile."""

    def test_episode_details_are_fetched_with_the_runs_cookies(self):
        with mock.patch.object(youtube, "get_info", return_value={"id": "x"}) as get_info:
            info = sources.YOUTUBE.get_info("https://youtu.be/x", options())

        self.assertEqual(info, {"id": "x"})
        get_info.assert_called_once_with("https://youtu.be/x", COOKIES)

    def test_a_playlist_is_listed_with_the_runs_cookies(self):
        listing = ({"id": "PL1"}, [{"id": "x", "title": "T", "url": "u"}])
        with mock.patch.object(youtube, "get_playlist_info", return_value=listing) as get_list:
            show = sources.YOUTUBE.list_show("https://youtube.com/playlist?list=PL1", options())

        self.assertEqual((show.info, show.episodes, show.details), (*listing, {}))
        get_list.assert_called_once_with("https://youtube.com/playlist?list=PL1", COOKIES)

    def test_audio_is_downloaded_into_the_folder_under_the_name_given(self):
        folder = Path("/somewhere")
        with mock.patch.object(youtube, "download_mp3", return_value=folder / "a.mp3") as download:
            result = sources.YOUTUBE.download_audio(
                "https://youtu.be/x", {"id": "x"}, folder, "a.mp3", options()
            )

        self.assertEqual(result, folder / "a.mp3")
        download.assert_called_once_with("https://youtu.be/x", folder, COOKIES, "a.mp3")

    def test_the_notices_are_only_the_messages_there_are_in_order(self):
        for warning, hint, expected in (
            ("wrong language", "try captions", ["wrong language", "try captions"]),
            (None, "try captions", ["try captions"]),
            ("wrong language", None, ["wrong language"]),
            (None, None, []),
        ):
            with (
                self.subTest(warning=warning, hint=hint),
                mock.patch.object(youtube, "language_warning", return_value=warning) as lang,
                mock.patch.object(youtube, "caption_hint", return_value=hint) as caption,
            ):
                self.assertEqual(
                    sources.YOUTUBE.notices({"id": "x"}, options(any_language=True)), expected
                )
                lang.assert_called_once_with({"id": "x"}, PROFILE)
                caption.assert_called_once_with({"id": "x"}, PROFILE)

    def test_the_wrong_language_is_not_a_note_unless_the_video_is_processed_anyway(self):
        info = {"id": "x", "language": "en"}

        self.assertEqual(sources.YOUTUBE.notices(info, options(REAL)), [])
        (note,) = sources.YOUTUBE.notices(info, options(REAL, any_language=True))
        self.assertIn("seems to be in en", note)

    def test_a_video_in_another_language_is_left_out_unless_asked_for(self):
        info = {"id": "x", "language": "en"}

        reason = sources.YOUTUBE.skip_reason(info, options(REAL))

        self.assertIn('seems to be in en, not "ko"', reason)
        self.assertIn("--any-language", reason)
        self.assertIsNone(sources.YOUTUBE.skip_reason(info, options(REAL, any_language=True)))

    def test_a_video_in_the_right_or_an_unknown_language_is_not_left_out(self):
        for info in ({"id": "x", "language": "ko"}, {"id": "x"}):
            with self.subTest(info):
                self.assertIsNone(sources.YOUTUBE.skip_reason(info, options(REAL)))

    def test_captions_are_collected_by_the_youtube_code(self):
        found = object()
        with mock.patch.object(youtube, "collect_captions") as collect:
            sources.YOUTUBE.collect_captions(
                found, "https://youtu.be/x", {"id": "x"}, Path("e"), options()
            )

        collect.assert_called_once_with(
            found, "https://youtu.be/x", {"id": "x"}, Path("e"), options()
        )


if __name__ == "__main__":
    unittest.main()
