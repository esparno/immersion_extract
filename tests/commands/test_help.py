"""Tests for the help messages: that they tell the truth and stay in step with the options."""

import os
import shlex
import unittest
from unittest import mock

from helpers import ROOT

from immersion_extract.commands import command_line, split_cli, upload_cli

PROG = "immersion-extract"


def examples_in(help_text):
    """The example commands in a help message's footer, without the program name."""
    footer = help_text.split("examples:", 1)[1]
    lines = [x.strip() for x in footer.splitlines() if x.strip().startswith(PROG)]
    return [shlex.split(line)[1:] for line in lines]


class HelpTests(unittest.TestCase):
    def setUp(self):
        patched = mock.patch.dict(os.environ, {"IMMERSION_EXTRACT_COMMAND": PROG})
        patched.start()
        self.addCleanup(patched.stop)
        self.parsers = {
            "main": command_line.build_parser(),
            "split": split_cli.build_split_parser(),
            "upload": upload_cli.build_upload_parser(),
            "courses": upload_cli.build_courses_parser(),
        }

    def test_the_usage_shows_every_way_to_run_the_program(self):
        usage = self.parsers["main"].format_usage()

        for form in (
            f"{PROG} [options] [URL_FILE]",
            f"{PROG} --playlist PLAYLIST_URL [options]",
            f"{PROG} split FOLDER [options]",
            f"{PROG} upload FOLDER [options]",
            f"{PROG} courses [TEXT] [options]",
        ):
            self.assertIn(form, usage)

    def test_the_two_commands_are_described_in_the_main_help(self):
        text = self.parsers["main"].format_help()

        self.assertIn(f"{PROG} split FOLDER", text)
        self.assertIn(f"{PROG} upload FOLDER", text)
        self.assertIn(f"{PROG} courses [TEXT]", text)
        self.assertIn("--help after any of them", text)

    def test_the_main_help_says_where_defaults_and_the_api_key_come_from(self):
        text = self.parsers["main"].format_help()

        for words in ("config.ini", "config.example.ini", "LINGQ_API_KEY", "api_key"):
            self.assertIn(words, text)

    def test_every_option_has_help_text(self):
        for name, parser in self.parsers.items():
            for action in parser._actions:
                with self.subTest(command=name, option=action.option_strings or action.dest):
                    self.assertTrue(action.help, "an option without help text")

    def test_every_option_of_the_main_command_is_in_a_titled_group(self):
        groups = {
            g.title: [a.dest for a in g._group_actions] for g in self.parsers["main"]._action_groups
        }

        self.assertEqual(groups["options"], ["help"])  # only -h is left outside a group
        self.assertEqual(groups["positional arguments"], [])
        self.assertEqual(
            [title for title in groups if title not in ("options", "positional arguments")],
            [
                "what to process",
                "language and transcription",
                "where the files go",
                "YouTube access",
                "split long episodes",
                "upload to LingQ (needs a LingQ API key)",
            ],
        )

    def test_every_example_is_a_command_the_program_accepts(self):
        for name, parser in self.parsers.items():
            for tokens in examples_in(parser.format_help()):
                with self.subTest(command=name, example=" ".join(tokens)):
                    if tokens[0] == "split":
                        self.parsers["split"].parse_args(tokens[1:])
                    elif tokens[0] == "upload":
                        self.parsers["upload"].parse_args(tokens[1:])
                    elif tokens[0] == "courses":
                        self.parsers["courses"].parse_args(tokens[1:])
                    else:
                        self.parsers["main"].parse_args(tokens)

    def test_each_help_has_examples(self):
        for name, parser in self.parsers.items():
            with self.subTest(command=name):
                self.assertTrue(examples_in(parser.format_help()))

    def test_the_commands_use_the_name_the_program_was_started_with(self):
        for name, parser in self.parsers.items():
            with self.subTest(command=name):
                self.assertNotIn("python3 -m", parser.format_help())
        with mock.patch.dict(os.environ, {"IMMERSION_EXTRACT_COMMAND": "other-name"}):
            self.assertIn("other-name upload FOLDER", command_line.build_parser().format_help())
            self.assertIn("usage: other-name split", split_cli.build_split_parser().format_usage())
            self.assertIn(
                "usage: other-name upload", upload_cli.build_upload_parser().format_usage()
            )

    def test_the_upload_help_says_what_it_sends_and_that_running_it_again_is_safe(self):
        text = self.parsers["upload"].format_help()

        self.assertIn("YouTube video", text)
        self.assertIn("safe to run again", text)
        self.assertIn("LINGQ_API_KEY", text)

    def test_the_course_number_options_say_where_to_find_the_number(self):
        for name in ("main", "upload"):
            with self.subTest(command=name):
                text = " ".join(self.parsers[name].format_help().split())  # undo line wrapping
                self.assertIn("the courses command lists them", text)

    def test_the_readme_lists_the_same_options_as_the_main_command(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")

        for action in self.parsers["main"]._actions:
            for option in action.option_strings:
                if option.startswith("--"):
                    with self.subTest(option=option):
                        self.assertIn(option, readme)


if __name__ == "__main__":
    unittest.main()
