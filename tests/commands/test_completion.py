"""Tests for the zsh tab completion file, which has to list what the program really accepts."""

import functools
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

from immersion_extract.commands import split_cli, upload_cli, command_line

COMPLETION = ROOT / "completions" / "_immersion-extract"
BASH_COMPLETION = ROOT / "completions" / "immersion-extract.bash"


@functools.cache
def text_of(path):
    """A file's text, read once."""
    return path.read_text(encoding="utf-8")


@functools.cache
def sections():
    """The zsh completion file's functions by name, each as its text."""
    text = text_of(COMPLETION)
    starts = [(m.group(1), m.start()) for m in re.finditer(r"^(_[\w-]+)\(\) \{", text, re.M)]
    ends = [start for _, start in starts[1:]] + [len(text)]
    return {name: text[start:end] for (name, start), end in zip(starts, ends, strict=True)}


def whole_option(option):
    """A pattern for an option name that is not part of a longer one (-b in --batch-name)."""
    return rf"(?<![\w-]){re.escape(option)}(?![\w-])"


def options_of(parser):
    """Every option string a parser accepts, such as --layout and -n."""
    return {name for name in parser._option_string_actions if name.startswith("-")}


class CompletionFileTests(unittest.TestCase):
    PARSERS = {
        "_immersion-extract": command_line.build_parser,
        "_immersion-extract-split": split_cli.build_split_parser,
        "_immersion-extract-upload": upload_cli.build_upload_parser,
        "_immersion-extract-courses": upload_cli.build_courses_parser,
    }

    def test_every_option_of_each_command_is_offered(self):
        for function, build in self.PARSERS.items():
            for option in sorted(options_of(build())):
                with self.subTest(function=function, option=option):
                    self.assertRegex(sections()[function], whole_option(option))

    def test_no_option_is_offered_that_the_command_does_not_have(self):
        for function, build in self.PARSERS.items():
            offered = set(re.findall(r"(?<![\w-])(--?[a-z][\w-]*)", sections()[function]))
            with self.subTest(function=function):
                self.assertFalse(
                    offered - options_of(build()) - {"-S"}, offered - options_of(build())
                )

    def test_fixed_choices_are_all_listed_on_their_option(self):
        for action in command_line.build_parser()._actions:
            if not action.choices or not action.option_strings:
                continue
            option = max(action.option_strings, key=len)
            # The line that defines the option (it takes a value), not one that excludes it.
            (line,) = [
                x
                for x in sections()["_immersion-extract"].splitlines()
                if re.search(whole_option(option) + r"[=+,]", x)
            ]
            with self.subTest(option=option):
                for choice in action.choices:
                    self.assertIn(choice, line)

    def test_the_commands_are_offered_as_the_first_word(self):
        main = sections()["_immersion-extract"]

        for command in ("split", "upload", "courses"):
            self.assertIn(f"{command}\\:", main)

    @unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
    def test_the_file_is_valid_zsh(self):
        result = subprocess.run(["zsh", "-n", str(COMPLETION)], capture_output=True, text=True)

        self.assertEqual((result.returncode, result.stderr), (0, ""))


def bash_variable(name):
    """The words in one of the bash completion file's lists, such as the options of a command."""
    match = re.search(rf'^{name}="([^"]*)"', text_of(BASH_COMPLETION), re.M)
    assert match, name
    return set(match.group(1).split())


def values_of(parser):
    """The options of a parser that take a value."""
    return {
        option
        for action in parser._actions
        if action.option_strings and action.nargs != 0
        for option in action.option_strings
    }


class BashCompletionFileTests(unittest.TestCase):
    PARSERS = {
        "main": command_line.build_parser,
        "split": split_cli.build_split_parser,
        "upload": upload_cli.build_upload_parser,
        "courses": upload_cli.build_courses_parser,
    }

    def test_each_commands_options_are_exactly_the_ones_the_program_has(self):
        for mode, build in self.PARSERS.items():
            with self.subTest(mode=mode):
                self.assertEqual(
                    bash_variable(f"_immersion_extract_{mode}_options"), options_of(build())
                )

    def test_the_options_that_take_a_value_are_exactly_the_ones_the_program_has(self):
        for mode, build in self.PARSERS.items():
            with self.subTest(mode=mode):
                self.assertEqual(
                    bash_variable(f"_immersion_extract_{mode}_valued"), values_of(build())
                )

    def test_fixed_choices_are_all_listed_on_their_option(self):
        text = text_of(BASH_COMPLETION)
        for action in command_line.build_parser()._actions:
            if not action.choices or not action.option_strings:
                continue
            option = max(action.option_strings, key=len)
            (line,) = [
                x for x in text.splitlines() if re.search(whole_option(option) + r"\s*[|)]", x)
            ]
            with self.subTest(option=option):
                for choice in action.choices:
                    self.assertIn(choice, line)

    def test_the_language_suggestions_are_the_same_as_in_the_zsh_file(self):
        zsh = re.search(r"local -a codes=\(([^)]*)\)", text_of(COMPLETION))
        bash = re.search(
            r'-l \| --language\) COMPREPLY=.*?-W "([^"]*)"',
            text_of(BASH_COMPLETION),
        )

        self.assertEqual(zsh.group(1).split(), bash.group(1).split())

    def test_the_commands_are_offered_as_the_first_word(self):
        text = text_of(BASH_COMPLETION)

        self.assertIn('-W "split upload courses"', text)


@unittest.skipUnless(shutil.which("bash"), "bash is not installed")
class BashCompletionBehaviorTests(unittest.TestCase):
    """Run the completion function the way bash does, with the words bash would give it."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        (self.folder / "My Folder").mkdir()
        (self.folder / "other").mkdir()
        (self.folder / "urls.txt").write_text("")

    def complete(self, *words):
        """What Tab offers after these words; the last is what is being typed (maybe empty)."""
        quoted = " ".join(shlex.quote(word) for word in ("immersion-extract", *words))
        script = (
            f"source {shlex.quote(str(BASH_COMPLETION))}\n"
            f"COMP_WORDS=({quoted})\nCOMP_CWORD={len(words)}\n"
            '_immersion_extract\nfor reply in "${COMPREPLY[@]}"; do echo "$reply"; done\n'
        )
        result = subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, cwd=self.folder
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_the_commands_complete_as_the_first_word(self):
        self.assertEqual(self.complete("up"), ["upload"])
        self.assertEqual(self.complete("cour"), ["courses"])

    def test_options_complete(self):
        self.assertEqual(self.complete("--lay"), ["--layout"])
        self.assertEqual(self.complete("--up"), ["--upload", "--upload-all"])
        self.assertEqual(self.complete("upload", "--dr"), ["--dry-run"])
        self.assertEqual(self.complete("courses", "--lang"), ["--language"])

    def test_options_still_complete_after_a_url_file(self):
        self.assertEqual(self.complete("urls.txt", "--fo"), ["--force"])

    def test_the_options_of_one_command_are_not_offered_for_another(self):
        self.assertNotIn("--dry-run", self.complete("--"))
        self.assertNotIn("--layout", self.complete("upload", "--"))
        self.assertEqual(sorted(self.complete("courses", "--")), ["--help", "--language"])

    def test_fixed_choices_complete_after_their_option(self):
        self.assertEqual(self.complete("--layout", ""), ["bulk", "episode"])
        self.assertEqual(self.complete("--layout", "ep"), ["episode"])
        self.assertIn("no_manual", self.complete("--macwhisper", ""))
        self.assertEqual(self.complete("-b", "ch"), ["chrome"])
        self.assertEqual(self.complete("courses", "-l", "pt"), ["pt", "pt-BR"])

    def test_a_value_joined_with_an_equals_sign_completes_in_older_and_newer_bash(self):
        self.assertEqual(self.complete("--layout=ep"), ["episode"])  # one word, as in bash 3
        self.assertEqual(self.complete("--layout", "=", "ep"), ["episode"])  # split, as in bash 4+
        self.assertEqual(self.complete("--layout", "="), ["bulk", "episode"])

    def test_the_upload_command_offers_folders_and_the_main_command_files(self):
        self.assertEqual(self.complete("upload", "My"), ["My Folder"])
        self.assertEqual(sorted(self.complete("upload", "")), ["My Folder", "other"])
        self.assertEqual(self.complete("--output-dir", "ot"), ["other"])
        self.assertEqual(self.complete("urls"), ["urls.txt"])

    def test_nothing_is_offered_where_a_value_is_free_text(self):
        self.assertEqual(self.complete("--course-id", ""), [])
        self.assertEqual(self.complete("--playlist", ""), [])
        self.assertEqual(self.complete("courses", ""), [])


if __name__ == "__main__":
    unittest.main()
