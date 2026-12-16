"""Tests for when LingQ changes what was sent: splitting long lessons, giving other titles."""

import json
import unittest
from pathlib import Path

from fake_lingq import COURSE_ID, UploadTestCase

from lingq_videos import upload
from lingq_videos.lingq_api import CourseLesson

WATCH = "https://www.youtube.com/watch?v="


def a_lesson(title, link=None):
    return upload.Lesson(title, Path("a.mp3"), Path("a.srt"), link)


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
        self.assertIn("Note: LingQ titled the lesson for 'Dos' as 'Otro nombre'", result.stdout)
        self.assertIn("Notes from LingQ (1):", result.stdout)

    def test_the_reply_is_matched_by_the_position_sent_not_by_its_order(self):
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
        self.assertIn("Note: LingQ split 'Largo' into 2 lessons", result.stdout)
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
        return [(i, a_lesson(t)) for i, t in enumerate(titles, 1)]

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


class SplitTitleTests(unittest.TestCase):
    def test_a_numbered_copy_of_the_title_is_a_split_part(self):
        self.assertTrue(upload.is_split_part("1: 10. La Guerra Fría", "10. La Guerra Fría"))
        self.assertTrue(upload.is_split_part("12: Largo", "Largo"))

    def test_other_titles_are_not(self):
        self.assertFalse(upload.is_split_part("Largo", "Largo"))
        self.assertFalse(upload.is_split_part("1: Largo y más", "Largo"))
        self.assertFalse(upload.is_split_part("a: Largo", "Largo"))
        self.assertFalse(upload.is_split_part("1: Largo", "Largo."))

    def test_a_title_with_regex_characters_is_matched_literally(self):
        self.assertTrue(upload.is_split_part("2: ¿Qué (es) esto?", "¿Qué (es) esto?"))


class PlanWithSplitPartsTests(unittest.TestCase):
    def plan(self, lessons, in_course):
        return upload.make_plan(lessons, in_course, 10_000)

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
