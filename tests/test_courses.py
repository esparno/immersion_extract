"""Tests for listing LingQ courses and choosing one by title."""

import subprocess
import unittest

from fake_lingq import KEY, UploadTestCase


class CoursesTests(UploadTestCase):
    def courses(self, *args, expect=0):
        result = subprocess.run(
            [*self.command, "courses", *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        self.assertNotIn(KEY, result.stdout + result.stderr)
        return result

    def test_every_course_is_listed_with_its_number_across_pages(self):
        result = self.courses("--language", "es")

        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "3005692  test upload course")
        self.assertEqual(len(lines), 6)  # five courses and the count
        self.assertIn("5 es courses found.", lines[-1])
        self.assertEqual(len(self.lingq.gets), 3)  # three pages of two
        self.assertTrue(all(auth == f"Token {KEY}" for _, auth in self.lingq.gets))
        self.assertIn("/api/v3/es/collections/my/", self.lingq.gets[0][0])

    def test_a_search_word_keeps_matching_titles_ignoring_capitals(self):
        result = self.courses("QUICK", "--language", "es")

        self.assertEqual(
            result.stdout.splitlines(),
            ["2954961  Quick Imports", "2954962  Quick Imports 2", "2 es courses found."],
        )

    def test_nothing_found_is_said_plainly(self):
        result = self.courses("zzz", "-l", "es")

        self.assertEqual(result.stdout.strip(), "No es courses found.")

    def test_the_language_comes_from_config_ini_when_not_given(self):
        self.courses()

        self.assertIn("/api/v3/ko/collections/my/", self.lingq.gets[0][0])  # tests use ko

    def test_a_missing_key_or_a_refused_one_is_explained(self):
        self.lingq.status = 401
        result = self.courses("-l", "es", expect=2)
        self.assertIn("refused the API key", result.stderr)

        del self.env["LINGQ_API_KEY"]
        result = self.courses("-l", "es", expect=2)
        self.assertIn("LINGQ_API_KEY", result.stderr)

    def test_a_course_can_be_given_to_upload_by_its_title(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course", "test upload course")

        self.assertIn("is number 3005692", result.stdout)
        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "3005692")

    def test_a_title_that_is_part_of_one_course_is_enough(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "venezuela")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "3005710")

    def test_an_exact_title_wins_over_longer_matches(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "quick imports")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "2954961")

    def test_a_title_that_matches_several_courses_lists_them(self):
        self.make_folder(["Uno"])
        self.lingq.courses.append((1, "Quick Notes"))

        result = self.upload(self.folder, "--course", "quick", expect=2)

        self.assertIn("More than one course matches", result.stderr)
        self.assertIn("2954961  Quick Imports", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_title_that_matches_nothing_is_an_error_and_sends_nothing(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course", "nonexistent", expect=2)

        self.assertIn("No es course", result.stderr)
        self.assertIn("courses command", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_number_is_used_without_looking_anything_up(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "4242")

        self.assertFalse([g for g in self.lingq.gets if "/collections/my/" in g[0]])
        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "4242")


if __name__ == "__main__":
    unittest.main()
