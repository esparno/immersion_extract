"""Tests for run_immersion_extract.sh, the launcher script."""

import shutil
import subprocess
import unittest

from helpers import ROOT, FakeToolsTestCase

SHELLS = ("bash", "sh", "zsh")


class LauncherTests(FakeToolsTestCase):
    @property
    def launcher(self):
        return self.script_dir / "run_immersion_extract.sh"

    def test_works_from_any_folder_in_common_shells(self):
        for shell in SHELLS:
            if not shutil.which(shell):
                continue
            with self.subTest(shell=shell):
                result = subprocess.run(
                    [shell, str(ROOT / "run_immersion_extract.sh"), "--help"],
                    capture_output=True,
                    text=True,
                    cwd=self.root,  # not the project folder
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage: run_immersion_extract.sh", result.stdout)

    def test_passes_the_exit_status_through(self):
        result = self.run_launcher(self.launcher, self.root / "nope.txt", expect=2)

        self.assertIn("not found", result.stderr)

    def test_runs_when_the_folder_name_starts_with_a_dash(self):
        project = self.root / "-project"
        shutil.copytree(self.script_dir, project)

        result = self.run_launcher(project / "run_immersion_extract.sh", "--help")

        self.assertIn("usage:", result.stdout)

    def test_folder_setting_and_the_option_that_overrides_it_work_through_the_launcher(self):
        configured = self.root / "From Config"
        self.write_config(output={"directory": configured})
        urls = self.write_urls("both")

        self.run_launcher(self.launcher, urls)
        self.assertEqual(len(list(configured.glob("*__both"))), 1)
        self.assertFalse(self.out.exists())

        self.run_launcher(self.launcher, urls, "--output-dir", self.out)
        self.assertEqual(len(list(self.out.glob("*__both"))), 1)

    def test_finds_the_project_when_run_through_a_symbolic_link(self):
        configured = self.root / "From Config"
        self.write_config(output={"directory": configured})
        urls = self.write_urls("both")
        links = self.root / "elsewhere"
        links.mkdir()
        absolute = links / "absolute.sh"
        absolute.symlink_to(self.launcher)
        relative = links / "relative.sh"
        relative.symlink_to("../script/run_immersion_extract.sh")
        chained = links / "chained.sh"
        chained.symlink_to("relative.sh")

        for link in (absolute, relative, chained):
            with self.subTest(link=link.name):
                shutil.rmtree(configured, ignore_errors=True)

                self.run_launcher(link, urls)

                # Found the project's config.ini, not one next to the link.
                self.assertEqual(len(list(configured.glob("*__both"))), 1)


if __name__ == "__main__":
    unittest.main()
