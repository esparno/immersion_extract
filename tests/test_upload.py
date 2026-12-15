"""Tests for uploading a bulk folder to LingQ, against a local stand-in for LingQ."""

import unittest

from fake_lingq import COURSE_ID, KEY, TWO_PER_REQUEST, UploadTestCase

from lingq_videos import upload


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
        self.assertEqual(self.record()["course"], COURSE_ID)
        self.assertEqual(set(self.record()["lessons"]), {"Uno 오늘", "Dos", "Tres"})

    def test_a_folder_without_extras_still_records_what_was_uploaded(self):
        self.make_folder(["Uno"])
        import shutil

        shutil.rmtree(self.folder / "Extras")

        self.upload(self.folder, "--language", "es")
        result = self.upload(self.folder, "--language", "es")

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertIn("Nothing to upload", result.stdout)

    def test_lessons_follow_the_playlist_order_not_the_alphabet(self):
        self.make_folder(["Zeta", "Alfa", "Mike"])

        self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Zeta", "Alfa", "Mike"])

    def test_a_second_run_skips_what_was_uploaded(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)

        result = self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertIn("Nothing to upload", result.stdout)

    def test_new_episodes_go_to_the_course_made_before(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])

        self.upload(self.folder)

        second = self.lingq.requests[1]
        self.assertEqual(second["fields"]["collection"], str(COURSE_ID))
        self.assertNotIn("collection_title", second["fields"])
        self.assertEqual(self.titles(second), ["Tres"])
        self.assertEqual(second["lessons"][0]["pos"], 3)

    def test_an_existing_course_can_be_chosen(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", 4242)

        (request,) = self.lingq.requests
        self.assertEqual(request["fields"]["collection"], "4242")
        self.assertNotIn("collection_title", request["fields"])
        self.assertEqual(self.record()["course"], 4242)  # later runs add to the same course

    def test_lessons_sent_to_one_course_are_sent_again_to_another(self):
        self.make_folder(["Uno"])
        self.upload(self.folder, "--course", 1)
        self.lingq.course_id = 2

        self.upload(self.folder, "--course", 2)

        self.assertEqual(len(self.lingq.requests), 2)

    def test_lessons_go_in_requests_up_to_the_size_limit_into_one_course(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(5)])

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        self.assertEqual(self.lingq.requests[1]["fields"]["collection"], str(COURSE_ID))
        self.assertEqual(self.lingq.requests[2]["lessons"][0]["pos"], 5)

    def test_small_lessons_all_fit_in_one_request_by_default(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(25)])

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [25])

    def test_a_lesson_too_big_for_a_request_is_left_out_with_a_note(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.mp3").write_bytes(b"x" * 500)

        result = self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("Dos: ", result.stdout)
        self.assertIn("more than one request may hold", result.stdout)

    def test_a_lesson_that_lingq_refuses_is_not_recorded_and_is_tried_again(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.failing = {"Dos": "bad subtitles"}

        result = self.upload(self.folder, expect=1)

        self.assertIn("NOT UPLOADED: Dos: bad subtitles", result.stdout)
        self.assertEqual(set(self.record()["lessons"]), {"Uno", "Tres"})
        self.lingq.failing = {}
        self.upload(self.folder)
        self.assertEqual(self.titles(self.lingq.requests[1]), ["Dos"])

    def test_a_dry_run_sends_nothing_and_needs_no_key(self):
        self.make_folder(["Uno", "Dos"])
        del self.env["LINGQ_API_KEY"]

        result = self.upload(self.folder, "--dry-run")

        self.assertEqual(self.lingq.requests, [])
        self.assertFalse((self.folder / "Extras" / upload.RECORD_FILE).exists())
        self.assertIn("2 lessons to upload to a new course, 'Mi Lista'", result.stdout)
        self.assertIn("1. Uno", result.stdout)
        self.assertIn("Dry run: nothing was sent", result.stdout)


class UploadPacingTests(UploadTestCase):
    def test_each_batch_waits_for_the_one_before_it_to_finish(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.delay = 0.3

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual(len(self.lingq.requests), 3)
        self.assertEqual(self.lingq.most_in_flight, 1)  # never two requests at once

    def test_a_failed_batch_stops_the_run_before_the_next_one_is_sent(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.status = 500

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST, expect=2)

        self.assertEqual(len(self.lingq.requests), 1)


class UploadLimitTests(UploadTestCase):
    def test_a_limit_uploads_that_many_per_run_into_the_same_course(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        first = self.upload(self.folder, "--limit", 3)
        self.assertIn("9 more left for the next run", first.stdout)
        for _ in range(3):
            self.upload(self.folder, "-n", 3)

        sizes = [len(r["lessons"]) for r in self.lingq.requests]
        self.assertEqual(sizes, [3, 3, 3, 3])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        for request in self.lingq.requests[1:]:
            self.assertEqual(request["fields"]["collection"], str(COURSE_ID))
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(12)])
        self.assertEqual(self.lingq.requests[3]["lessons"][0]["pos"], 10)

    def test_a_run_sends_its_limit_in_requests_and_the_next_run_continues(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(20)])

        self.upload(self.folder, "--limit", 12, "--request-mb", TWO_PER_REQUEST)
        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 6)
        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 10)
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(20)])
        self.assertTrue(all("collection" in r["fields"] for r in self.lingq.requests[1:]))

    def test_without_a_limit_everything_in_the_folder_is_uploaded(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        result = self.upload(self.folder)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 12)
        self.assertNotIn("left for the next run", result.stdout)
        self.assertEqual(len(self.record()["lessons"]), 12)

    def test_a_limit_of_zero_means_no_limit_even_if_config_ini_sets_one(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder, "--limit", 0)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 6)

    def test_the_request_size_can_come_from_config_ini(self):
        self.make_folder([f"Episodio {i}" for i in range(5)])
        self.write_config(limits={"upload_request_mb": TWO_PER_REQUEST})

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])

    def test_the_limit_can_come_from_config_ini_and_the_command_line_wins(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder)
        self.upload(self.folder, "--limit", 3)
        self.upload(self.folder, "--limit", 0)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 3, 1])

    def test_a_limit_counts_only_lessons_still_to_send(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.upload(self.folder, "-n", 2)
        self.lingq.failing = {"Tres": "bad"}

        self.upload(self.folder, "-n", 2, expect=1)

        self.assertEqual(self.titles(self.lingq.requests[1]), ["Tres"])

    def test_a_dry_run_shows_the_limit(self):
        self.make_folder(["Uno", "Dos", "Tres"])

        result = self.upload(self.folder, "--dry-run", "-n", 2)

        self.assertIn("2 lessons to upload", result.stdout)
        self.assertIn("1 more left for the next run", result.stdout)
        self.assertNotIn("Tres", result.stdout.split("more left")[1])


class UploadChoicesTests(UploadTestCase):
    def test_a_regional_language_is_sent_as_its_base_language(self):
        self.make_folder(["Uno"], language="pt-br")

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/pt/collections/import/")

    def test_language_can_be_chosen_but_not_changed_after_uploading(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder, "--language", "ko")
        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/ko/collections/import/")

        result = self.upload(self.folder, "--language", "es", expect=2)

        self.assertIn("uploaded as ko", result.stderr)

    def test_the_course_title_is_the_folder_name_without_its_id_and_fits_the_limit(self):
        folder = self.make_folder(
            ["Uno"], folder=self.root / ("Una lista con un nombre muy largo " * 3 + "__PLABC")
        )

        self.upload(folder)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertLessEqual(len(title.encode()), 60)
        self.assertTrue(title.startswith("Una lista con un nombre muy largo"))
        self.assertNotIn("PLABC", title)

    def test_a_course_title_can_be_given_and_is_shortened(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--title", "Mi curso " + "largo " * 20)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertTrue(title.startswith("Mi curso largo"))
        self.assertLessEqual(len(title.encode()), 60)

    def test_title_conflicts_are_explained(self):
        self.make_folder(["Uno", "Dos"])
        result = self.upload(self.folder, "--course", 5, "--title", "X", expect=2)
        self.assertIn("can't be used with --course", result.stderr)

        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])
        result = self.upload(self.folder, "--title", "Otro", expect=2)
        self.assertIn(f"course {COURSE_ID}", result.stderr)

    def test_a_folder_can_be_given_by_its_name_in_the_output_folder(self):
        self.make_folder(["Uno"], folder=self.out / "Mi Lista__PLX")
        self.out.mkdir(exist_ok=True)

        self.upload("Mi Lista__PLX", "--output-dir", self.out)

        self.assertEqual(len(self.lingq.requests), 1)

    def test_a_pair_missing_its_subtitles_is_left_out_with_a_note(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.srt").unlink()

        result = self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("Dos: no subtitles, left out", result.stdout)

    def test_names_still_waiting_to_be_shortened_stop_the_upload(self):
        self.make_folder(["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text('{"vid000": null}')

        result = self.upload(self.folder, expect=2)

        self.assertIn("final names", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_folder_that_is_not_a_bulk_import_is_refused(self):
        (self.root / "plain").mkdir()

        result = self.upload(self.root / "plain", expect=2)

        self.assertIn("not a bulk import", result.stderr)


if __name__ == "__main__":
    unittest.main()
