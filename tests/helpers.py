"""Shared setup for the test suite."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "lingq_videos"
FAKE_TOOL = Path(__file__).with_name("fake_tool.py")

# Make lingq_videos importable however the tests are launched.
sys.path.insert(0, str(ROOT))


class FakeToolsTestCase(unittest.TestCase):
    """Runs the real script in a temporary directory with fake external tools."""

    def setUp(self):
        """Create a temporary directory and put the fake tools first on PATH."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "Lingq_Videos"
        self.log = self.root / "tools.log"

        # A private copy of the program, so a real config.ini can't affect tests.
        self.script_dir = self.root / "script"
        self.script_dir.mkdir()
        shutil.copytree(
            PACKAGE, self.script_dir / "lingq_videos", ignore=shutil.ignore_patterns("__pycache__")
        )
        for name in ("run_lingq_videos.sh", "install.sh"):
            shutil.copy2(ROOT / name, self.script_dir)
        self.command = [sys.executable, "-m", "lingq_videos"]

        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "stub"
        stub.write_text(FAKE_TOOL.read_text(encoding="utf-8"), encoding="utf-8")
        stub.chmod(0o755)
        for tool in ("yt-dlp", "ffmpeg", "ffprobe", "mw"):
            (bin_dir / tool).symlink_to(stub)

        self.env = os.environ.copy()
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env.get("PATH", "")
        self.env["FAKE_TOOL_LOG"] = str(self.log)

    def run_script(self, *args, expect=0, pass_output_dir=True):
        """Run the script, assert its exit code and return the completed process."""
        output_args = ["--output-dir", str(self.out)] if pass_output_dir else []
        result = subprocess.run(
            [*self.command, *output_args, *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        return result

    def run_launcher(self, launcher, *args, expect=0):
        """Run a launcher script from outside the project folder; return the process."""
        result = subprocess.run(
            [str(launcher), *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.root,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        return result

    def write_config(self, **sections):
        """Write config.ini beside the script; each keyword is a section of settings."""
        lines = []
        for section, values in sections.items():
            lines.append(f"[{section}]")
            lines += [f"{key} = {value}" for key, value in values.items()]
        (self.script_dir / "config.ini").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_urls(self, *video_ids):
        """Write a URL-list file and return its path."""
        path = self.root / "urls.txt"
        path.write_text(
            "".join(f"https://youtube.com/watch?v={video_id}\n" for video_id in video_ids)
        )
        return path

    def calls(self, tool=None, flag=None):
        """Logged tool calls, optionally filtered by tool name and/or argument."""
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [
            call
            for call in calls
            if (tool is None or call[0] == tool) and (flag is None or flag in call)
        ]

    def read_json(self, path):
        """Load a JSON file written by the script."""
        return json.loads(path.read_text(encoding="utf-8"))
