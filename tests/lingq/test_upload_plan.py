"""Tests for planning an upload: reading a folder and choosing what to send."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fake_lingq import make_bulk_folder

from immersion_extract import files, limits
from immersion_extract.errors import WorkflowError
from immersion_extract.lingq import (
    after_import,
    api,
    course_target,
    models,
    planning,
    reading,
    upload,
)
from immersion_extract.lingq.api import CourseLesson, NotFoundError

WATCH = "https://www.youtube.com/watch?v="


class FolderTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "Mi Lista__PLX"

    def make(self, stems, language="es", layout="bulk"):
        return make_bulk_folder(self.folder, stems, language, layout)

    def titles(self, lessons):
        return [lesson.title for lesson in lessons]


def lesson(title, size=10, link=None):
    """A lesson whose files are `size` bytes in all."""
    directory = Path(tempfile.mkdtemp())
    (directory / "a.mp3").write_bytes(b"x" * size)
    (directory / "a.srt").write_bytes(b"")
    return models.Lesson(title, directory / "a.mp3", directory / "a.srt", link)


class SmallHelperTests(unittest.TestCase):
    def test_lingq_language_is_the_base_language(self):
        self.assertEqual(course_target.lingq_language("pt-BR"), "pt")
        self.assertEqual(course_target.lingq_language("es"), "es")
        self.assertEqual(course_target.lingq_language("ZH-hans"), "zh")

    def test_a_course_title_drops_the_ids_after_the_folder_name(self):
        for name, title in {
            "Mi Lista__PLabc123": "Mi Lista",
            "Mi Lista__PLabc123__zh-hant": "Mi Lista",
            "Mi Lista": "Mi Lista",
            "Dos__partes__PLid": "Dos__partes",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(course_target.default_course_title(Path("/x") / name), title)

    def test_a_course_name_that_fits_keeps_every_character_it_has(self):
        for name in (
            "El Colmex: conocimiento, ciencia y cultura",
            "Korean conversations / 일상",
            "Pasado | Presente? ¿Sí!",
        ):
            with self.subTest(name=name):
                self.assertEqual(course_target.course_title(name), name)

    def test_a_course_name_is_tidied_but_otherwise_kept(self):
        self.assertEqual(course_target.course_title("  Mi   curso \n nuevo "), "Mi curso nuevo")

    def test_a_course_name_that_is_too_long_is_shortened_to_fit(self):
        title = course_target.course_title("Un curso de nombre larguísimo: " + "palabra " * 20)

        self.assertLessEqual(len(title.encode()), limits.MAX_TITLE_BYTES)
        self.assertTrue(title.startswith("Un curso de nombre larguísimo"))

    def test_a_long_course_title_fits_the_byte_limit(self):
        title = course_target.default_course_title(
            Path("/x") / ("Título muy largo " * 10 + "__PLid")
        )

        self.assertLessEqual(len(title.encode()), limits.MAX_TITLE_BYTES)

    def test_watch_url_gives_the_plain_address_or_nothing(self):
        plain = f"{WATCH}abcDEF12345"
        for url in (
            plain,
            "https://www.youtube.com/watch?v=abcDEF12345&list=PLx&index=4",
            "https://youtu.be/abcDEF12345?t=30",
            "https://www.youtube.com/shorts/abcDEF12345",
        ):
            with self.subTest(url=url):
                self.assertEqual(reading.watch_url(url), plain)
        self.assertIsNone(reading.watch_url("https://example.com/video"))

    def test_a_target_describes_itself_as_new_or_existing(self):
        self.assertEqual(
            models.Target("es", None, "Mi Curso").describe(),
            'saving to LingQ course name = "Mi Curso" (new course)',
        )
        self.assertIn("(existing course 7, 1 lesson)", models.Target("es", 7, "X", 1).describe())
        self.assertIn("(existing course 7, 12 lessons)", models.Target("es", 7, "X", 12).describe())


class DefaultCourseTitleTests(FolderTestCase):
    def test_the_playlists_real_title_is_used_when_the_folder_saved_it(self):
        self.make(["Uno"])
        (self.folder / "report.json").write_text(
            json.dumps({"title": "El Colmex: conocimiento, ciencia y cultura"})
        )

        self.assertEqual(
            course_target.default_course_title(self.folder),
            "El Colmex: conocimiento, ciencia y cultura",
        )

    def test_without_a_saved_title_the_folder_name_is_used_without_its_id(self):
        self.make(["Uno"])

        self.assertEqual(course_target.default_course_title(self.folder), "Mi Lista")


class GroupingTests(unittest.TestCase):
    def groups(self, requests):
        return [[x.title for x in request] for request in requests]

    def test_nothing_to_send_makes_no_requests(self):
        self.assertEqual(planning.group_into_requests([], 100), [])

    def test_lessons_fill_a_request_up_to_its_size(self):
        lessons = [lesson(str(i), 40) for i in range(1, 6)]

        self.assertEqual(
            self.groups(planning.group_into_requests(lessons, 100)), [["1", "2"], ["3", "4"], ["5"]]
        )

    def test_lessons_that_exactly_fill_a_request_share_it(self):
        lessons = [lesson("a", 50), lesson("b", 50)]

        self.assertEqual(self.groups(planning.group_into_requests(lessons, 100)), [["a", "b"]])

    def test_a_lesson_bigger_than_a_request_goes_alone(self):
        lessons = [lesson("a", 10), lesson("b", 500), lesson("c", 10)]

        self.assertEqual(
            self.groups(planning.group_into_requests(lessons, 100)), [["a"], ["b"], ["c"]]
        )


class LessonFindingTests(FolderTestCase):
    def test_lessons_are_the_pairs_in_playlist_order(self):
        self.make(["Zeta", "Alfa", "Mike"])

        lessons, notes = reading.find_lessons(self.folder)

        self.assertEqual(self.titles(lessons), ["Zeta", "Alfa", "Mike"])
        self.assertEqual(notes, [])

    def test_the_episode_layout_is_read_from_a_folder_for_each_episode(self):
        self.make(["Zeta", "Alfa"], layout="episode")

        lessons, _ = reading.find_lessons(self.folder)

        self.assertEqual(self.titles(lessons), ["Zeta", "Alfa"])
        self.assertEqual(lessons[0].audio, self.folder / "Zeta" / "Zeta.mp3")

    def test_files_missing_from_the_list_come_last_alphabetically(self):
        self.make(["Zeta", "Alfa"])
        for stem in ("Yy", "Bb"):
            (self.folder / "LingQ_Bulk_Import" / f"{stem}.mp3").write_bytes(b"a")
            (self.folder / "LingQ_Bulk_Import" / f"{stem}.srt").write_bytes(b"s")

        lessons, _ = reading.find_lessons(self.folder)

        self.assertEqual(self.titles(lessons), ["Zeta", "Alfa", "Bb", "Yy"])

    def test_a_file_without_its_partner_is_left_out_with_a_note(self):
        self.make(["Uno", "Dos", "Tres"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.srt").unlink()
        (self.folder / "LingQ_Bulk_Import" / "Tres.mp3").unlink()

        lessons, notes = reading.find_lessons(self.folder)

        self.assertEqual(self.titles(lessons), ["Uno"])
        self.assertEqual(sorted(notes), ["Dos: no subtitles, left out", "Tres: no audio, left out"])

    def test_a_name_over_the_title_limit_is_left_out(self):
        self.make(["x" * 61])

        lessons, notes = reading.find_lessons(self.folder)

        self.assertEqual(lessons, [])
        self.assertIn("name is over 60 bytes", notes[0])

    def test_a_folder_that_is_not_from_a_run_is_refused(self):
        self.folder.mkdir()

        with self.assertRaisesRegex(WorkflowError, "not a folder made by a playlist or batch"):
            reading.find_lessons(self.folder)

    def test_names_waiting_to_be_shortened_are_refused(self):
        self.make(["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text('{"vid000": null}')

        with self.assertRaisesRegex(WorkflowError, "final names"):
            reading.find_lessons(self.folder)

    def test_each_lesson_carries_its_video_link(self):
        self.make(["Uno", "Dos"])

        lessons, _ = reading.find_lessons(self.folder)

        self.assertEqual([x.link for x in lessons], [f"{WATCH}vid000", f"{WATCH}vid001"])


class LinkFindingTests(FolderTestCase):
    def test_links_come_from_the_episode_list_by_video(self):
        self.make(["Uno", "Dos"])

        links = reading.find_links(self.folder, {"Uno", "Dos"})

        self.assertEqual(links, {"Uno": f"{WATCH}vid000", "Dos": f"{WATCH}vid001"})

    def test_a_name_that_is_not_asked_for_gets_no_link(self):
        self.make(["Uno", "Dos"])

        self.assertEqual(list(reading.find_links(self.folder, {"Dos"})), ["Dos"])

    def test_no_episode_list_means_no_links(self):
        self.make(["Uno"])
        (self.folder / "episodes.txt").unlink()

        self.assertEqual(reading.find_links(self.folder, {"Uno"}), {})

    def test_an_older_folders_list_matches_names_without_the_characters_a_file_cannot_hold(self):
        self.make(["Agua el recurso"])
        (self.folder / "episodes.txt").unlink()
        (self.folder / "playlist_episodes.txt").write_text(
            "Playlist: X\n\nEpisode title | YouTube URL\n\n"
            "001. Agua: el recurso | https://www.youtube.com/watch?v=sSNwTXZXEO8&list=PLx\n"
            "not an episode line\n",
            encoding="utf-8",
        )

        links = reading.find_links(self.folder, {"Agua el recurso"})

        self.assertEqual(links, {"Agua el recurso": f"{WATCH}sSNwTXZXEO8"})

    def test_an_older_folders_shortened_names_are_followed(self):
        self.make(["Serie. Corto"])
        (self.folder / "episodes.txt").unlink()
        (self.folder / "playlist_episodes.txt").write_text(
            "001. Serie de nombre largo. Corto | https://youtu.be/AbCdEfGhIjK\n", encoding="utf-8"
        )
        (self.folder / "rename_map.json").write_text(
            json.dumps({"original_to_new": {"Serie de nombre largo. Corto": "Serie. Corto"}})
        )

        links = reading.find_links(self.folder, {"Serie. Corto"})

        self.assertEqual(links, {"Serie. Corto": f"{WATCH}AbCdEfGhIjK"})

    def test_the_current_list_wins_over_an_older_one(self):
        self.make(["Uno"])
        (self.folder / "playlist_episodes.txt").write_text(
            "001. Uno | https://www.youtube.com/watch?v=OTHERvideo1\n", encoding="utf-8"
        )

        links = reading.find_links(self.folder, {"Uno"})

        self.assertEqual(links["Uno"], f"{WATCH}vid000")


class LanguageChoiceTests(FolderTestCase):
    def test_the_language_given_wins_over_what_the_folder_remembers(self):
        self.make(["Uno"], language="es-MX")

        self.assertEqual(course_target.folder_language(self.folder, "ko"), "ko")
        self.assertEqual(course_target.folder_language(self.folder, None), "es")

    def test_a_folder_that_knows_no_language_needs_one_given(self):
        self.make(["Uno"])
        (self.folder / "Extras" / "folder.json").unlink()

        with self.assertRaisesRegex(WorkflowError, "pass --language"):
            course_target.folder_language(self.folder, None)


class PlanTests(unittest.TestCase):
    def plan(self, lessons, in_course=(), request_bytes=1000, limit=None):
        return planning.make_plan(lessons, list(in_course), request_bytes, limit)

    def sent(self, plan):
        return [x.title for request in plan.requests for x in request]

    def test_everything_new_is_planned_into_requests_in_order(self):
        plan = self.plan([lesson("Uno"), lesson("Dos"), lesson("Tres")])

        self.assertEqual(self.sent(plan), ["Uno", "Dos", "Tres"])
        self.assertEqual((plan.skipped, plan.left_for_later, plan.missing_link), ([], 0, []))

    def test_lessons_the_course_has_by_title_are_skipped_and_the_rest_keep_their_order(self):
        in_course = [CourseLesson(1, "Uno", None), CourseLesson(2, "Dos", None)]

        plan = self.plan([lesson("Uno"), lesson("Dos"), lesson("Tres")], in_course)

        self.assertEqual(self.sent(plan), ["Tres"])
        self.assertEqual(
            plan.skipped, [("Uno", "already in the course"), ("Dos", "already in the course")]
        )

    def test_a_skipped_lesson_without_its_video_is_listed_to_get_it(self):
        in_course = [CourseLesson(1, "Uno", None), CourseLesson(2, "Dos", f"{WATCH}b")]
        lessons = [lesson("Uno", link=f"{WATCH}a"), lesson("Dos", link=f"{WATCH}b")]

        plan = self.plan(lessons, in_course)

        self.assertEqual([x.lesson.title for x in plan.missing_link], ["Uno"])
        self.assertEqual([c.id for c in plan.missing_link[0].targets], [1])

    def test_a_lesson_with_no_link_of_ours_needs_none_added(self):
        plan = self.plan([lesson("Uno")], [CourseLesson(1, "Uno", None)])

        self.assertEqual(plan.missing_link, [])

    def test_a_lesson_whose_title_is_taken_by_a_different_video_goes_under_its_video_id(self):
        in_course = [CourseLesson(1, "Uno", f"{WATCH}SOMEOTHER")]

        plan = self.plan([lesson("Uno", link=f"{WATCH}abc123")], in_course)

        self.assertEqual(self.sent(plan), ["Uno [abc123]"])
        self.assertEqual(plan.skipped, [])

    def test_a_title_taken_by_the_same_video_is_skipped(self):
        in_course = [CourseLesson(1, "Uno", f"{WATCH}abc123&list=PLx")]

        plan = self.plan([lesson("Uno", link=f"{WATCH}abc123")], in_course)

        self.assertEqual(self.sent(plan), [])
        self.assertEqual(plan.skipped[0][0], "Uno")

    def test_a_limit_keeps_the_first_lessons_and_counts_the_rest(self):
        plan = self.plan([lesson(n) for n in ("a", "b", "c", "d")], limit=3)

        self.assertEqual(self.sent(plan), ["a", "b", "c"])
        self.assertEqual(plan.left_for_later, 1)

    def test_the_limit_counts_only_lessons_that_still_need_sending(self):
        plan = self.plan(
            [lesson("a"), lesson("b"), lesson("c")], [CourseLesson(1, "a", None)], limit=2
        )

        self.assertEqual(self.sent(plan), ["b", "c"])
        self.assertEqual(plan.left_for_later, 0)

    def test_a_lesson_too_big_for_a_request_is_skipped_with_the_reason(self):
        plan = self.plan(
            [lesson("Uno", 10), lesson("Grande", 5 * files.MIB)], request_bytes=2 * files.MIB
        )

        self.assertEqual(self.sent(plan), ["Uno"])
        ((title, why),) = plan.skipped
        self.assertEqual(title, "Grande")
        self.assertIn("5 MB is more than one request may hold (2 MB;", why)
        self.assertIn("the split command makes it into parts", why)

    def test_lessons_are_grouped_by_the_request_size(self):
        plan = self.plan([lesson(n, 40) for n in "abcde"], request_bytes=100)

        self.assertEqual([len(r) for r in plan.requests], [2, 2, 1])


class TargetTests(unittest.TestCase):
    def resolve(self, courses=(), details=None, **kwargs):
        details = details or {}

        def course_details(key, language, course_id):
            if course_id not in details:
                raise NotFoundError("no")
            return details[course_id]

        with (
            patch.object(api, "list_courses", return_value=list(courses)),
            patch.object(api, "course_details", side_effect=course_details),
        ):
            return course_target.resolve_target(
                "key", "es", **{"course_id": None, "course_name": None} | kwargs
            )

    def test_a_name_no_course_has_is_a_new_course(self):
        target = self.resolve([(1, "Otro")], course_name="Mi Curso")

        self.assertEqual(
            (target.course_id, target.title, target.lesson_count), (None, "Mi Curso", 0)
        )

    def test_a_name_one_course_has_is_that_course_with_its_lesson_count(self):
        target = self.resolve(
            [(1, "Otro"), (9, "mi  curso")], {9: ("mi  curso", 4)}, course_name="Mi Curso"
        )

        self.assertEqual((target.course_id, target.lesson_count), (9, 4))

    def test_a_name_two_courses_have_is_an_error_naming_both(self):
        with self.assertRaisesRegex(
            WorkflowError, "More than one es course.*\n.*1  Mi Curso\n.*2  Mi Curso"
        ):
            self.resolve([(1, "Mi Curso"), (2, "Mi Curso")], course_name="Mi Curso")

    def test_a_name_is_shortened_before_it_is_compared(self):
        long_name = "Mi curso " + "largo " * 20
        short = course_target.course_title(long_name)

        target = self.resolve([(5, short)], {5: (short, 1)}, course_name=long_name)

        self.assertEqual(target.course_id, 5)

    def test_a_course_number_must_exist(self):
        target = self.resolve(details={7: ("Siete", 2)}, course_id=7)
        self.assertEqual((target.course_id, target.title, target.lesson_count), (7, "Siete", 2))

        with self.assertRaisesRegex(WorkflowError, "no es course numbered 8"):
            self.resolve(details={7: ("Siete", 2)}, course_id=8)


class ReplyProblemTests(unittest.TestCase):
    def problems(self, reply, *titles):
        sent = [lesson(t) for t in titles]
        return [o.problem for o in upload.reply_outcomes(reply, sent)]

    def test_accepted_lessons_have_no_problem_and_refused_ones_say_why(self):
        reply = {
            "lessons": [
                {"pos": 1, "status": "created"},
                {"pos": 2, "status": "error", "error": "bad"},
            ]
        }

        self.assertEqual(self.problems(reply, "A", "B"), [None, "bad"])

    def test_an_error_without_a_reason_still_counts(self):
        self.assertEqual(
            self.problems({"lessons": [{"pos": 1, "status": "error"}]}, "A"),
            ["LingQ reported an error"],
        )

    def test_a_reply_without_lessons_leaves_every_lesson_unconfirmed(self):
        self.assertEqual(self.problems({}, "A"), ["not mentioned in LingQ's reply"])


class SummaryTests(unittest.TestCase):
    def summary(self, result, target=None):
        out = io.StringIO()
        with redirect_stdout(out):
            upload.print_summary(result, target)
        return out.getvalue()

    def test_the_summary_lists_what_went_wrong_with_the_reason(self):
        result = models.Result(
            uploaded=["Uno"],
            skipped=[("Dos", "too big for one request")],
            failed=[("Tres", "bad subtitles")],
            left_for_later=4,
        )

        text = self.summary(result)

        self.assertIn("Uploaded 1 lessons to LingQ.", text)
        self.assertIn("4 more are left for the next run (limit).", text)
        self.assertIn("Not uploaded or not finished (2):", text)
        self.assertIn("  Dos: too big for one request", text)
        self.assertIn("  Tres: bad subtitles", text)

    def test_lessons_already_in_the_course_are_one_line_however_many_there_are(self):
        skipped = [(f"Episodio {i}", "already in the course") for i in range(48)]

        text = self.summary(models.Result(skipped=skipped))

        self.assertIn("Skipped (already in the course): 48 lessons.", text)
        self.assertNotIn("Episodio", text)
        self.assertNotIn("Not uploaded or not finished", text)

    def test_one_lesson_already_in_the_course_is_said_in_the_singular(self):
        text = self.summary(models.Result(skipped=[("Uno", "already in the course")]))

        self.assertIn("Skipped (already in the course): 1 lesson.", text)

    def test_lessons_already_there_are_not_counted_among_the_problems(self):
        result = models.Result(
            skipped=[("Uno", "already in the course"), ("Dos", "already in the course")],
            failed=[("Tres", "bad subtitles")],
        )

        text = self.summary(result)

        self.assertIn("Skipped (already in the course): 2 lessons.", text)
        self.assertIn("Not uploaded or not finished (1):", text)  # only the real problem
        self.assertNotIn("  Uno", text)
        self.assertIn("Finished with problems: 1 could not be done", text)

    def test_a_clean_upload_has_no_list(self):
        self.assertNotIn("Not uploaded", self.summary(models.Result(uploaded=["Uno"])))

    def test_failures_and_lessons_left_out_are_problems_but_lessons_already_there_are_not(self):
        self.assertFalse(models.Result(skipped=[("a", "already in the course")]).has_problems)
        self.assertTrue(models.Result(failed=[("a", "x")]).has_problems)
        self.assertTrue(
            models.Result(skipped=[("a", "5 MB is more than one request")]).has_problems
        )

    def test_the_last_line_is_a_verdict(self):
        target = models.Target("es", 77, "Mi Curso")

        success = self.summary(models.Result(uploaded=["a", "b"]), target)
        nothing = self.summary(models.Result(skipped=[("a", "already in the course")]), target)
        problems = self.summary(models.Result(uploaded=["a"], failed=[("b", "x")]), target)

        self.assertEqual(
            success.splitlines()[-1], 'Success: 2 lessons uploaded to "Mi Curso" (course 77).'
        )
        self.assertEqual(
            nothing.splitlines()[-1], "Nothing new to upload: everything was already in the course."
        )
        self.assertEqual(
            problems.splitlines()[-1], "Finished with problems: 1 could not be done (listed above)."
        )

    def test_the_summary_starts_with_a_heading_and_counts_what_a_split_made(self):
        result = models.Result(uploaded=["a", "b"], split_lessons=1, extra_parts=1)

        lines = self.summary(result).splitlines()

        self.assertEqual(lines[0], "Upload summary:")
        self.assertEqual(
            lines[1], "Uploaded 2 lessons to LingQ (LingQ split 1 of them, so the course got 3)."
        )


if __name__ == "__main__":
    unittest.main()


class VideoJobTests(unittest.TestCase):
    """Where a just-sent lesson's video goes."""

    def job(self, outcome_id, in_course=(), parts=(), unreadable=None):
        return after_import._new_lesson_job(
            lesson("Uno"),
            models.Outcome(None, outcome_id),
            list(in_course),
            list(parts),
            unreadable,
        )

    def test_the_number_in_the_reply_is_where_the_video_goes(self):
        job = self.job(7)

        self.assertEqual((job.ids, job.problem), ([7], None))

    def test_every_part_of_a_split_lesson_gets_the_video_once(self):
        parts = [CourseLesson(7, "1: Uno", None), CourseLesson(8, "2: Uno", None)]

        self.assertEqual(self.job(7, parts=parts).ids, [7, 8])

    def test_without_a_number_a_title_only_the_course_has_once_is_used(self):
        job = self.job(None, in_course=[CourseLesson(5, "Uno", None), CourseLesson(6, "Dos", None)])

        self.assertEqual((job.ids, job.problem), ([5], None))

    def test_without_a_number_a_title_the_course_has_twice_is_a_problem(self):
        in_course = [CourseLesson(5, "Uno", None), CourseLesson(6, "Uno", None)]

        job = self.job(None, in_course=in_course)

        self.assertEqual((job.ids, job.problem), ([], "more than one lesson has this title"))

    def test_without_a_number_a_lesson_the_course_lacks_is_a_problem(self):
        job = self.job(None, in_course=[CourseLesson(6, "Dos", None)])

        self.assertEqual((job.ids, job.problem), ([], "not found in the course"))

    def test_a_course_that_could_not_be_read_is_the_problem(self):
        job = self.job(None, unreadable="could not read the course's lessons: boom")

        self.assertEqual(job.problem, "could not read the course's lessons: boom")
