"""Producing one episode's MP3 and SRT."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from . import macwhisper, tools, youtube
from .quality import audit
from .errors import ProRequiredError
from .files import (
    REPORT_FILE,
    UNTITLED_VIDEO,
    clean_title,
    is_valid_file,
    save_text_atomic,
    utc_now,
    write_json,
)
from .grouping import count_overlong_cues, group_macwhisper_cues
from .settings import TRANSCRIPT_FORMATS, Options
from .subtitles import Cue, parse_srt, render_srt


class Transcripts:
    """The transcripts found for one episode, and how each source turned out."""

    def __init__(self, duration_ms: int | None, sources: dict[str, Any]) -> None:
        self.duration_ms = duration_ms
        self.sources = sources  # shared with the episode's report
        self.srt: dict[str, str] = {}
        self.failures: list[str] = []

    def add(self, source: str, cues: list[Cue]) -> dict[str, Any]:
        """Check one source's cues and remember its SRT text."""
        srt = render_srt(cues)
        qa = audit(cues, srt, self.duration_ms, auto_captions=(source == "auto"))
        self.srt[source] = srt
        self.sources[source] = {"status": "complete", "qa": qa}
        return qa

    def fail(self, source: str, exc: Exception) -> None:
        """Note a failed source without stopping the others."""
        self.sources[source] = {"status": "failed", "error": str(exc)}
        self.failures.append(f"{source}: {exc}")
        print(f"    FAILED [{source}]: {exc}", file=sys.stderr, flush=True)


def wants_macwhisper(mode: str, captions: set[str]) -> bool:
    """Decide whether to transcribe, given which caption types are usable."""
    if mode == "no_manual":
        return "manual" not in captions
    if mode == "missing_any":
        return not {"manual", "auto"} <= captions
    return mode == "always"


def _new_report(url: str, info: dict[str, Any], stem: str, options: Options) -> dict[str, Any]:
    """Start an episode's report, which is rewritten as the episode progresses."""
    return {
        "video_id": str(info["id"]),
        "title": clean_title(info.get("title"), UNTITLED_VIDEO),
        "url": url,
        "filename_stem": stem,
        "language": options.language,
        "model": options.model or "selected in MacWhisper",
        "macwhisper_setting": options.macwhisper,
        "priority": list(options.priority),
        "sources": {},
        "status": "processing",
        "updated_utc": utc_now(),
    }


def _collect_captions(
    found: Transcripts, url: str, info: dict[str, Any], extras_dir: Path, options: Options
) -> None:
    """Download and check the manual and automatic YouTube captions."""
    for kind in youtube.CAPTION_KINDS:
        code = youtube.select_subtitle(info, options.language, kind)
        saved = extras_dir / f"{kind}.srt"
        if code is None and not is_valid_file(saved):
            found.sources[kind] = {"status": "not_available"}
            continue
        try:
            if code is not None:
                youtube.download_youtube_subtitles(
                    url, code, extras_dir, options.cookies, kind, saved.name
                )
            found.add(kind, parse_srt(saved.read_text(encoding="utf-8-sig")))
        except Exception as exc:
            found.fail(kind, exc)


def _collect_macwhisper(found: Transcripts, mp3: Path, extras_dir: Path, options: Options) -> None:
    """Transcribe with MacWhisper when the settings call for it, or use a saved transcript."""
    wanted = extras_dir / f"macwhisper.{options.transcript_format}"
    others = [
        wanted.with_suffix(f".{name}") for name in TRANSCRIPT_FORMATS if wanted.suffix != f".{name}"
    ]
    saved = next((path for path in (wanted, *others) if is_valid_file(path)), None)
    run_macwhisper = wants_macwhisper(options.macwhisper, set(found.srt))
    # A saved transcript is always used; the setting only controls new ones.
    if not (run_macwhisper or saved):
        found.sources["macwhisper"] = {"status": "skipped"}
        return
    try:
        if run_macwhisper and (options.force or not saved):
            macwhisper.transcribe(mp3, wanted, options.model, options.language)
            for path in others:
                path.unlink(missing_ok=True)  # now out of date
            saved = wanted
        grouped = group_macwhisper_cues(macwhisper.read_transcript(saved), options.language)
        qa = found.add("macwhisper", grouped)
        overlong = count_overlong_cues(grouped, options.language)
        if overlong:
            qa["warnings"].append(
                f"{overlong} SRT cues exceed grouping limits; timestamps and words were preserved"
            )
    except ProRequiredError:
        raise
    except Exception as exc:
        found.fail("macwhisper", exc)


def _deliver(
    found: Transcripts,
    mp3: Path,
    delivered_mp3: Path,
    srt_file: Path,
    extras_dir: Path,
    options: Options,
    pairs_only: bool,
) -> str | None:
    """Save the preferred transcript as the episode's SRT; return which source it came from."""
    chosen = next((source for source in options.priority if source in found.srt), None)
    if chosen:
        if mp3 != delivered_mp3:
            mp3.replace(delivered_mp3)
        save_text_atomic(srt_file, found.srt[chosen])
        print(f"    READY [{chosen}]: {srt_file}", flush=True)
        for warning in found.sources[chosen]["qa"]["warnings"]:
            print(f"    CHECK [{chosen}]: {warning}")
        return chosen
    # Don't leave an outdated or unpaired file looking ready to import.
    srt_file.unlink(missing_ok=True)
    if pairs_only and mp3 == delivered_mp3:
        mp3.replace(extras_dir / mp3.name)
    found.failures.append(f"no transcript available from: {', '.join(options.priority)}")
    return None


def process_episode(
    url: str,
    info: dict[str, Any],
    stem: str,
    deliver_dir: Path,
    extras_dir: Path,
    options: Options,
    *,
    pairs_only: bool,
) -> dict[str, Any]:
    """Produce one episode's MP3 and SRT, keeping the source material in extras_dir.

    With pairs_only, the MP3 is placed in deliver_dir only when it has an SRT.
    """
    deliver_dir.mkdir(parents=True, exist_ok=True)
    extras_dir.mkdir(parents=True, exist_ok=True)
    report_file = extras_dir / REPORT_FILE
    report = _new_report(url, info, stem, options)
    write_json(report_file, report)
    try:
        delivered_mp3 = deliver_dir / f"{stem}.mp3"
        mp3 = (
            delivered_mp3
            if is_valid_file(delivered_mp3)
            else youtube.download_mp3(
                url, extras_dir if pairs_only else deliver_dir, options.cookies, f"{stem}.mp3"
            )
        )
        found = Transcripts(tools.audio_duration_ms(mp3), report["sources"])
        _collect_captions(found, url, info, extras_dir, options)
        _collect_macwhisper(found, mp3, extras_dir, options)
        chosen = _deliver(
            found, mp3, delivered_mp3, deliver_dir / f"{stem}.srt", extras_dir, options, pairs_only
        )
        if chosen:
            report["import_source"] = chosen
        report["status"] = "failed" if not chosen else "partial" if found.failures else "complete"
        if found.failures:
            report["errors"] = found.failures
    except ProRequiredError:
        raise
    except Exception as exc:
        report["status"] = "failed"
        report["errors"] = [str(exc)]
    report["updated_utc"] = utc_now()
    write_json(report_file, report)
    return report
