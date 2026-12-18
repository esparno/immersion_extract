"""Tests for when LingQ changes what was sent: splitting long lessons, giving other titles."""

import json
import re
import unittest
from pathlib import Path
from unittest import mock

from fake_lingq import COURSE_ID, TWO_PER_REQUEST, UploadTestCase

from immersion_extract.lingq import after_import, models, planning, upload
from immersion_extract.sources import youtube
from immersion_extract.errors import WorkflowError
from immersion_extract.lingq.api import CourseLesson

WATCH = "https://www.youtube.com/watch?v="


def a_lesson(title, link=None):
    return models.Lesson(title, Path("a.mp3"), Path("a.srt"), link)


class VideosByLessonNumberTests(UploadTestCase):
    def videos(self):
        """The video on each lesson in the course, in the order the lessons were made."""
        return [x["video"] for x in self.lingq.lessons if x["course"] == COURSE_ID]

    def test_a_lesson_that_lingq_gave_another_lessons_title_still_gets_its_own_video(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.retitled = {"Tres": "Uno"}  # two lessons now have the title "Uno"

        result = self.upload(self.folder)

        self.assertEqual(self.videos(), [f"{WATCH}vid000", f"{WATCH}vid001", f"{WATCH}vid002"])
        self.assertNotIn("LINK NOT ADDED", result.stdout)

    def test_a_lesson_that_lingq_gave_a_new_title_gets_its_video_and_a_note(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.retitled = {"Dos": "Otro nombre"}

        result = self.upload(self.folder)

        self.assertEqual(self.videos(), [f"{WATCH}vid000", f"{WATCH}vid001"])
        self.assertIn("  LingQ titled the lesson for 'Dos' as 'Otro nombre'", result.stdout)
        self.assertIn("Notes from LingQ (1):", result.stdout)

    def test_the_reply_is_matched_by_the_lessons_place_in_the_request_not_by_its_order(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.shuffle_reply = True

        self.upload(self.folder)

        self.assertEqual(self.videos(), [f"{WATCH}vid000", f"{WATCH}vid001", f"{WATCH}vid002"])

    def test_a_reply_without_lesson_numbers_falls_back_to_finding_lessons_by_title(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.reply_text = json.dumps(
            {
                "collection": COURSE_ID,
                "lessons": [
                    {"pos": 1, "title": "Uno", "status": "created"},
                    {"pos": 2, "title": "Dos", "status": "created"},
                ],
            }
        )

        result = self.upload(self.folder)

        self.assertEqual(self.videos(), [f"{WATCH}vid000", f"{WATCH}vid001"])
        self.assertNotIn("LINK NOT ADDED", result.stdout)

    def test_a_title_used_twice_before_the_upload_does_not_block_the_new_lessons_link(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Dos")  # already there, no video, and twice
        self.lingq.add_lesson(50, "Dos")

        result = self.upload(self.folder, expect=1)

        self.assertEqual(self.videos_in(50)[2], f"{WATCH}vid000")  # the new "Uno"
        self.assertIn("LINK NOT ADDED: Dos: more than one lesson has this title", result.stdout)

    def videos_in(self, course):
        return [x["video"] for x in self.lingq.lessons if x["course"] == course]


class RenameTests(UploadTestCase):
    def titles_in_course(self):
        return self.lingq.titles(COURSE_ID)

    def title_updates(self):
        return [body for _, body, _ in self.lingq.patches if "title" in body]

    def test_a_lesson_that_lingq_gave_another_title_is_renamed_to_the_one_we_sent(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.retitled = {"Tres": "Uno"}  # the lesson for "Tres" came back as a second "Uno"

        result = self.upload(self.folder)

        self.assertEqual(self.titles_in_course(), ["Uno", "Dos", "Tres"])
        self.assertEqual(self.title_updates(), [{"title": "Tres"}])
        self.assertIn(
            "LingQ titled the lesson for 'Tres' as 'Uno'; renamed it to 'Tres'", result.stdout
        )

    def test_a_second_run_after_a_rename_finds_every_lesson_and_sends_nothing(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.retitled = {"Tres": "Uno"}
        self.upload(self.folder)
        self.lingq.requests.clear()
        self.lingq.patches.clear()

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(self.lingq.patches, [])

    def test_a_rename_that_lingq_forgets_is_sent_again_until_it_is_kept(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.retitled = {"Dos": "Otro nombre"}
        self.lingq.lose_updates = 1

        self.upload(self.folder)

        self.assertEqual(self.titles_in_course(), ["Uno", "Dos"])
        self.assertEqual(len(self.title_updates()), 2)

    def test_a_rename_that_is_refused_is_a_note_not_a_failure_and_the_video_still_lands(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.retitled = {"Dos": "Otro nombre"}
        self.lingq.title_update_status = 500

        result = self.upload(self.folder)

        self.assertIn("could not rename it", result.stdout)
        self.assertEqual(self.titles_in_course(), ["Uno", "Otro nombre"])
        self.assertEqual(self.lingq.lessons[1]["video"], f"{WATCH}vid001")

    def test_a_title_that_differs_only_in_spacing_or_form_is_left_alone(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.retitled = {"Dos": "  Dos "}

        result = self.upload(self.folder)

        self.assertEqual(self.title_updates(), [])
        self.assertNotIn("Notes from LingQ", result.stdout)

    def test_the_parts_of_a_split_lesson_are_never_renamed(self):
        self.make_folder(["Uno", "Largo"])
        self.lingq.splits = {"Largo"}

        self.upload(self.folder)

        self.assertEqual(self.title_updates(), [])
        self.assertEqual(self.titles_in_course(), ["Uno", "1: Largo", "2: Largo"])


class PositionTests(UploadTestCase):
    """LingQ numbers the lessons of a request 1, 2, 3... and looks titles up by that number."""

    def test_lessons_are_numbered_from_one_in_every_request(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(5)])

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        for request in self.lingq.requests:
            self.assertEqual(
                [x["pos"] for x in request["lessons"]], list(range(1, len(request["lessons"]) + 1))
            )

    def test_lessons_added_to_a_course_keep_their_titles_and_videos_when_lingq_matches_by_number(
        self,
    ):
        self.lingq.title_by_position = True
        self.make_folder(["Uno", "Dos", "Tres"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres", "Cuatro", "Cinco", "Seis", "Siete"])

        self.upload(
            self.folder
        )  # sends "Cuatro".."Siete"; before the fix, "Siete" came back as "Cuatro"

        self.assertEqual(
            self.lingq.titles(COURSE_ID),
            ["Uno", "Dos", "Tres", "Cuatro", "Cinco", "Seis", "Siete"],
        )
        videos = [x["video"] for x in self.lingq.lessons if x["course"] == COURSE_ID]
        self.assertEqual(videos, [f"{WATCH}vid{i:03d}" for i in range(7)])

    def test_a_reply_numbered_by_request_is_not_confused_with_the_lessons_course_positions(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres", "Cuatro", "Cinco"])

        result = self.upload(self.folder)

        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertNotIn("Notes from LingQ", result.stdout)


class LibraryTitleTests(UploadTestCase):
    """LingQ's library pages read a separate copy of each title, which can lag or not follow."""

    def library_titles(self):
        return [x["library"] for x in self.lingq.lessons if x["course"] == COURSE_ID]

    def title_updates(self):
        return [body["title"] for _, body, _ in self.lingq.patches if "title" in body]

    def setUp(self):
        super().setUp()
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.retitled = {"Tres": "Uno"}  # the lesson for "Tres" comes back as a second "Uno"

    def test_a_rename_the_library_shows_is_left_alone(self):
        self.upload(self.folder)

        self.assertEqual(self.library_titles(), ["Uno", "Dos", "Tres"])
        self.assertEqual(self.title_updates(), ["Tres"])

    def test_a_library_that_did_not_follow_the_rename_is_nudged_by_renaming_away_and_back(self):
        self.lingq.library_stale_updates = 1  # LingQ keeps the old title the first time

        result = self.upload(self.folder)

        self.assertEqual(self.library_titles(), ["Uno", "Dos", "Tres"])
        self.assertEqual(self.title_updates(), ["Tres", "Tres (renaming)", "Tres"])
        self.assertIn(
            "showed the old title for 'Tres'; renamed it away and back to refresh it", result.stdout
        )

    def test_a_library_that_never_catches_up_is_reported_without_failing_the_run(self):
        self.lingq.library_stale_updates = 99

        result = self.upload(self.folder)

        self.assertIn("may still show the old title for 'Tres'", result.stdout)
        self.assertEqual(
            [x["title"] for x in self.lingq.lessons][-1], "Tres"
        )  # the lesson is right

    def test_the_library_is_not_looked_at_when_nothing_was_renamed(self):
        self.lingq.retitled = {}

        self.upload(self.folder)

        self.assertFalse([g for g, _ in self.lingq.gets if "/search/" in g])

    def test_a_library_listing_that_cannot_be_read_is_a_note_not_an_error(self):
        self.lingq.search_status = 500

        result = self.upload(self.folder)

        self.assertIn("could not check LingQ's library listing", result.stdout)
        self.assertEqual(self.title_updates(), ["Tres"])  # the rename itself still happened


class LateSplitPartTests(UploadTestCase):
    """LingQ makes a split lesson's parts one after another, so a part can appear late."""

    def setUp(self):
        super().setUp()
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.splits = {"Tres"}

    def videos(self):
        return {x["title"]: x["video"] for x in self.lingq.lessons if x["course"] == COURSE_ID}

    def course_listings(self):
        return [
            g for g, _ in self.lingq.gets if re.search(r"/collections/\d+/lessons/\?page=1&", g)
        ]

    def test_a_second_part_that_appears_after_the_first_look_still_gets_the_video(self):
        self.lingq.late_parts = {"Tres": 1}  # missing from the first look at the course

        result = self.upload(self.folder)

        videos = self.videos()
        self.assertEqual(videos["1: Tres"], f"{WATCH}vid002")
        self.assertEqual(videos["2: Tres"], f"{WATCH}vid002")
        self.assertIn("LingQ split 'Tres' into 2 lessons", result.stdout)
        self.assertNotIn("into 1 lessons", result.stdout)
        self.assertNotIn("no YouTube video", result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_it_keeps_looking_while_the_parts_are_still_appearing(self):
        self.lingq.late_parts = {"Tres": 3}

        result = self.upload(self.folder)

        self.assertEqual(self.videos()["2: Tres"], f"{WATCH}vid002")
        self.assertNotIn("no YouTube video", result.stdout)

    def test_a_part_that_never_appears_is_a_note_not_a_failure(self):
        self.lingq.late_parts = {"Tres": 10**6}

        result = self.upload(self.folder)

        self.assertEqual(self.videos()["1: Tres"], f"{WATCH}vid002")
        self.assertIn("only the first part of 'Tres'", result.stdout)
        self.assertNotIn("into 1 lessons", result.stdout)
        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_a_course_with_nothing_split_is_read_once(self):
        self.lingq.splits = set()

        self.upload(self.folder)

        self.assertEqual(len(self.course_listings()), 1)

    def test_a_split_that_is_already_complete_costs_only_one_more_look(self):
        self.upload(self.folder)

        self.assertEqual(len(self.course_listings()), 2)  # one to see it, one to be sure


class ReadCourseWhenSplitTests(unittest.TestCase):
    """What the course read does when parts appear, with the reads and waits faked."""

    def read(self, listings):
        lesson = models.Lesson("Tres", Path(), Path())
        target = models.Target("es", 5, "Curso")
        with (
            mock.patch.object(upload.api, "list_course_lessons", side_effect=listings) as lst,
            mock.patch.object(upload.api, "pause") as pause,
        ):
            lessons = after_import._read_course_when_split("key", target, [lesson])
        return lessons, lst.call_count, pause.call_args_list

    def parts(self, count):
        return [CourseLesson(i, f"{i}: Tres", None) for i in range(1, count + 1)]

    def test_a_course_with_no_split_lessons_is_read_once_without_waiting(self):
        other = [CourseLesson(1, "Tres", None)]

        lessons, reads, pauses = self.read([other])

        self.assertEqual((lessons, reads, pauses), (other, 1, []))

    def test_a_lone_first_part_is_read_again_until_the_parts_stop_changing(self):
        lessons, reads, pauses = self.read([self.parts(1), self.parts(2), self.parts(2)])

        self.assertEqual((len(lessons), reads), (2, 3))
        self.assertEqual(len(pauses), 2)

    def test_two_parts_are_confirmed_by_one_more_look(self):
        lessons, reads, _ = self.read([self.parts(2), self.parts(2)])

        self.assertEqual((len(lessons), reads), (2, 2))

    def test_a_third_part_that_appears_late_is_noticed(self):
        lessons, reads, _ = self.read([self.parts(2), self.parts(3), self.parts(3)])

        self.assertEqual((len(lessons), reads), (3, 3))

    def test_it_gives_up_after_the_waits_and_returns_the_last_look(self):
        waits = len(after_import.SPLIT_WAITS)

        lessons, reads, pauses = self.read([self.parts(1)] * (waits + 1))

        self.assertEqual((len(lessons), reads, len(pauses)), (1, waits + 1, waits))

    def test_a_failed_look_keeps_the_last_good_one(self):
        lessons, reads, _ = self.read([self.parts(1), WorkflowError("LingQ is busy")])

        self.assertEqual((len(lessons), reads), (1, 2))


class SplitLessonTests(UploadTestCase):
    def setUp(self):
        super().setUp()
        self.make_folder(["Uno", "Largo"])
        self.lingq.splits = {"Largo"}

    def parts(self, course=COURSE_ID):
        return {x["title"]: x["video"] for x in self.lingq.lessons if x["course"] == course}

    def test_both_parts_of_a_split_lesson_get_its_video_and_a_note_says_it_was_split(self):
        result = self.upload(self.folder)

        self.assertEqual(
            self.parts(),
            {"Uno": f"{WATCH}vid000", "1: Largo": f"{WATCH}vid001", "2: Largo": f"{WATCH}vid001"},
        )
        self.assertIn("  LingQ split 'Largo' into 2 lessons", result.stdout)
        self.assertEqual(result.stdout.count("LingQ split 'Largo'"), 1)  # said once, in the summary
        self.assertIn("(LingQ split 1 of them, so the course got 3)", result.stdout)
        self.assertNotIn("LINK NOT ADDED", result.stdout)

    def test_a_second_run_knows_the_split_parts_are_the_lesson_and_sends_nothing(self):
        self.upload(self.folder)
        self.lingq.requests.clear()
        self.lingq.patches.clear()

        result = self.upload(self.folder)

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(self.lingq.patches, [])
        self.assertIn("Skipped (already in the course): Largo", result.stdout)

    def test_split_parts_that_lack_the_video_get_it_without_an_import(self):
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Uno", video=f"{WATCH}vid000")
        self.lingq.add_lesson(50, "1: Largo")
        self.lingq.add_lesson(50, "2: Largo")

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(
            self.parts(50),
            {"Uno": f"{WATCH}vid000", "1: Largo": f"{WATCH}vid001", "2: Largo": f"{WATCH}vid001"},
        )


class ReplyOutcomeTests(unittest.TestCase):
    def sent(self, *titles):
        return [a_lesson(t) for t in titles]

    def test_each_lesson_is_matched_by_its_position_and_carries_its_number(self):
        reply = {
            "lessons": [
                {"pos": 2, "id": 22, "status": "created"},
                {"pos": 1, "id": 11, "status": "created"},
            ]
        }

        outcomes = upload.reply_outcomes(reply, self.sent("A", "B"))

        self.assertEqual([(o.problem, o.id) for o in outcomes], [(None, 11), (None, 22)])

    def test_a_lesson_that_lingq_refused_has_a_problem_and_no_number(self):
        reply = {"lessons": [{"pos": 1, "status": "error", "error": "bad"}]}

        (outcome,) = upload.reply_outcomes(reply, self.sent("A"))

        self.assertEqual((outcome.problem, outcome.id), ("bad", None))

    def test_audio_lingq_finds_too_long_says_the_split_command_makes_it_into_parts(self):
        error = {"audio": ["The audio length must be between 10 seconds and 120 minutes."]}
        reply = {"lessons": [{"pos": 1, "status": "error", "error": error}]}

        (outcome,) = upload.reply_outcomes(reply, self.sent("A"))

        self.assertIn("between 10 seconds and 120 minutes", outcome.problem)
        self.assertTrue(outcome.problem.endswith("(the split command makes long audio into parts)"))

    def test_without_positions_the_order_or_the_title_is_used(self):
        by_order = {"lessons": [{"id": 1}, {"id": 2}]}
        by_title = {"lessons": [{"title": "B", "id": 9}]}

        self.assertEqual(
            [o.id for o in upload.reply_outcomes(by_order, self.sent("A", "B"))], [1, 2]
        )
        self.assertEqual(
            [(o.problem, o.id) for o in upload.reply_outcomes(by_title, self.sent("A", "B"))],
            [("not mentioned in LingQ's reply", None), (None, 9)],
        )

    def test_an_id_that_is_not_a_number_is_ignored(self):
        reply = {"lessons": [{"pos": 1, "id": "abc", "status": "created"}]}

        (outcome,) = upload.reply_outcomes(reply, self.sent("A"))

        self.assertIsNone(outcome.id)


class SameTitleTests(unittest.TestCase):
    def test_spacing_and_accent_form_do_not_make_a_different_title(self):
        self.assertTrue(planning.same_title("Fría", "Fri\u0301a"))  # a composed and a decomposed í
        self.assertTrue(planning.same_title("  Dos   cosas ", "Dos cosas"))

    def test_a_different_word_or_capital_does_make_one(self):
        self.assertFalse(planning.same_title("Dos", "Tres"))
        self.assertFalse(planning.same_title("Dos", "dos"))


class SplitTitleTests(unittest.TestCase):
    def test_a_numbered_copy_of_the_title_is_a_split_part(self):
        self.assertTrue(planning.is_split_part("1: 10. La Guerra Fría", "10. La Guerra Fría"))
        self.assertTrue(planning.is_split_part("12: Largo", "Largo"))

    def test_other_titles_are_not(self):
        self.assertFalse(planning.is_split_part("Largo", "Largo"))
        self.assertFalse(planning.is_split_part("1: Largo y más", "Largo"))
        self.assertFalse(planning.is_split_part("a: Largo", "Largo"))
        self.assertFalse(planning.is_split_part("1: Largo", "Largo."))

    def test_a_title_with_regex_characters_is_matched_literally(self):
        self.assertTrue(planning.is_split_part("2: ¿Qué (es) esto?", "¿Qué (es) esto?"))

    def test_the_title_a_part_was_split_from_is_what_follows_the_number(self):
        self.assertEqual(planning.split_title("1: 10. La Guerra Fría"), "10. La Guerra Fría")
        self.assertEqual(planning.split_title("12: ¿Qué (es) esto?"), "¿Qué (es) esto?")

    def test_a_title_that_is_not_a_part_name_has_no_original(self):
        for title in ("Largo", "a: Largo", "1:Largo", "10. La Guerra Fría"):
            self.assertIsNone(planning.split_title(title), title)


class PlanWithSplitPartsTests(unittest.TestCase):
    def plan(self, lessons, in_course):
        return planning.make_plan(lessons, in_course, 10_000)

    def test_split_parts_count_as_the_lesson_and_are_not_sent_again(self):
        in_course = [CourseLesson(1, "1: Largo", None), CourseLesson(2, "2: Largo", None)]

        plan = self.plan([a_lesson("Largo")], in_course)

        self.assertEqual(plan.requests, [])
        self.assertEqual(plan.skipped, [("Largo", "already in the course")])

    def test_every_split_part_without_the_video_is_listed_to_get_it(self):
        in_course = [
            CourseLesson(1, "1: Largo", None),
            CourseLesson(2, "2: Largo", f"{WATCH}vid"),
            CourseLesson(3, "3: Largo", None),
        ]

        plan = self.plan([a_lesson("Largo", f"{WATCH}vid")], in_course)

        (missing,) = plan.missing_link
        self.assertEqual([c.id for c in missing.targets], [1, 3])

    def test_parts_that_already_have_this_lessons_video_need_nothing(self):
        in_course = [
            CourseLesson(1, "1: Largo", f"{WATCH}vid"),
            CourseLesson(2, "2: Largo", f"{WATCH}vid"),
        ]

        plan = self.plan([a_lesson("Largo", f"{WATCH}vid")], in_course)

        self.assertEqual(plan.missing_link, [])

    def test_two_lessons_with_exactly_the_title_are_a_problem_not_a_guess(self):
        in_course = [CourseLesson(1, "Uno", None), CourseLesson(2, "Uno", None)]

        plan = self.plan([a_lesson("Uno", f"{WATCH}vid")], in_course)

        (missing,) = plan.missing_link
        self.assertEqual(missing.targets, [])
        self.assertEqual(missing.problem, "more than one lesson has this title")


if __name__ == "__main__":
    unittest.main()


class WatchLinkTests(unittest.TestCase):
    def test_a_video_id_becomes_the_plain_watch_link(self):
        self.assertEqual(youtube.watch_link("abc_-123"), "https://www.youtube.com/watch?v=abc_-123")

    def test_the_link_reads_back_to_the_same_id(self):
        self.assertEqual(youtube.video_id_from_url(youtube.watch_link("abc_-123")), "abc_-123")
