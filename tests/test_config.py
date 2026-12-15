"""Tests for config.ini."""

import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, FakeToolsTestCase

import lingq_videos as lingq


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "config.ini"

    def load(self, content):
        self.config.write_text(content, encoding="utf-8")
        return lingq.load_settings(self.config)

    def test_defaults_without_a_config_file(self):
        settings = lingq.load_settings(self.config)

        self.assertEqual(settings.output_dir, Path.home() / "Lingq_Videos")
        self.assertEqual(settings.macwhisper, "no_manual")
        self.assertEqual(settings.priority, ("manual", "macwhisper", "auto"))

    def test_output_directory(self):
        cases = {
            "~/Study/My Lessons": Path.home() / "Study/My Lessons",
            '"~/100% Korean"': Path.home() / "100% Korean",
            "lessons": self.config.parent / "lessons",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                settings = self.load(f"[output]\ndirectory = {value}\n")
                self.assertEqual(settings.output_dir, expected)

    def test_transcription_and_priority_settings(self):
        settings = self.load(
            "[transcription]\nmacwhisper = Always\n[import]\npriority = macwhisper, manual\n"
        )

        self.assertEqual(settings.macwhisper, "always")
        self.assertEqual(settings.priority, ("macwhisper", "manual"))

    def test_mistakes_are_reported_instead_of_ignored(self):
        mistakes = (
            "directory = ~/x\n",
            "[output]\ndirectry = ~/x\n",
            "[output]\ndirectory =\n",
            "[outputs]\ndirectory = ~/x\n",
            "[transcription]\nmacwhisper = sometimes\n",
            "[import]\npriority = manual, whisper\n",
            "[import]\npriority = manual, manual\n",
            "[import]\npriority = ,\n",
        )
        for content in mistakes:
            with self.subTest(content=content), self.assertRaises(lingq.WorkflowError):
                self.load(content)

    def test_example_file_is_valid_and_matches_the_defaults(self):
        defaults = lingq.load_settings(self.config)
        shutil.copyfile(ROOT / "config.example.ini", self.config)

        self.assertEqual(lingq.load_settings(self.config), defaults)


class OutputFolderTests(FakeToolsTestCase):
    def test_config_file_sets_the_folder_and_the_option_overrides_it(self):
        configured = self.root / "From Config"
        self.write_config(output={"directory": configured})
        urls = self.write_urls("both")

        self.run_script(urls, pass_output_dir=False)
        self.assertEqual(len(list(configured.glob("*__abcboth"))), 1)
        self.assertFalse(self.out.exists())

        self.run_script(urls)
        self.assertEqual(len(list(self.out.glob("*__abcboth"))), 1)


if __name__ == "__main__":
    unittest.main()
