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
        self.env["SHELL"] = "/usr/bin/fish"  # tab completion is only added for zsh and bash
        for name in ("XDG_DATA_HOME", "BASH_COMPLETION_USER_DIR"):
            self.env.pop(name, None)  # keep bash's completion folder inside the temporary home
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

        self.assertEqual(
            self.link.resolve(), (self.script_dir / "run_immersion_extract.sh").resolve()
        )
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
        cli = self.script_dir / "immersion_extract" / "commands" / "command_line.py"
        source = cli.read_text(encoding="utf-8")
        self.assertIn("audio only, no video download", source)
        cli.write_text(source.replace("audio only, no video download", "EDITED TEXT"))

        result = self.run_launcher(self.link, "--help")

        self.assertIn("EDITED TEXT", result.stdout)

    def test_the_launcher_is_made_executable(self):
        # Downloading the project as a zip file loses this setting.
        launcher = self.script_dir / "run_immersion_extract.sh"
        launcher.chmod(0o644)

        self.install()

        self.assertTrue(os.access(launcher, os.X_OK))

    def test_reinstalling_updates_the_link_to_a_moved_project(self):
        self.install()
        moved = self.root / "moved"
        shutil.copytree(self.script_dir, moved)

        result = self.install(project=moved)

        self.assertIn("Updated", result.stdout)
        self.assertEqual(self.link.resolve(), (moved / "run_immersion_extract.sh").resolve())

    def test_a_link_made_before_the_launcher_was_renamed_is_replaced_and_can_be_removed(self):
        self.bin.mkdir()
        old = self.script_dir / "run_lingq_videos.sh"
        old.write_text("#!/bin/sh\n")  # what an earlier version's command pointed at
        self.link.symlink_to(old)

        self.install()

        self.assertEqual(
            self.link.resolve(), (self.script_dir / "run_immersion_extract.sh").resolve()
        )
        self.link.unlink()
        self.link.symlink_to(old)
        self.install("--uninstall")
        self.assertFalse(self.link.is_symlink())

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

    def test_tab_completion_is_linked_into_the_folder_given(self):
        folder = self.root / "completions"

        result = self.install("--zsh-completions-dir", str(folder))

        link = folder / f"_{COMMAND}"
        self.assertEqual(link.resolve(), (self.script_dir / "completions" / link.name).resolve())
        self.assertIn("Installed zsh tab completion", result.stdout)
        self.assertIn("Open a new terminal window", result.stdout)
        self.assertIn(f"fpath=({folder} $fpath)", result.stdout)  # a folder zsh may not read

    def test_zsh_users_with_oh_my_zsh_get_it_in_its_custom_completions(self):
        (self.home / ".oh-my-zsh").mkdir()
        self.env["SHELL"] = "/bin/zsh"

        result = self.install()

        link = self.home / ".oh-my-zsh" / "custom" / "completions" / f"_{COMMAND}"
        self.assertTrue(link.is_symlink())
        self.assertNotIn("fpath", result.stdout)  # oh-my-zsh already reads that folder

    def test_other_zsh_users_get_it_in_their_own_folder_and_are_told_about_fpath(self):
        self.env["SHELL"] = "/bin/zsh"

        result = self.install()

        folder = self.home / ".zsh" / "completions"
        self.assertTrue((folder / f"_{COMMAND}").is_symlink())
        self.assertIn(f"fpath=({folder} $fpath)", result.stdout)

    def test_other_shells_get_no_tab_completion_unless_asked(self):
        result = self.install()

        self.assertNotIn("tab completion", result.stdout)
        self.assertFalse((self.home / ".zsh").exists())
        self.assertFalse((self.home / ".local" / "share").exists())

    def test_zsh_users_do_not_get_the_bash_completion_and_bash_users_do_not_get_the_zsh_one(self):
        self.env["SHELL"] = "/bin/zsh"
        zsh = self.install()
        self.env["SHELL"] = "/bin/bash"
        bash = self.install()

        self.assertNotIn("bash tab completion", zsh.stdout)
        self.assertNotIn("zsh tab completion", bash.stdout)
        self.assertTrue((self.home / ".zsh" / "completions" / f"_{COMMAND}").is_symlink())
        self.assertTrue(self.bash_link().is_symlink())

    def bash_link(self):
        return self.home / ".local" / "share" / "bash-completion" / "completions" / COMMAND

    def test_bash_users_get_it_where_the_bash_completion_package_looks(self):
        self.env["SHELL"] = "/bin/bash"

        result = self.install()

        link = self.bash_link()
        self.assertEqual(
            link.resolve(), (self.script_dir / "completions" / f"{COMMAND}.bash").resolve()
        )
        self.assertIn("Installed bash tab completion", result.stdout)
        self.assertIn("bash-completion", result.stdout)
        self.assertIn(f'source "{link}"', result.stdout)  # for bash without the package

    def test_bash_completion_follows_the_standard_folder_settings(self):
        self.env["SHELL"] = "/bin/bash"
        self.env["XDG_DATA_HOME"] = str(self.root / "xdg")
        self.install()
        self.env["BASH_COMPLETION_USER_DIR"] = str(self.root / "user")
        self.install()

        self.assertTrue(
            (self.root / "xdg" / "bash-completion" / "completions" / COMMAND).is_symlink()
        )
        self.assertTrue((self.root / "user" / "completions" / COMMAND).is_symlink())

    def test_bash_completion_can_be_put_in_a_folder_given(self):
        folder = self.root / "bash-completions"

        self.install("--bash-completions-dir", str(folder))

        self.assertTrue((folder / COMMAND).resolve().is_file())

    def test_the_installed_bash_completion_loads(self):
        folder = self.root / "bash-completions"
        self.install("--bash-completions-dir", str(folder))

        result = subprocess.run(
            ["bash", "-c", f'source "{folder / COMMAND}" && complete -p {COMMAND}'],
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-F _immersion_extract", result.stdout)

    def test_an_existing_bash_completion_file_it_did_not_make_is_left_alone(self):
        folder = self.root / "bash-completions"
        folder.mkdir()
        (folder / COMMAND).write_text("my own completion")

        result = self.install("--bash-completions-dir", str(folder))

        self.assertEqual((folder / COMMAND).read_text(), "my own completion")
        self.assertIn("bash tab completion was not installed", result.stderr)
        self.assertNotIn("Open a new terminal", result.stdout)
        self.assertTrue(self.link.is_symlink())

    def test_uninstall_removes_the_bash_completion_link_it_made_and_nothing_else(self):
        folder = self.root / "bash-completions"
        self.install("--bash-completions-dir", str(folder))
        (folder / "other").write_text("unrelated")

        result = self.install("--bash-completions-dir", str(folder), "--uninstall")

        self.assertFalse((folder / COMMAND).exists())
        self.assertTrue((folder / "other").exists())
        self.assertIn("Removed", result.stdout)

    def test_an_existing_completion_file_it_did_not_make_is_left_alone(self):
        folder = self.root / "completions"
        folder.mkdir()
        (folder / f"_{COMMAND}").write_text("my own completion")

        result = self.install("--zsh-completions-dir", str(folder))

        self.assertEqual((folder / f"_{COMMAND}").read_text(), "my own completion")
        self.assertIn("tab completion was not installed", result.stderr)
        self.assertTrue(self.link.is_symlink())  # the command itself is still installed

    def test_installing_again_keeps_one_working_completion_link(self):
        folder = self.root / "completions"
        self.install("--zsh-completions-dir", str(folder))

        self.install("--zsh-completions-dir", str(folder))

        self.assertTrue((folder / f"_{COMMAND}").resolve().is_file())

    def test_uninstall_removes_the_completion_link_it_made_and_nothing_else(self):
        folder = self.root / "completions"
        self.install("--zsh-completions-dir", str(folder))
        (folder / "_other").write_text("unrelated")

        result = self.install("--zsh-completions-dir", str(folder), "--uninstall")

        self.assertFalse((folder / f"_{COMMAND}").exists())
        self.assertTrue((folder / "_other").exists())
        self.assertIn("Removed", result.stdout)

    def test_uninstall_leaves_a_completion_file_it_did_not_make(self):
        folder = self.root / "completions"
        folder.mkdir()
        (folder / f"_{COMMAND}").write_text("my own completion")

        self.install("--zsh-completions-dir", str(folder), "--uninstall")

        self.assertEqual((folder / f"_{COMMAND}").read_text(), "my own completion")

    def test_explains_how_to_fix_the_path_when_needed(self):
        missing = self.install()
        found = self.install(on_path=True)

        self.assertIn("isn't on your PATH", missing.stdout)
        self.assertIn(f'export PATH="{self.bin}:$PATH"', missing.stdout)
        self.assertNotIn("isn't on your PATH", found.stdout)
        self.assertIn(f"Try it: {COMMAND} --help", found.stdout)

    def test_unknown_options_and_missing_values_are_reported(self):
        for args, message in (
            (["--frobnicate"], "Unknown option"),
            (["--dir"], "needs a folder"),
            (["--zsh-completions-dir"], "needs a folder"),
            (["--bash-completions-dir"], "needs a folder"),
        ):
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
