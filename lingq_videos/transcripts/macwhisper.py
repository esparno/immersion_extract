"""Running MacWhisper and reading what it saves.

Unlike the other tools, MacWhisper is not run through tools.run, so that its progress
display keeps working and its error messages can be read."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from ..errors import ProRequiredError, WorkflowError
from ..files import is_valid_file
from .subtitles import NO_CLEANUP, Cleanup, Cue, parse_macwhisper_json, parse_srt


MISSING = (
    "MacWhisper's command-line tool 'mw' isn't installed (see \"Set up MacWhisper\" in the README)"
)


def check_installed(modes: Iterable[str]) -> None:
    """Say so at the start of a run if `mw` is missing and the run may need it.

    With "always" every new episode needs it, so the run stops. With a mode that transcribes
    only some episodes it may never be needed, so the run goes on with a note.
    """
    modes = set(modes)
    if shutil.which("mw") or modes <= {"never"}:
        return
    if "always" in modes:
        raise WorkflowError(
            f"{MISSING}, and macwhisper = always needs it. Install it, or use --macwhisper "
            "no_manual or never."
        )
    print(
        f"Note: {MISSING}. Episodes with no captions or transcript of their own will fail.",
        flush=True,
    )


def read_transcript(path: Path, cleanup: Cleanup = NO_CLEANUP) -> list[Cue]:
    """Read saved MacWhisper output, either JSON or SRT."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".srt":
        return parse_srt(text, repair=True, cleanup=cleanup)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WorkflowError("MacWhisper returned invalid JSON") from exc
    return parse_macwhisper_json(data, cleanup)


def run_mw(command: list[str]) -> tuple[int, str]:
    """Run MacWhisper, showing its error messages and also returning them.

    A pseudo-terminal is used so that its progress display keeps working.
    """
    print(f"    $ {' '.join(command[:2])} ...", flush=True)
    reader, writer = os.openpty()
    chunks = []
    try:
        try:
            process = subprocess.Popen(command, stderr=writer)
        finally:
            os.close(writer)
        with process:
            while True:
                try:
                    chunk = os.read(reader, 4096)
                except OSError:  # some systems raise this once the program exits
                    break
                if not chunk:
                    break
                chunks.append(chunk)
                sys.stderr.write(chunk.decode(errors="replace"))
                sys.stderr.flush()
    finally:
        os.close(reader)
    return process.returncode, b"".join(chunks).decode(errors="replace")


def transcribe(mp3: Path, output: Path, model: str | None, language: str) -> None:
    """Run MacWhisper on an MP3, saving in the format given by output's extension.

    Speaker detection is requested only for JSON.
    """
    if not shutil.which("mw"):
        raise WorkflowError(f"{MISSING}, so this episode can't be transcribed")
    tmp = output.with_suffix(f".partial{output.suffix}")
    tmp.unlink(missing_ok=True)
    try:
        returncode, messages = run_mw(
            [
                "mw",
                "transcribe",
                str(mp3),
                *(["--model", model] if model else []),
                "--language",
                language,
                "--speakers" if output.suffix == ".json" else "--no-speakers",
                "--format",
                output.suffix.lstrip("."),
                "--output",
                str(tmp),
                "--overwrite",
            ]
        )
        if returncode:
            wants_json = output.suffix == ".json"
            # mw prints the episode title, which could itself contain "Pro".
            if re.search(r"\bPro\b", messages.replace(mp3.stem, "")):
                raise ProRequiredError(
                    "JSON format is not available in the free version of MacWhisper. "
                    "Set format = srt under [transcription] in config.ini."
                    if wants_json
                    else "MacWhisper says this needs Pro. Choose a free model under [models] "
                    "in config.ini."
                )
            hint = " Without MacWhisper Pro, set format = srt in config.ini." if wants_json else ""
            raise WorkflowError(f"MacWhisper failed ({returncode}).{hint}")
        if not is_valid_file(tmp):
            raise WorkflowError("MacWhisper produced no transcript; check its CLI permissions")
        read_transcript(tmp)  # validate before retaining output
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)
