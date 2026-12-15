"""Tests for install.sh, which adds the terminal command."""

import os
import shutil
import subprocess
import unittest

from helpers import FakeToolsTestCase

COMMAND = "immersion-extract"


class InstallTests(FakeToolsTestCase):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env["HOME"] = str(self.home)  # never touch the real ~/.local/bin
        self.bin = self.root / "commands"
        self.link = self.bin / COMMAND

    def install(self, *args, project=None, expect=0, on_path=False, use_default_dir=False):
        """Run install.sh from a project folder, putting the command in a temporary folder."""
        project = project or self.script_dir
        env = dict(self.env)
        if on_path:
            env["PATH"] = f"{self.bin}{os.pathsep}{env['PATH']}"
        dir_args = [] if use_default_dir else ["--dir", str(self.bin)]
        result = subprocess.run(
            ["bash", str(project / "install.sh"), *dir_args, *args],
            capture_output=True,
            text=True,
            cwd=self.root,
            env=env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        return result

    def test_installs_a_command_that_runs_the_program_under_its_own_name(self):
        self.install()

        self.assertEqual(self.link.resolve(), (self.script_dir / "run_lingq_videos.sh").resolve())
        result = self.run_launcher(self.link, "--help")
        self.assertIn(f"usage: {COMMAND}", result.stdout)

    def test_default_folder(self):
        self.install(use_default_dir=True)

        self.assertTrue((self.home / ".local" / "bin" / COMMAND).is_symlink())

    def test_the_name_cannot_be_changed(self):
        result = self.install("--name", "something-else", expect=2)

        self.assertIn("Unknown option", result.stderr)
        self.assertFalse(self.bin.exists())

    def test_changes_to_the_code_apply_without_reinstalling(self):
        self.install()
        cli = self.script_dir / "lingq_videos" / "cli.py"
        source = cli.read_text(encoding="utf-8")
        self.assertIn("audio only, no video download", source)
        cli.write_text(source.replace("audio only, no video download", "EDITED TEXT"))

        result = self.run_launcher(self.link, "--help")

        self.assertIn("EDITED TEXT", result.stdout)

    def test_the_launcher_is_made_executable(self):
        # Downloading the project as a zip file loses this setting.
        launcher = self.script_dir / "run_lingq_videos.sh"
        launcher.chmod(0o644)

        self.install()

        self.assertTrue(os.access(launcher, os.X_OK))

    def test_reinstalling_updates_the_link_to_a_moved_project(self):
        self.install()
        moved = self.root / "moved"
        shutil.copytree(self.script_dir, moved)

        result = self.install(project=moved)

        self.assertIn("Updated", result.stdout)
        self.assertEqual(self.link.resolve(), (moved / "run_lingq_videos.sh").resolve())

    def test_never_overwrites_something_it_did_not_make(self):
        self.bin.mkdir()
        for make in (
            lambda: self.link.write_text("my own script"),
            lambda: self.link.symlink_to("/bin/ls"),
        ):
            with self.subTest(kind=make):
                self.link.unlink(missing_ok=True)
                make()
                before = (self.link.is_symlink(), os.path.realpath(self.link))

                result = self.install(expect=1)

                self.assertIn("already exists", result.stderr)
                self.assertEqual((self.link.is_symlink(), os.path.realpath(self.link)), before)

    def test_uninstall_removes_only_its_own_command(self):
        self.install()
        (self.bin / "keep-me").write_text("unrelated")

        self.install("--uninstall")

        self.assertFalse(self.link.exists())
        self.assertTrue((self.bin / "keep-me").exists())
        self.assertIn("Nothing to remove", self.install("--uninstall").stdout)

    def test_uninstall_leaves_a_command_it_did_not_make(self):
        self.bin.mkdir()
        self.link.write_text("my own script")

        self.install("--uninstall", expect=1)

        self.assertEqual(self.link.read_text(), "my own script")

    def test_explains_how_to_fix_the_path_when_needed(self):
        missing = self.install()
        found = self.install(on_path=True)

        self.assertIn("isn't on your PATH", missing.stdout)
        self.assertIn(f'export PATH="{self.bin}:$PATH"', missing.stdout)
        self.assertNotIn("isn't on your PATH", found.stdout)
        self.assertIn(f"Try it: {COMMAND} --help", found.stdout)

    def test_unknown_options_and_missing_values_are_reported(self):
        for args, message in ((["--frobnicate"], "Unknown option"), (["--dir"], "needs a folder")):
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(self.script_dir / "install.sh"), *args],
                    capture_output=True,
                    text=True,
                    env=self.env,
                )

                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
