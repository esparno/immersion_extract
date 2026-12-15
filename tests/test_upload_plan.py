"""Tests for planning an upload: reading a bulk folder and choosing what to send."""

import json
import tempfile
import unittest
from pathlib import Path

from fake_lingq import make_bulk_folder

from lingq_videos import upload
from lingq_videos.errors import WorkflowError


class FolderTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "Mi Lista__PLX"

    def make(self, stems, language="es"):
        return make_bulk_folder(self.folder, stems, language)

    def plan(self, **kwargs):
        defaults = {"language": None, "course": None, "title": None}
        return upload.make_plan(self.folder, **(defaults | kwargs))

    def sent_titles(self, plan):
        return [lesson.title for request in plan.requests for _, lesson in request]


class SmallHelperTests(unittest.TestCase):
    def test_lingq_language_is_the_base_language(self):
        self.assertEqual(upload.lingq_language("pt-BR"), "pt")
        self.assertEqual(upload.lingq_language("es"), "es")
        self.assertEqual(upload.lingq_language("ZH-hans"), "zh")

    def test_a_course_title_drops_the_ids_after_the_folder_name(self):
        for name, title in {
            "Mi Lista__PLabc123": "Mi Lista",
            "Mi Lista__PLabc123__zh-hant": "Mi Lista",
            "Mi Lista": "Mi Lista",
            "Dos__partes__PLid": "Dos__partes",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(upload.default_course_title(Path("/x") / name), title)

    def test_a_long_course_title_fits_the_byte_limit(self):
        title = upload.default_course_title(Path("/x") / ("Título muy largo " * 10 + "__PLid"))

        self.assertLessEqual(len(title.encode()), upload.MAX_COURSE_TITLE_BYTES)

    def test_watch_url_gives_the_plain_address_or_nothing(self):
        plain = "https://www.youtube.com/watch?v=abcDEF12345"
        for url in (
            plain,
            "https://www.youtube.com/watch?v=abcDEF12345&list=PLx&index=4",
            "https://youtu.be/abcDEF12345?t=30",
            "https://www.youtube.com/shorts/abcDEF12345",
        ):
            with self.subTest(url=url):
                self.assertEqual(upload.watch_url(url), plain)
        self.assertIsNone(upload.watch_url("https://example.com/video"))


class GroupingTests(unittest.TestCase):
    def lesson(self, size):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (directory / "a.mp3").write_bytes(b"x" * size)
        (directory / "a.srt").write_bytes(b"")
        return upload.Lesson("a", directory / "a.mp3", directory / "a.srt")

    def sizes(self, requests):
        return [[placed[0] for placed in request] for request in requests]

    def test_nothing_to_send_makes_no_requests(self):
        self.assertEqual(upload.group_into_requests([], 100), [])

    def test_lessons_fill_a_request_up_to_its_size(self):
        placed = [(i, self.lesson(40)) for i in range(1, 6)]

        self.assertEqual(self.sizes(upload.group_into_requests(placed, 100)), [[1, 2], [3, 4], [5]])

    def test_lessons_that_exactly_fill_a_request_share_it(self):
        placed = [(1, self.lesson(50)), (2, self.lesson(50))]

        self.assertEqual(self.sizes(upload.group_into_requests(placed, 100)), [[1, 2]])

    def test_a_lesson_bigger_than_a_request_goes_alone(self):
        placed = [(1, self.lesson(10)), (2, self.lesson(500)), (3, self.lesson(10))]

        self.assertEqual(self.sizes(upload.group_into_requests(placed, 100)), [[1], [2], [3]])


class LessonFindingTests(FolderTestCase):
    def test_lessons_are_the_pairs_in_playlist_order(self):
        self.make(["Zeta", "Alfa", "Mike"])

        lessons, notes = upload.find_lessons(self.folder)

        self.assertEqual([lesson.title for lesson in lessons], ["Zeta", "Alfa", "Mike"])
        self.assertEqual(notes, [])

    def test_files_missing_from_the_list_come_last_alphabetically(self):
        self.make(["Zeta", "Alfa"])
        for stem in ("Yy", "Bb"):
            (self.folder / "LingQ_Bulk_Import" / f"{stem}.mp3").write_bytes(b"a")
            (self.folder / "LingQ_Bulk_Import" / f"{stem}.srt").write_bytes(b"s")

        lessons, _ = upload.find_lessons(self.folder)

        self.assertEqual([lesson.title for lesson in lessons], ["Zeta", "Alfa", "Bb", "Yy"])

    def test_a_file_without_its_partner_is_left_out_with_a_note(self):
        self.make(["Uno", "Dos", "Tres"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.srt").unlink()
        (self.folder / "LingQ_Bulk_Import" / "Tres.mp3").unlink()

        lessons, notes = upload.find_lessons(self.folder)

        self.assertEqual([lesson.title for lesson in lessons], ["Uno"])
        self.assertEqual(sorted(notes), ["Dos: no subtitles, left out", "Tres: no audio, left out"])

    def test_a_name_over_the_title_limit_is_left_out(self):
        self.make(["x" * 61])

        lessons, notes = upload.find_lessons(self.folder)

        self.assertEqual(lessons, [])
        self.assertIn("name is over 60 bytes", notes[0])

    def test_a_folder_without_the_bulk_folder_is_refused(self):
        self.folder.mkdir()

        with self.assertRaisesRegex(WorkflowError, "not a bulk import"):
            upload.find_lessons(self.folder)

    def test_names_waiting_to_be_shortened_are_refused(self):
        self.make(["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text('{"vid000": null}')

        with self.assertRaisesRegex(WorkflowError, "final names"):
            upload.find_lessons(self.folder)


class LinkFindingTests(FolderTestCase):
    def test_links_come_from_the_episode_list_by_video(self):
        self.make(["Uno", "Dos"])

        links = upload.find_links(self.folder, {"Uno", "Dos"})

        self.assertEqual(
            links,
            {
                "Uno": "https://www.youtube.com/watch?v=vid000",
                "Dos": "https://www.youtube.com/watch?v=vid001",
            },
        )

    def test_a_name_that_is_not_asked_for_gets_no_link(self):
        self.make(["Uno", "Dos"])

        self.assertEqual(list(upload.find_links(self.folder, {"Dos"})), ["Dos"])

    def test_no_episode_list_means_no_links(self):
        self.make(["Uno"])
        (self.folder / "episodes.txt").unlink()

        self.assertEqual(upload.find_links(self.folder, {"Uno"}), {})

    def test_an_older_folders_list_matches_names_without_the_characters_a_file_cannot_hold(self):
        self.make(["Agua el recurso"])
        (self.folder / "episodes.txt").unlink()
        (self.folder / "playlist_episodes.txt").write_text(
            "Playlist: X\n\nEpisode title | YouTube URL\n\n"
            "001. Agua: el recurso | https://www.youtube.com/watch?v=sSNwTXZXEO8&list=PLx\n"
            "not an episode line\n",
            encoding="utf-8",
        )

        links = upload.find_links(self.folder, {"Agua el recurso"})

        self.assertEqual(links, {"Agua el recurso": "https://www.youtube.com/watch?v=sSNwTXZXEO8"})

    def test_an_older_folders_shortened_names_are_followed(self):
        self.make(["Serie. Corto"])
        (self.folder / "episodes.txt").unlink()
        (self.folder / "playlist_episodes.txt").write_text(
            "001. Serie de nombre largo. Corto | https://youtu.be/AbCdEfGhIjK\n", encoding="utf-8"
        )
        (self.folder / "rename_map.json").write_text(
            json.dumps({"original_to_new": {"Serie de nombre largo. Corto": "Serie. Corto"}})
        )

        links = upload.find_links(self.folder, {"Serie. Corto"})

        self.assertEqual(links, {"Serie. Corto": "https://www.youtube.com/watch?v=AbCdEfGhIjK"})

    def test_the_current_list_wins_over_an_older_one(self):
        self.make(["Uno"])
        (self.folder / "playlist_episodes.txt").write_text(
            "001. Uno | https://www.youtube.com/watch?v=OTHERvideo1\n", encoding="utf-8"
        )

        links = upload.find_links(self.folder, {"Uno"})

        self.assertEqual(links["Uno"], "https://www.youtube.com/watch?v=vid000")


class LanguageChoiceTests(FolderTestCase):
    def test_the_language_given_wins_over_what_the_folder_remembers(self):
        self.make(["Uno"], language="es-MX")
        (self.folder / "Extras" / upload.RECORD_FILE).write_text('{"language": "fr"}')

        self.assertEqual(upload.folder_language(self.folder, "ko"), "ko")
        self.assertEqual(upload.folder_language(self.folder, None), "fr")  # the upload record
        (self.folder / "Extras" / upload.RECORD_FILE).unlink()
        self.assertEqual(upload.folder_language(self.folder, None), "es")  # the download

    def test_a_folder_that_knows_no_language_needs_one_given(self):
        self.make(["Uno"])
        (self.folder / "Extras" / "folder.json").unlink()

        with self.assertRaisesRegex(WorkflowError, "pass --language"):
            upload.folder_language(self.folder, None)


class PlanTests(FolderTestCase):
    def test_everything_is_planned_into_one_request_by_default(self):
        self.make(["Uno", "Dos", "Tres"])

        plan, record = self.plan()

        self.assertEqual(self.sent_titles(plan), ["Uno", "Dos", "Tres"])
        self.assertEqual(len(plan.requests), 1)
        self.assertEqual((plan.language, plan.course_id), ("es", None))
        self.assertEqual(plan.course_title, "Mi Lista")
        self.assertEqual((plan.already_sent, plan.left_for_later), (0, 0))
        self.assertEqual(record, {})

    def test_positions_count_from_one_across_the_whole_folder(self):
        self.make(["Uno", "Dos", "Tres"])

        plan, _ = self.plan()

        self.assertEqual([pos for pos, _ in plan.requests[0]], [1, 2, 3])

    def test_a_limit_keeps_the_first_lessons_and_counts_the_rest(self):
        self.make(["Uno", "Dos", "Tres", "Cuatro"])

        plan, _ = self.plan(limit=3)

        self.assertEqual(self.sent_titles(plan), ["Uno", "Dos", "Tres"])
        self.assertEqual(plan.left_for_later, 1)

    def test_lessons_the_record_says_were_sent_to_the_course_are_skipped(self):
        self.make(["Uno", "Dos", "Tres"])
        record = {"course": 9, "language": "es", "lessons": {"Uno": 9, "Dos": 9}}
        (self.folder / "Extras" / upload.RECORD_FILE).write_text(json.dumps(record))

        plan, _ = self.plan()

        self.assertEqual(self.sent_titles(plan), ["Tres"])
        self.assertEqual((plan.course_id, plan.already_sent), (9, 2))
        self.assertEqual([pos for pos, _ in plan.requests[0]], [3])

    def test_lessons_sent_to_another_course_are_sent_again(self):
        self.make(["Uno"])
        record = {"course": 9, "language": "es", "lessons": {"Uno": 9}}
        (self.folder / "Extras" / upload.RECORD_FILE).write_text(json.dumps(record))

        plan, _ = self.plan(course=10)

        self.assertEqual(self.sent_titles(plan), ["Uno"])
        self.assertEqual((plan.course_id, plan.already_sent), (10, 0))

    def test_a_lesson_too_big_for_a_request_is_not_counted_as_sent(self):
        self.make(["Uno", "Grande"])
        (self.folder / "LingQ_Bulk_Import" / "Grande.mp3").write_bytes(b"x" * 500)

        plan, _ = self.plan(request_bytes=200)

        self.assertEqual(self.sent_titles(plan), ["Uno"])
        self.assertEqual(plan.already_sent, 0)
        self.assertTrue(any("Grande" in note and "left out" in note for note in plan.notes))

    def test_a_title_names_a_new_course_only(self):
        self.make(["Uno"])
        (self.folder / "Extras" / upload.RECORD_FILE).write_text('{"course": 9, "language": "es"}')

        with self.assertRaisesRegex(WorkflowError, "only names a new course"):
            self.plan(title="Otro")

        plan, _ = self.plan(title="Otro", course=9)
        self.assertEqual(plan.course_id, 9)

    def test_a_new_courses_title_is_kept_from_the_record_or_given(self):
        self.make(["Uno"])
        (self.folder / "Extras" / upload.RECORD_FILE).write_text(
            '{"language": "es", "course_title": "Guardado"}'
        )

        self.assertEqual(self.plan()[0].course_title, "Guardado")
        self.assertEqual(self.plan(title="Nuevo")[0].course_title, "Nuevo")

    def test_a_folder_uploaded_in_another_language_is_refused(self):
        self.make(["Uno"])
        (self.folder / "Extras" / upload.RECORD_FILE).write_text('{"language": "ko"}')

        with self.assertRaisesRegex(WorkflowError, "uploaded as ko"):
            self.plan(language="es")

    def test_the_plan_carries_the_lessons_links(self):
        self.make(["Uno", "Dos"])

        plan, _ = self.plan()

        self.assertEqual(plan.links["Dos"], "https://www.youtube.com/watch?v=vid001")


class PendingLinksTests(FolderTestCase):
    def pending(self, plan, record, course):
        return upload.pending_links(plan, record, course)

    def test_lessons_about_to_be_sent_need_their_links(self):
        self.make(["Uno", "Dos"])
        plan, record = self.plan()

        self.assertEqual(self.pending(plan, record, None), ["Dos", "Uno"])

    def test_lessons_already_linked_in_that_course_do_not(self):
        self.make(["Uno", "Dos"])
        record = {
            "course": 9,
            "language": "es",
            "lessons": {"Uno": 9, "Dos": 9},
            "linked": {"Uno": 9},
        }
        (self.folder / "Extras" / upload.RECORD_FILE).write_text(json.dumps(record))
        plan, record = self.plan()

        self.assertEqual(self.pending(plan, record, 9), ["Dos"])

    def test_a_lesson_linked_in_another_course_needs_it_again(self):
        self.make(["Uno"])
        record = {"course": 9, "language": "es", "lessons": {"Uno": 9}, "linked": {"Uno": 9}}
        (self.folder / "Extras" / upload.RECORD_FILE).write_text(json.dumps(record))
        plan, record = self.plan(course=10)

        self.assertEqual(self.pending(plan, record, 10), ["Uno"])

    def test_lessons_without_a_link_are_not_pending(self):
        self.make(["Uno"])
        (self.folder / "episodes.txt").unlink()
        plan, record = self.plan()

        self.assertEqual(self.pending(plan, record, None), [])


class LessonProblemTests(unittest.TestCase):
    def sent(self, *titles):
        return [(i, upload.Lesson(t, Path(), Path())) for i, t in enumerate(titles, 1)]

    def test_replies_are_matched_by_order_when_they_list_every_lesson(self):
        reply = {"lessons": [{"status": "success"}, {"status": "error", "error": "bad"}]}

        self.assertEqual(upload.lesson_problems(reply, self.sent("A", "B")), [None, "bad"])

    def test_an_error_without_a_reason_still_counts(self):
        reply = {"lessons": [{"status": "error"}]}

        self.assertEqual(
            upload.lesson_problems(reply, self.sent("A")), ["LingQ reported an error"]
        )

    def test_replies_are_matched_by_title_when_the_count_differs(self):
        reply = {"lessons": [{"title": "B", "status": "success"}]}

        self.assertEqual(
            upload.lesson_problems(reply, self.sent("A", "B")),
            ["not mentioned in LingQ's reply", None],
        )

    def test_a_reply_without_lessons_leaves_every_lesson_unconfirmed(self):
        self.assertEqual(
            upload.lesson_problems({}, self.sent("A")), ["not mentioned in LingQ's reply"]
        )


if __name__ == "__main__":
    unittest.main()
