"""Tests for reading podcast feeds."""

import unittest

from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)

from immersion_extract.errors import WorkflowError
from immersion_extract.sources import feeds

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0">
<channel>
  <title>Charlas de Prueba</title>
  <language>es</language>
  <link>https://example.org/?utm_source=rss</link>
  <item>
    <title><![CDATA[1815. Oficios en vías de extinción]]></title>
    <guid isPermaLink="false">https://example.org/?p=23849</guid>
    <pubDate>Tue, 15 Dec 2026 10:09:00 +0000</pubDate>
    <link>https://example.org/1815-oficios/?utm_source=rss&amp;utm_medium=rss&amp;id=7</link>
    <itunes:duration>11:29</itunes:duration>
    <enclosure url="https://media.example.org/ep1815.mp3" length="16550578" type="audio/mpeg"/>
    <podcast:transcript url="https://t.example.org/1815.srt" type="application/srt" language="es"/>
    <podcast:transcript url="https://t.example.org/1815.vtt" type="text/vtt" language="es"/>
  </item>
  <item>
    <title>1814. El último viaje</title>
    <guid>guid-1814</guid>
    <pubDate>Mon, 14 Dec 2026 12:45:09 +0000</pubDate>
    <itunes:duration>3723</itunes:duration>
    <enclosure url="https://media.example.org/ep1814.mp3" length="0" type="audio/mpeg"/>
  </item>
</channel>
</rss>""".encode()


def wrap(items):
    return f"<rss><channel><title>T</title>{items}</channel></rss>".encode()


class ParseFeedTests(unittest.TestCase):
    def test_the_show_and_its_episodes_are_read_in_the_feeds_order(self):
        feed = feeds.parse_feed(FEED)

        self.assertEqual((feed.title, feed.language), ("Charlas de Prueba", "es"))
        self.assertEqual([e.title for e in feed.episodes][0], "1815. Oficios en vías de extinción")
        self.assertEqual(len(feed.episodes), 2)

    def test_an_episodes_details(self):
        episode = feeds.parse_feed(FEED).episodes[0]

        self.assertEqual(episode.guid, "https://example.org/?p=23849")
        self.assertEqual(episode.audio_url, "https://media.example.org/ep1815.mp3")
        self.assertEqual((episode.audio_type, episode.audio_size), ("audio/mpeg", 16550578))
        self.assertEqual(episode.duration, 11 * 60 + 29)
        self.assertEqual((episode.published.year, episode.published.month), (2026, 12))
        self.assertEqual(episode.published.utcoffset().total_seconds(), 0)

    def test_tracking_parameters_are_dropped_from_page_links_but_other_parameters_stay(self):
        feed = feeds.parse_feed(FEED)

        self.assertEqual(feed.episodes[0].page_url, "https://example.org/1815-oficios/?id=7")
        self.assertEqual(feed.link, "https://example.org/")

    def test_an_unknown_size_is_none_and_a_missing_page_link_is_none(self):
        episode = feeds.parse_feed(FEED).episodes[1]

        self.assertIsNone(episode.audio_size)  # the feed says 0
        self.assertIsNone(episode.page_url)
        self.assertEqual(episode.duration, 3723)

    def test_transcripts_the_feed_publishes_are_read_with_their_types(self):
        first, second = feeds.parse_feed(FEED).episodes

        self.assertEqual(
            [(t.url, t.type, t.language) for t in first.transcripts],
            [
                ("https://t.example.org/1815.srt", "application/srt", "es"),
                ("https://t.example.org/1815.vtt", "text/vtt", "es"),
            ],
        )
        self.assertEqual(second.transcripts, ())

    def test_an_entry_with_no_audio_is_not_an_episode(self):
        feed = feeds.parse_feed(wrap("<item><title>Aviso</title><guid>a</guid></item>"))

        self.assertEqual(feed.episodes, ())

    def test_a_repeated_guid_keeps_the_first_episode_only(self):
        item = '<item><title>{}</title><guid>same</guid><enclosure url="https://x/{}.mp3"/></item>'

        feed = feeds.parse_feed(wrap(item.format("Primero", "a") + item.format("Segundo", "b")))

        self.assertEqual([e.title for e in feed.episodes], ["Primero"])

    def test_without_a_guid_the_audio_address_identifies_the_episode(self):
        feed = feeds.parse_feed(
            wrap('<item><title>T</title><enclosure url="https://x/a.mp3"/></item>')
        )

        self.assertEqual(feed.episodes[0].guid, "https://x/a.mp3")

    def test_an_episode_without_a_title_is_named_by_its_place(self):
        feed = feeds.parse_feed(wrap('<item><enclosure url="https://x/a.mp3"/></item>'))

        self.assertEqual(feed.episodes[0].title, "Episode 1")

    def test_something_that_is_not_a_feed_is_explained(self):
        for data in (b"<html><body>Hola</body></html>", b"not xml at all", b""):
            with (
                self.subTest(data=data[:20]),
                self.assertRaisesRegex(WorkflowError, "not a podcast feed"),
            ):
                feeds.parse_feed(data)


class ParseDurationTests(unittest.TestCase):
    def test_the_forms_feeds_use(self):
        for text, seconds in (
            ("1:02:03", 3723),
            ("00:59:06", 3546),
            ("12:30", 750),
            ("754", 754),
            (" 9:56 ", 596),
            ("12.5", 12),
        ):
            with self.subTest(text=text):
                self.assertEqual(feeds.parse_duration(text), seconds)

    def test_anything_else_is_unknown(self):
        for text in (None, "", "soon", "1:2:3:4", "-5", "12:xx"):
            with self.subTest(text=text):
                self.assertIsNone(feeds.parse_duration(text))


class CleanLinkTests(unittest.TestCase):
    def test_only_utm_parameters_are_removed(self):
        self.assertEqual(
            feeds.clean_link("https://a.org/p?utm_source=rss&x=1&UTM_Medium=m"),
            "https://a.org/p?x=1",
        )
        self.assertEqual(feeds.clean_link("https://a.org/p"), "https://a.org/p")

    def test_nothing_in_gives_nothing_out(self):
        self.assertIsNone(feeds.clean_link(None))
        self.assertIsNone(feeds.clean_link("  "))


if __name__ == "__main__":
    unittest.main()
