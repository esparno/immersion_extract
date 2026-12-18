"""End-to-end tests: how a podcast run behaves: M4A, tools, counting and uploading."""

from pathlib import Path

from fake_lingq import COURSE_ID
from fake_podcast import episode
from helpers import ROOT  # noqa: F401  (makes immersion_extract importable)
from podcast_case import APPLE_SHOW, PodcastRunTestCase

from immersion_extract.lingq import api, reading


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
