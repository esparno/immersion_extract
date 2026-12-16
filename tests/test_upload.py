"""Tests for the upload command, against a local stand-in for LingQ."""

import unittest

from fake_lingq import COURSE_ID, KEY, TWO_PER_REQUEST, UploadTestCase


class UploadTests(UploadTestCase):
    def test_a_new_course_gets_every_pair_with_matching_titles_and_files(self):
        self.make_folder(["Uno 오늘", "Dos", "Tres"])

        result = self.upload(self.folder)

        (request,) = self.lingq.requests
        self.assertEqual(request["path"], "/api/v3/es/collections/import/")
        self.assertEqual(request["auth"], f"Token {KEY}")
        self.assertEqual(request["fields"]["collection_title"], "Mi Lista")
        self.assertNotIn("collection", request["fields"])
        self.assertEqual(request["fields"]["status"], "private")
        self.assertEqual(self.titles(request), ["Uno 오늘", "Dos", "Tres"])
        self.assertEqual([item["pos"] for item in request["lessons"]], [1, 2, 3])
        for item in request["lessons"]:
            audio, subtitles = (request["files"][i] for i in item["files"])
            self.assertEqual(audio, (f"{item['title']}.mp3", f"audio of {item['title']}".encode()))
            self.assertEqual(
                subtitles, (f"{item['title']}.srt", f"subtitles of {item['title']}".encode())
            )
        self.assertIn(f"Created course {COURSE_ID}", result.stdout)
        self.assertEqual(self.lingq.titles(COURSE_ID), ["Uno 오늘", "Dos", "Tres"])

    def test_lessons_follow_the_playlist_order_not_the_alphabet(self):
        self.make_folder(["Zeta", "Alfa", "Mike"])

        self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Zeta", "Alfa", "Mike"])

    def test_a_folder_with_a_folder_for_each_episode_uploads_too(self):
        self.make_folder(["Uno", "Dos"], layout="episode")

        self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno", "Dos"])

    def test_the_course_the_folder_name_made_is_found_again_by_name(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])

        result = self.upload(self.folder)

        second = self.lingq.requests[1]
        self.assertEqual(second["fields"]["collection"], str(COURSE_ID))
        self.assertNotIn("collection_title", second["fields"])
        self.assertEqual(self.titles(second), ["Tres"])
        self.assertEqual(second["lessons"][0]["pos"], 1)  # numbered within the request
        self.assertIn("existing course 777, 2 lessons", result.stdout)

    def test_lessons_already_in_the_course_are_skipped_with_a_message_and_counted_at_the_end(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)

        result = self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertIn("Skipped (already in the course): Uno", result.stdout)
        self.assertIn("Skipped (already in the course): Dos", result.stdout)
        end = result.stdout.split("Uploaded 0 lessons")[1]
        self.assertIn("Skipped (already in the course): 2 lessons.", end)
        self.assertNotIn("Uno", end)  # the end says how many, not which
        self.assertNotIn("Not uploaded or not finished", end)  # nothing went wrong

    def test_lessons_deleted_in_lingq_are_uploaded_again_because_nothing_is_kept_locally(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.lingq.lessons.clear()

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 2)
        self.assertEqual(self.titles(self.lingq.requests[1]), ["Uno", "Dos"])
        self.assertFalse(list(self.folder.rglob("lingq_upload.json")))

    def test_a_lesson_that_lingq_refuses_is_reported_and_tried_again_next_time(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.failing = {"Dos": "bad subtitles"}

        result = self.upload(self.folder, expect=1)

        self.assertIn("NOT UPLOADED: Dos: bad subtitles", result.stdout)
        self.assertEqual(self.lingq.titles(COURSE_ID), ["Uno", "Tres"])
        self.lingq.failing = {}
        self.upload(self.folder)
        self.assertEqual(self.titles(self.lingq.requests[1]), ["Dos"])

    def test_the_language_comes_from_the_folder_and_a_regional_one_is_sent_as_its_base(self):
        self.make_folder(["Uno"], language="pt-br")

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/pt/collections/import/")

    def test_a_language_can_be_given(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--language", "ko")

        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/ko/collections/import/")

    def test_a_folder_that_knows_no_language_needs_one_given(self):
        self.make_folder(["Uno"])
        (self.folder / "Extras" / "folder.json").unlink()

        result = self.upload(self.folder, expect=2)

        self.assertIn("pass --language", result.stderr)

    def test_a_folder_can_be_given_by_its_name_in_the_output_folder(self):
        self.make_folder(["Uno"], folder=self.out / "Mi Lista__PLX")

        self.upload("Mi Lista__PLX", "--output-dir", self.out)

        self.assertEqual(len(self.lingq.requests), 1)

    def test_a_folder_that_is_missing_or_not_a_playlist_folder_is_refused(self):
        result = self.upload(self.root / "nowhere", expect=2)
        self.assertIn("Folder not found", result.stderr)

        (self.root / "plain").mkdir()
        result = self.upload(self.root / "plain", expect=2)
        self.assertIn("not a folder made by a playlist or batch run", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_names_still_waiting_to_be_shortened_stop_the_upload(self):
        self.make_folder(["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text('{"vid000": null}')

        result = self.upload(self.folder, expect=2)

        self.assertIn("final names", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_pair_missing_its_subtitles_is_left_out_with_a_note(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.srt").unlink()

        result = self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("Dos: no subtitles, left out", result.stdout)

    def test_a_dry_run_checks_the_course_but_sends_nothing(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.requests.clear()
        self.lingq.patches.clear()

        result = self.upload(self.folder, "--dry-run")

        self.assertEqual(self.lingq.requests, [])
        self.assertEqual(self.lingq.patches, [])
        self.assertIn("Skipped (already in the course): Uno", result.stdout)
        self.assertIn("    Tres  (", result.stdout)
        self.assertNotIn("    Uno  (", result.stdout)  # already in the course: not listed to send
        self.assertIn("Dry run: nothing was sent", result.stdout)

    def test_a_dry_run_without_a_key_lists_everything_and_asks_lingq_nothing(self):
        self.make_folder(["Uno", "Dos"])
        del self.env["LINGQ_API_KEY"]

        result = self.upload(self.folder, "--dry-run")

        self.assertEqual(self.lingq.gets, [])
        self.assertIn("no API key: the course isn't checked", result.stdout)
        self.assertIn("Uno", result.stdout)


class ClosingMessageTests(UploadTestCase):
    def test_a_clean_upload_ends_by_saying_it_succeeded_and_where(self):
        self.make_folder(["Uno", "Dos", "Tres"])

        result = self.upload(self.folder)

        lines = result.stdout.splitlines()
        self.assertIn("Upload summary:", lines)
        self.assertEqual(
            lines[-1], f'Success: 3 lessons uploaded to "Mi Lista" (course {COURSE_ID}).'
        )

    def test_the_videos_are_reported_as_added_when_they_all_were(self):
        self.make_folder(["Uno", "Dos"])

        result = self.upload(self.folder)

        self.assertIn("Adding YouTube videos to 2 lessons", result.stdout)
        self.assertIn("Added videos to 2 lessons.", result.stdout)

    def test_the_videos_line_says_how_many_were_added_when_some_were_not(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Dos")  # twice, so its video can't be placed
        self.lingq.add_lesson(50, "Dos")

        result = self.upload(self.folder, expect=1)

        self.assertIn("Added videos to 1 of 2 lessons.", result.stdout)

    def test_a_run_with_nothing_new_says_so_instead_of_claiming_success(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)

        result = self.upload(self.folder)

        self.assertEqual(
            result.stdout.splitlines()[-1],
            "Nothing new to upload: everything was already in the course.",
        )

    def test_a_run_with_problems_ends_by_saying_so_and_the_exit_status_agrees(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.failing = {"Dos": "bad subtitles"}

        result = self.upload(self.folder, expect=1)

        self.assertEqual(
            result.stdout.splitlines()[-1],
            "Finished with problems: 1 could not be done (listed above).",
        )


class CourseChoiceTests(UploadTestCase):
    def test_a_course_name_that_matches_one_course_exactly_adds_to_it(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course-name", "test upload course")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "3005692")
        self.assertIn('"test upload course" (existing course 3005692', result.stdout)

    def test_the_match_ignores_capitals_and_extra_spaces(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course-name", "  QUICK   imports ")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "2954961")

    def test_part_of_a_course_name_is_not_a_match_so_a_new_course_is_made(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course-name", "Quick")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection_title"], "Quick")
        self.assertIn('"Quick" (new course)', result.stdout)

    def test_a_name_no_course_has_makes_a_new_course_with_that_name(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course-name", "Mi curso nuevo")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection_title"], "Mi curso nuevo")
        self.assertEqual(self.lingq.course(COURSE_ID)["title"], "Mi curso nuevo")

    def test_a_long_course_name_is_shortened_to_fit(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course-name", "Mi curso " + "largo " * 20)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertTrue(title.startswith("Mi curso largo"))
        self.assertLessEqual(len(title.encode()), 60)

    def test_the_folder_name_is_the_default_course_name_without_its_id(self):
        folder = self.make_folder(
            ["Uno"], folder=self.root / ("Una lista muy larga " * 4 + "__PLabc")
        )

        self.upload(folder)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertLessEqual(len(title.encode()), 60)
        self.assertTrue(title.startswith("Una lista muy larga"))
        self.assertNotIn("PLabc", title)

    def test_two_courses_with_the_same_name_are_an_error_that_lists_them(self):
        self.make_folder(["Uno"])
        self.lingq.courses.append({"id": 1, "title": "Quick Imports"})

        result = self.upload(self.folder, "--course-name", "Quick Imports", expect=2)

        self.assertIn("More than one es course is named", result.stderr)
        self.assertIn("2954961  Quick Imports", result.stderr)
        self.assertIn("--course-id", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_course_number_is_checked_and_used(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course-id", 2954962)

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "2954962")
        self.assertIn('"Quick Imports 2" (existing course 2954962, 0 lessons)', result.stdout)

    def test_a_course_number_that_does_not_exist_is_an_error_and_sends_nothing(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course-id", 42, expect=2)

        self.assertIn("no es course numbered 42", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_name_and_a_number_together_are_refused(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course-name", "X", "--course-id", 5, expect=2)

        self.assertIn("either --course-name or --course-id", result.stderr)
        self.assertEqual(self.lingq.gets, [])


class SizeAndLimitTests(UploadTestCase):
    def test_lessons_go_in_requests_up_to_the_size_limit(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(5)])

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        self.assertEqual(self.lingq.requests[1]["fields"]["collection"], str(COURSE_ID))
        self.assertEqual(self.lingq.requests[2]["lessons"][0]["pos"], 1)

    def test_small_lessons_all_fit_in_one_request_by_default(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(25)])

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [25])

    def test_the_request_size_can_come_from_config_ini(self):
        self.make_folder([f"Episodio {i}" for i in range(5)])
        self.write_config(limits={"upload_request_mb": TWO_PER_REQUEST})

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])

    def test_a_lesson_too_big_for_a_request_is_skipped_and_listed_with_the_reason(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.mp3").write_bytes(b"x" * 500)

        result = self.upload(self.folder, "--request-mb", TWO_PER_REQUEST, expect=1)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("more than one request may hold", result.stdout)
        self.assertIn("Finished with problems: 1 could not be done (listed above).", result.stdout)
        self.assertIn("  Dos: ", result.stdout.split("Not uploaded or not finished")[1])

    def test_each_request_waits_for_the_one_before_it_to_finish(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.delay = 0.3

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual(len(self.lingq.requests), 3)
        self.assertEqual(self.lingq.most_in_flight, 1)  # never two requests at once

    def test_a_failed_request_stops_the_ones_after_it(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.import_status = 500

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST, expect=2)

        self.assertEqual(len(self.lingq.requests), 1)

    def test_a_limit_uploads_that_many_per_run_into_the_same_course(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        first = self.upload(self.folder, "--limit", 3)
        self.assertIn("9 more are left for the next run", first.stdout)
        for _ in range(3):
            self.upload(self.folder, "-n", 3)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [3, 3, 3, 3])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        self.assertTrue(all("collection" in r["fields"] for r in self.lingq.requests[1:]))
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(12)])

    def test_a_run_sends_its_limit_in_requests_and_the_next_run_continues(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(20)])

        self.upload(self.folder, "--limit", 12, "--request-mb", TWO_PER_REQUEST)
        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 6)
        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 10)
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(20)])

    def test_without_a_limit_everything_in_the_folder_is_uploaded(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        result = self.upload(self.folder)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 12)
        self.assertNotIn("left for the next run", result.stdout)

    def test_a_limit_of_zero_means_no_limit_even_if_config_ini_sets_one(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder, "--limit", 0)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 6)

    def test_the_limit_can_come_from_config_ini_and_the_command_line_wins(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder)
        self.upload(self.folder, "--limit", 3)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 3])

    def test_the_limit_counts_only_lessons_that_still_need_sending(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.upload(self.folder, "-n", 2)

        self.upload(self.folder, "-n", 2)

        self.assertEqual(self.titles(self.lingq.requests[1]), ["Tres"])


if __name__ == "__main__":
    unittest.main()
