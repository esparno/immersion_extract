"""Tests for uploading to LingQ as part of a download run (simulated tools and LingQ)."""

import json
import tempfile
import unittest
from pathlib import Path

from fake_lingq import COURSE_ID, UploadTestCase

from lingq_videos import autoupload, upload
from lingq_videos.lingq_api import CourseLesson
from lingq_videos.settings import Options, UploadChoices

PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLTEST123"
PLAYLIST_COURSE = "Korean conversations / 일상"  # the playlist's title, as it is
STEM = "Mi Historia 오늘의 이야기"  # the first episode's name; the others end with their ID
WATCH = "https://www.youtube.com/watch?v="


class AutoUploadTestCase(UploadTestCase):
    def import_line(self, result):
        """The line a run starts with, saying what it is doing."""
        return next(
            line
            for line in result.stdout.splitlines()
            if line.startswith(("Bulk import", "Episode import"))
        )

    def audio_downloads(self):
        return len(self.calls("yt-dlp", "--extract-audio"))

    def course_titles(self, course_id=COURSE_ID):
        return sorted(self.lingq.titles(course_id))


class WhetherToUploadTests(AutoUploadTestCase):
    def test_nothing_is_uploaded_by_default_even_when_a_key_is_set(self):
        result = self.run_script("--playlist", PLAYLIST_URL)

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(self.lingq.gets, [])  # not even a look at LingQ
        self.assertEqual(
            self.import_line(result),
            f"Bulk import for {PLAYLIST_URL} — this import is not getting saved to LingQ "
            "(turn it on with upload_bulk = yes in config.ini, or pass --upload)",
        )

    def test_the_flag_uploads_the_playlist_to_a_new_course_named_after_it(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--upload")

        self.assertEqual(
            self.import_line(result),
            f"Bulk import for {PLAYLIST_URL} — saving to LingQ course name = "
            f'"{PLAYLIST_COURSE}" (new course)',
        )
        self.assertEqual(self.lingq.course(COURSE_ID)["title"], PLAYLIST_COURSE)
        self.assertEqual(
            self.course_titles(), sorted([STEM, f"{STEM} [auto]", f"{STEM} [missing]"])
        )
        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/ko/collections/import/")
        self.assertIn("Uploaded 3 lessons to LingQ.", result.stdout)

    def test_the_first_line_comes_before_any_episode_is_downloaded(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--upload")

        self.assertLess(result.stdout.index(self.import_line(result)), result.stdout.index("[1/3]"))

    def test_every_lesson_gets_its_video(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload")

        videos = {x["title"]: x["video"] for x in self.lingq.lessons}
        self.assertEqual(videos[STEM], f"{WATCH}both")
        self.assertEqual(videos[f"{STEM} [auto]"], f"{WATCH}auto")
        self.assertEqual(videos[f"{STEM} [missing]"], f"{WATCH}missing")

    def test_the_bulk_setting_turns_it_on_and_no_upload_turns_it_off(self):
        self.write_config(lingq={"upload_bulk": "yes"})

        on = self.run_script("--playlist", PLAYLIST_URL)
        self.assertIn("saving to LingQ", self.import_line(on))
        self.assertEqual(len(self.lingq.titles(COURSE_ID)), 3)
        self.lingq.requests.clear()

        off = self.run_script("--playlist", PLAYLIST_URL, "--no-upload")
        self.assertIn("not getting saved to LingQ", self.import_line(off))
        self.assertEqual(self.lingq.requests, [])

    def test_the_episode_layout_has_its_own_setting(self):
        self.write_config(lingq={"upload_bulk": "yes"})  # not the one this run uses

        off = self.run_script("--playlist", PLAYLIST_URL, "--layout", "episode")
        self.assertIn("(turn it on with upload_episode = yes", self.import_line(off))
        self.assertEqual(self.lingq.requests, [])

        self.write_config(lingq={"upload_episode": "yes"})
        on = self.run_script("--playlist", PLAYLIST_URL, "--layout", "episode")
        self.assertIn("Episode import for", self.import_line(on))
        self.assertIn("saving to LingQ", self.import_line(on))

    def test_a_course_option_with_upload_off_is_said_to_be_ignored(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--course-name", "Otro")

        self.assertIn(
            "(--course-name and --course-id are ignored while upload is off)",
            self.import_line(result),
        )
        self.assertEqual(self.lingq.requests, [])


class RunMessageTests(AutoUploadTestCase):
    def test_a_run_ends_with_one_summary_that_has_the_downloads_and_the_upload_in_it(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--upload")

        text = result.stdout
        self.assertIn("\nRun summary:\nFinished: 3 fully complete", text)
        self.assertLess(text.index("Uploading this run's episodes"), text.index("Run summary:"))
        self.assertLess(text.index("Run summary:"), text.index("Uploaded 3 lessons to LingQ."))
        self.assertNotIn("Upload summary:", text)
        self.assertTrue(text.rstrip().splitlines()[-1].startswith("Success: 3 lessons uploaded to"))

    def test_the_earlier_episodes_of_upload_all_keep_their_own_upload_summary(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "2", "--no-upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "--upload-all")

        text = result.stdout
        self.assertEqual(text.count("Upload summary:"), 1)
        self.assertLess(text.index("Upload summary:"), text.index("[3/3]"))
        self.assertLess(text.index("Run summary:"), text.rstrip().rindex("Success:"))

    def test_the_pairs_line_says_downloaded_when_uploading_and_ready_to_import_when_not(self):
        uploading = self.run_script("--playlist", PLAYLIST_URL, "--upload")
        self.assertIn("Audio/SRT pairs downloaded in this run: 3", uploading.stdout)

        plain = self.run_script("--playlist", PLAYLIST_URL, "--no-upload", "--force")
        self.assertIn("Audio/SRT pairs ready to import: 3", plain.stdout)

    def skipped_lines(self, result):
        return [line for line in result.stdout.splitlines() if "Skipped download" in line]

    def test_a_skipped_download_with_uploading_off_just_says_it_was_skipped(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--no-upload")

        lines = self.skipped_lines(result)
        self.assertEqual(len(lines), 3)
        self.assertTrue(
            all(line.startswith("[") and "Skipped download: " in line for line in lines)
        )
        self.assertNotIn("Skipping", result.stdout)
        self.assertNotIn("already processed", result.stdout.split("Run summary")[0])

    def test_a_skipped_download_says_the_upload_is_complete_when_the_course_has_it(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        lines = self.skipped_lines(result)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all("Skipped download, upload complete: " in line for line in lines))
        self.assertIn("[1/3] Skipped download, upload complete: Mi Historia", lines[0])

    def test_a_skipped_download_says_not_uploaded_when_the_course_lacks_it(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--no-upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        lines = self.skipped_lines(result)
        self.assertTrue(all("Skipped download, not uploaded: " in line for line in lines))
        self.assertEqual(self.lingq.requests, [])  # this run processed nothing, so sent nothing

    def test_upload_all_uploads_first_so_the_skipped_lines_then_say_upload_complete(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--no-upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload-all")

        lines = self.skipped_lines(result)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all("Skipped download, upload complete: " in line for line in lines))

    def test_a_split_lesson_counts_as_uploaded_in_a_skipped_line(self):
        self.lingq.splits = {STEM}
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        self.assertTrue(all("upload complete" in line for line in self.skipped_lines(result)))

    def test_a_url_list_skipped_line_has_the_upload_status_too(self):
        urls = self.write_urls("both")
        self.run_script(urls, "-n", "1", "--upload", "--course-name", "Mi Curso")

        result = self.run_script(urls, "-n", "1", "--upload", "--course-name", "Mi Curso")

        (line,) = self.skipped_lines(result)
        self.assertIn("Skipped download, upload complete: ", line)

    def test_the_run_summary_counts_skipped_downloads_without_the_old_wording(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--no-upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--no-upload")

        self.assertIn("3 downloads skipped", result.stdout)
        self.assertNotIn("already processed", result.stdout)

    def test_a_url_list_also_has_a_run_summary(self):
        result = self.run_script(self.write_urls("both"), "--no-upload")

        self.assertIn("\nRun summary:\nFinished: 1 succeeded", result.stdout)


class NoVideoLineTests(AutoUploadTestCase):
    """A run says when lessons of its folder are in the course without their video."""

    def run_once_then_lose_videos(self, how_many=3):
        self.run_script("--playlist", PLAYLIST_URL, "--upload")
        for lesson in self.lingq.lessons[:how_many]:
            lesson["video"] = None
        self.lingq.requests.clear()
        self.lingq.patches.clear()

    def test_a_run_that_uploads_nothing_still_says_how_many_lessons_have_no_video(self):
        self.run_once_then_lose_videos()

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        self.assertIn(
            "3 lessons in the course have no YouTube video. Run with --upload-all to add the "
            "videos.",
            result.stdout,
        )
        self.assertEqual((self.lingq.requests, self.lingq.patches), ([], []))
        self.assertEqual(result.returncode, 0)

    def test_one_lesson_is_said_in_the_singular(self):
        self.run_once_then_lose_videos(1)

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        self.assertIn("1 lesson in the course has no YouTube video.", result.stdout)

    def test_nothing_is_said_when_every_lesson_has_its_video(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        self.assertNotIn("no YouTube video", result.stdout)

    def test_lessons_imported_by_hand_are_not_counted(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload")
        self.lingq.add_lesson(COURSE_ID, "Hecha a mano")

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        self.assertNotIn("no YouTube video", result.stdout)

    def test_upload_all_adds_the_videos_instead_of_saying_they_are_missing(self):
        self.run_once_then_lose_videos()

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload-all")

        self.assertNotIn("no YouTube video", result.stdout)
        self.assertEqual(len(self.lingq.patches), 3)

    def test_a_run_that_also_uploaded_says_it_just_before_the_closing_line(self):
        self.run_script("--playlist", PLAYLIST_URL, "-n", "2", "--upload")
        for lesson in self.lingq.lessons:
            lesson["video"] = None

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "3", "--upload")

        lines = result.stdout.rstrip().splitlines()
        self.assertIn("2 lessons in the course have no YouTube video", lines[-2])
        self.assertTrue(lines[-1].startswith("Success: 1 lessons uploaded to"))

    def test_a_url_list_says_it_too(self):
        urls = self.write_urls("both")
        self.run_script(urls, "-n", "1", "--upload", "--course-name", "Mi Curso")
        self.lingq.lessons[0]["video"] = None

        result = self.run_script(urls, "-n", "1", "--upload", "--course-name", "Mi Curso")

        self.assertIn("1 lesson in the course has no YouTube video.", result.stdout)


class CourseChoiceTests(AutoUploadTestCase):
    def test_a_second_run_finds_the_course_and_skips_what_it_already_has(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload")
        self.lingq.requests.clear()

        result = self.run_script("--playlist", PLAYLIST_URL, "--upload")

        self.assertIn("(existing course 777, 3 lessons)", self.import_line(result))
        self.assertEqual(self.lingq.requests, [])
        # The downloads are skipped too, so there is nothing to upload and nothing to say about it.
        self.assertEqual(result.stdout.count("Skipped download, upload complete"), 3)

    def test_a_playlist_title_with_punctuation_finds_the_course_of_that_exact_name(self):
        self.lingq.courses.append({"id": 60, "title": PLAYLIST_COURSE})

        result = self.run_script("--playlist", PLAYLIST_URL, "--upload")

        self.assertIn("(existing course 60, 0 lessons)", self.import_line(result))
        self.assertEqual(len(self.lingq.titles(60)), 3)

    def test_a_course_name_adds_to_the_course_of_that_name(self):
        result = self.run_script(
            "--playlist", PLAYLIST_URL, "--upload", "--course-name", "quick imports"
        )

        self.assertIn(
            'course name = "Quick Imports" (existing course 2954961', self.import_line(result)
        )
        self.assertEqual(len(self.lingq.titles(2954961)), 3)

    def test_a_course_name_no_course_has_makes_that_course(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload", "--course-name", "Mi curso")

        self.assertEqual(self.lingq.course(COURSE_ID)["title"], "Mi curso")

    def test_a_course_number_adds_to_that_course(self):
        self.run_script("--playlist", PLAYLIST_URL, "--upload", "--course-id", "2954962")

        self.assertEqual(len(self.lingq.titles(2954962)), 3)

    def test_a_url_list_in_the_bulk_layout_is_named_by_its_batch_name(self):
        result = self.run_script(
            self.write_urls("both", "auto"),
            "--layout",
            "bulk",
            "--batch-name",
            "Week 1",
            "--upload",
        )

        self.assertEqual(
            self.import_line(result),
            'Bulk import for 2 URLs — saving to LingQ course name = "Week 1" (new course)',
        )
        self.assertEqual(self.course_titles(), sorted([STEM, f"{STEM} [auto]"]))


class EpisodeLayoutTests(AutoUploadTestCase):
    def test_a_url_list_uploads_to_the_course_named_and_titles_that_collide_get_their_ids(self):
        result = self.run_script(
            self.write_urls("both", "auto"), "--upload", "--course-name", "Mi Curso"
        )

        self.assertEqual(
            self.import_line(result),
            'Episode import for 2 URLs — saving to LingQ course name = "Mi Curso" (new course)',
        )
        self.assertEqual(self.course_titles(), [f"{STEM} [auto]", f"{STEM} [both]"])
        videos = {x["title"]: x["video"] for x in self.lingq.lessons}
        self.assertEqual(videos[f"{STEM} [both]"], f"{WATCH}both")

    def test_a_url_list_in_a_second_run_does_not_upload_the_same_lessons_again(self):
        urls = self.write_urls("both", "auto")
        self.run_script(urls, "--upload", "--course-name", "Mi Curso")
        self.lingq.requests.clear()

        self.run_script(urls, "--upload", "--course-name", "Mi Curso")

        self.assertEqual(self.lingq.requests, [])

    def test_a_playlist_in_the_episode_layout_is_named_after_the_playlist(self):
        result = self.run_script("--playlist", PLAYLIST_URL, "--layout", "episode", "--upload")

        self.assertIn(f'course name = "{PLAYLIST_COURSE}" (new course)', self.import_line(result))
        self.assertEqual(
            self.course_titles(), sorted([STEM, f"{STEM} [auto]", f"{STEM} [missing]"])
        )


class StopsBeforeDownloadingTests(AutoUploadTestCase):
    def refused(self, *args, error):
        """Run it expecting a refusal, with nothing downloaded or uploaded."""
        result = self.run_script(*args, expect=2)
        self.assertIn(error, result.stderr)
        self.assertEqual(self.audio_downloads(), 0)
        self.assertEqual(self.lingq.requests, [])
        return result

    def test_uploading_without_an_api_key_stops_and_says_how_to_skip_it(self):
        del self.env["LINGQ_API_KEY"]

        result = self.refused("--playlist", PLAYLIST_URL, "--upload", error="No LingQ API key")

        self.assertIn("--no-upload", result.stderr)

    def test_the_setting_alone_also_needs_a_key(self):
        del self.env["LINGQ_API_KEY"]
        self.write_config(lingq={"upload_bulk": "yes"})

        self.refused("--playlist", PLAYLIST_URL, error="No LingQ API key")

    def test_a_refused_key_stops_the_run(self):
        self.lingq.status = 401

        self.refused("--playlist", PLAYLIST_URL, "--upload", error="refused the API key")

    def test_an_unreachable_lingq_stops_the_run(self):
        self.env["LINGQ_API_BASE"] = "http://127.0.0.1:9"

        self.refused("--playlist", PLAYLIST_URL, "--upload", error="Could not reach LingQ")

    def test_a_course_number_that_does_not_exist_stops_the_run(self):
        self.refused(
            "--playlist", PLAYLIST_URL, "--upload", "--course-id", "42", error="numbered 42"
        )

    def test_a_name_two_courses_share_stops_the_run(self):
        self.lingq.courses.append({"id": 1, "title": "Quick Imports"})

        self.refused(
            "--playlist",
            PLAYLIST_URL,
            "--upload",
            "--course-name",
            "Quick Imports",
            error="More than one ko course is named",
        )

    def test_a_name_and_a_number_together_stop_the_run(self):
        self.refused(
            "--playlist",
            PLAYLIST_URL,
            "--upload",
            "--course-name",
            "X",
            "--course-id",
            "5",
            error="either --course-name or --course-id",
        )

    def test_upload_all_cannot_be_combined_with_no_upload(self):
        self.refused(
            "--playlist", PLAYLIST_URL, "--upload-all", "--no-upload", error="can't be used with"
        )

    def test_a_url_list_in_the_episode_layout_needs_a_course_when_uploading(self):
        result = self.refused(self.write_urls("both"), "--upload", error="needs --course-name")

        self.assertIn("--no-upload", result.stderr)

    def test_the_same_url_list_runs_normally_when_not_uploading(self):
        self.run_script(self.write_urls("both"), "--no-upload")

        self.assertEqual(self.audio_downloads(), 1)


class AfterTheStartTests(AutoUploadTestCase):
    def test_an_upload_that_fails_does_not_undo_the_downloads_but_the_status_says_so(self):
        self.lingq.import_status = 500

        result = self.run_script("--playlist", PLAYLIST_URL, "--upload", expect=1)

        self.assertIn("UPLOAD FAILED", result.stderr)
        folder = next(self.out.glob("*__PLTEST123"))
        self.assertEqual(len(list((folder / "LingQ_Bulk_Import").glob("*.mp3"))), 3)

    def test_an_episode_that_failed_is_left_out_and_the_rest_are_uploaded(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "[auto]"
        self.write_config(**{"import": {"priority": "manual, macwhisper"}})

        self.run_script("--playlist", PLAYLIST_URL, "--upload", expect=1)

        self.assertEqual(self.course_titles(), sorted([STEM, f"{STEM} [missing]"]))

    def test_a_failed_lesson_is_listed_in_the_summary_and_exit_status(self):
        self.lingq.failing = {STEM: "bad subtitles"}

        result = self.run_script("--playlist", PLAYLIST_URL, "--upload", expect=1)

        self.assertIn(
            f"  {STEM}: bad subtitles", result.stdout.split("Not uploaded or not finished")[1]
        )


class UploadAllTests(AutoUploadTestCase):
    def earlier_run(self):
        """A run with upload off that only processes two of the three episodes."""
        self.run_script("--playlist", PLAYLIST_URL, "-n", "2")
        self.assertEqual(self.lingq.requests, [])

    def test_without_upload_all_only_this_runs_episodes_are_uploaded(self):
        self.earlier_run()

        self.run_script("--playlist", PLAYLIST_URL, "-n", "1", "--upload")

        self.assertEqual(self.course_titles(), [f"{STEM} [missing]"])

    def test_upload_all_sends_the_earlier_episodes_first_then_downloads_and_uploads_the_rest(self):
        self.earlier_run()

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "1", "--upload-all")

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 1])
        self.assertEqual(
            self.course_titles(), sorted([STEM, f"{STEM} [auto]", f"{STEM} [missing]"])
        )
        self.assertLess(
            result.stdout.index("Uploading earlier episodes to LingQ (--upload-all)"),
            result.stdout.index("[3/3]"),
        )
        self.assertLess(
            result.stdout.index("[3/3]"),
            result.stdout.index("Uploading this run's episodes to LingQ"),
        )

    def test_upload_all_turns_uploading_on_by_itself(self):
        self.earlier_run()

        result = self.run_script("--playlist", PLAYLIST_URL, "-n", "1", "--upload-all")

        self.assertIn("saving to LingQ", self.import_line(result))

    def test_upload_all_for_a_url_list_sends_earlier_videos_first(self):
        first = self.write_urls("both")
        self.run_script(first, "--no-upload")
        both_and_auto = self.write_urls("both", "auto")

        self.run_script(both_and_auto, "--upload-all", "--course-name", "Mi Curso", "-n", "1")

        self.assertEqual(len(self.lingq.requests), 2)  # the earlier video, then the new one
        # The new video has the same title as the first, so it goes under its video ID.
        self.assertEqual(self.course_titles(), sorted([STEM, f"{STEM} [auto]"]))


class CourseContentsTests(unittest.TestCase):
    def contents(self, *lessons):
        return autoupload.CourseContents.of(list(lessons))

    def test_a_lesson_is_there_by_its_video_or_by_its_title(self):
        contents = self.contents(
            CourseLesson(1, "Con video", f"{WATCH}abc"), CourseLesson(2, "Sin video", None)
        )

        self.assertTrue(contents.has("abc", None))
        self.assertTrue(contents.has(None, "Sin video"))
        self.assertTrue(contents.has("zzz", "Con video"))
        self.assertFalse(contents.has("zzz", "Otro"))
        self.assertFalse(contents.has(None, None))

    def test_the_parts_of_a_split_lesson_count_as_the_lesson(self):
        contents = self.contents(
            CourseLesson(1, "1: Largo", None), CourseLesson(2, "2: Largo", None)
        )

        self.assertTrue(contents.has(None, "Largo"))

    def test_the_status_words(self):
        contents = self.contents(CourseLesson(1, "Uno", None))

        self.assertEqual(autoupload.upload_status(contents, None, "Uno"), "upload complete")
        self.assertEqual(autoupload.upload_status(contents, None, "Dos"), "not uploaded")
        self.assertEqual(autoupload.upload_status(None, None, "Uno"), "")  # not uploading


class HelperTests(unittest.TestCase):
    def video_folder(self, report, with_files=True):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)  # (enterContext needs Python 3.11; CI also runs 3.10)
        directory = Path(temporary.name) / "Video__abc"
        (directory / "Extras").mkdir(parents=True)
        (directory / "Extras" / "report.json").write_text(json.dumps(report))
        if with_files:
            (directory / "Mi video.mp3").write_bytes(b"audio")
            (directory / "Mi video.srt").write_text("subtitles")
        return directory

    def test_a_finished_video_folder_is_a_lesson_with_its_plain_video_link(self):
        folder = self.video_folder(
            {"status": "complete", "filename_stem": "Mi video", "url": f"{WATCH}abc&list=PLx"}
        )

        [lesson] = autoupload.video_folder_lessons(folder)

        self.assertEqual(
            (lesson.title, lesson.audio.name, lesson.subtitles.name, lesson.link),
            ("Mi video", "Mi video.mp3", "Mi video.srt", f"{WATCH}abc"),
        )

    def test_an_unfinished_video_folder_is_not_a_lesson(self):
        report = {"status": "complete", "filename_stem": "Mi video", "url": f"{WATCH}abc"}

        self.assertEqual(
            autoupload.video_folder_lessons(self.video_folder(report | {"status": "failed"})), []
        )
        self.assertEqual(
            autoupload.video_folder_lessons(self.video_folder(report, with_files=False)), []
        )
        self.assertEqual(
            autoupload.video_folder_lessons(self.video_folder({"status": "complete"})), []
        )

    def test_lessons_that_share_a_title_each_get_their_video_id_and_others_are_left_alone(self):
        def lesson(title, video_id):
            return upload.Lesson(title, Path("a.mp3"), Path("a.srt"), f"{WATCH}{video_id}")

        lessons = [lesson("Igual", "aaa"), lesson("Igual", "bbb"), lesson("Solo", "ccc")]

        titles = [x.title for x in autoupload._distinct(lessons)]

        self.assertEqual(titles, ["Igual [aaa]", "Igual [bbb]", "Solo"])

    def test_the_not_saved_message_names_the_setting_for_the_layout(self):
        bulk = Options("ko", [], False, None, "never", ("manual",), "srt", "bulk")
        episode = Options(
            "ko",
            [],
            False,
            None,
            "never",
            ("manual",),
            "srt",
            "episode",
            upload=UploadChoices(layout="episode", course_id=5),
        )

        self.assertIn("upload_bulk = yes", autoupload.not_saved_message(bulk))
        self.assertNotIn("ignored", autoupload.not_saved_message(bulk))
        self.assertIn("upload_episode = yes", autoupload.not_saved_message(episode))
        self.assertIn("ignored while upload is off", autoupload.not_saved_message(episode))


if __name__ == "__main__":
    unittest.main()
