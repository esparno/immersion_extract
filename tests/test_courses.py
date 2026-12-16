"""Tests for the courses command, which lists your LingQ courses with their numbers."""

import unittest

from fake_lingq import KEY, UploadTestCase


class CoursesTests(UploadTestCase):
    def courses(self, *args, expect=0):
        return self.command_line("courses", *args, expect=expect)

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

    def test_one_course_is_counted_in_the_singular(self):
        result = self.courses("venezuela", "-l", "es")

        self.assertIn("1 es course found.", result.stdout)

    def test_nothing_found_is_said_plainly(self):
        result = self.courses("zzz", "-l", "es")

        self.assertEqual(result.stdout.strip(), "No es courses found.")

    def test_the_language_comes_from_config_ini_when_not_given(self):
        self.courses()

        self.assertIn("/api/v3/ko/collections/my/", self.lingq.gets[0][0])  # tests use ko

    def test_a_regional_language_is_asked_for_as_its_base_language(self):
        self.courses("--language", "pt-BR")

        self.assertIn("/api/v3/pt/collections/my/", self.lingq.gets[0][0])

    def test_a_missing_key_or_a_refused_one_is_explained(self):
        self.lingq.status = 401
        result = self.courses("-l", "es", expect=2)
        self.assertIn("refused the API key", result.stderr)

        del self.env["LINGQ_API_KEY"]
        result = self.courses("-l", "es", expect=2)
        self.assertIn("LINGQ_API_KEY", result.stderr)


if __name__ == "__main__":
    unittest.main()
