"""Tests for choosing the output folder."""

import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, SCRIPT, FakeToolsTestCase

import lingq_videos as lingq


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "config.ini"

    def load(self, content):
        self.config.write_text(content, encoding="utf-8")
        return lingq.load_output_dir(self.config)

    def test_default_folder_without_a_config_file(self):
        self.assertEqual(lingq.load_output_dir(self.config), Path("~/Lingq_Videos"))

    def test_folder_is_read_from_the_config_file(self):
        cases = {
            "~/Study/My Lessons": Path.home() / "Study/My Lessons",
            '"~/100% Korean"': Path.home() / "100% Korean",
            "lessons": self.config.parent / "lessons",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(self.load(f"[output]\ndirectory = {value}\n"), expected)

    def test_mistakes_are_reported_instead_of_ignored(self):
        for content in (
            "directory = ~/x\n",
            "[output]\ndirectry = ~/x\n",
            "[output]\ndirectory =\n",
        ):
            with self.subTest(content=content), self.assertRaises(lingq.WorkflowError):
                self.load(content)

    def test_example_file_is_valid(self):
        shutil.copyfile(ROOT / "config.example.ini", self.config)

        self.assertEqual(lingq.load_output_dir(self.config), Path.home() / "Lingq_Videos")


class OutputFolderTests(FakeToolsTestCase):
    def test_config_file_sets_the_folder_and_the_option_overrides_it(self):
        script = self.root / "lingq_videos.py"
        shutil.copyfile(SCRIPT, script)
        configured = self.root / "From Config"
        (self.root / "config.ini").write_text(f"[output]\ndirectory = {configured}\n")
        urls = self.write_urls("both")

        self.run_script(urls, script=script, pass_output_dir=False)
        self.assertEqual(len(list(configured.glob("*__abcboth"))), 1)
        self.assertFalse(self.out.exists())

        self.run_script(urls, script=script)
        self.assertEqual(len(list(self.out.glob("*__abcboth"))), 1)


if __name__ == "__main__":
    unittest.main()
