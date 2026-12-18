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
PACKAGE = ROOT / "immersion_extract"
FAKE_TOOL = Path(__file__).with_name("fake_tool.py")

# Make immersion_extract importable however the tests are launched.
sys.path.insert(0, str(ROOT))

# Keep every test away from the real LingQ: no real API key, and an address nothing listens at.
# Tests that talk to the local stand-in (fake_lingq.py) replace both for themselves.
os.environ.pop("LINGQ_API_KEY", None)
os.environ["LINGQ_API_BASE"] = "http://127.0.0.1:9"
os.environ["APPLE_PODCASTS_API"] = "http://127.0.0.1:9"  # nor the real Apple


# The language settings every test run starts from: the cleanup lists that config.example.ini
# suggests, and Korean as the language, since the program has no built-in language.
BASELINE_LANGUAGES = """
[languages]
remove_markers =
    [music]
    [applause]
    [laughter]
    (music)
    ♪
    ♫
speaker_labels = speaker
no_space_languages = ja, zh, th

[languages.es]
remove_markers =
    [música]
    [aplausos]
    [risas]
    (música)
speaker_labels = hablante, locutor, locutora

[languages.ko]
max_chars = 90
remove_markers =
    [음악]
    [박수]
    [웃음]
speaker_labels = 화자
"""


def profile_for(code):
    """The language profile for a code, with the baseline settings above."""
    from immersion_extract.config_ini import load_settings
    from immersion_extract.transcripts.languages import resolve_profile

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.ini"
        path.write_text(BASELINE_LANGUAGES, encoding="utf-8")
        return resolve_profile(code, load_settings(path).languages)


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
            PACKAGE,
            self.script_dir / "immersion_extract",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for name in ("run_immersion_extract.sh", "install.sh"):
            shutil.copy2(ROOT / name, self.script_dir)
        shutil.copytree(ROOT / "completions", self.script_dir / "completions")
        self.command = [sys.executable, "-m", "immersion_extract"]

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
        self.write_config()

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
        sections = {**sections, "output": {"language": "ko", **sections.get("output", {})}}
        lines = []
        for section, values in sections.items():
            lines.append(f"[{section.replace('__', '.')}]")
            lines += [f"{key} = {value}" for key, value in values.items()]
        text = "\n".join(lines) + "\n"
        if not any(name.startswith("languages") for name in sections):
            text += BASELINE_LANGUAGES  # use languages__es={...} to set a language's own section
        (self.script_dir / "config.ini").write_text(text, encoding="utf-8")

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
