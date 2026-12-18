"""Producing one episode's audio and SRT."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from . import sources, tools
from .config_ini import TRANSCRIPT_FORMATS
from .errors import ProRequiredError, SkipEpisode
from .files import (
    REPORT_FILE,
    UNTITLED_VIDEO,
    clean_title,
    is_valid_file,
    read_saved_json,
    save_text_atomic,
    utc_now,
    write_json,
)
from .run_options import Options
from .transcripts import macwhisper
from .transcripts.grouping import count_overlong_cues, group_macwhisper_cues
from .transcripts.languages import LanguageProfile, same_language
from .transcripts.quality import audit
from .transcripts.subtitles import Cue, render_srt


class Transcripts:
    """The transcripts found for one episode, and how each source turned out."""

    def __init__(
        self, duration_ms: int | None, sources: dict[str, Any], profile: LanguageProfile
    ) -> None:
        self.duration_ms = duration_ms
        self.profile = profile
        self.sources = sources  # shared with the episode's report
        self.srt: dict[str, str] = {}
        self.failures: list[str] = []

    def add(self, source: str, cues: list[Cue]) -> dict[str, Any]:
        """Check one source's cues and remember its SRT text."""
        srt = render_srt(cues)
        qa = audit(
            cues,
            srt,
            self.duration_ms,
            auto_captions=(source == "auto"),
            count_words=self.profile.join_with_space,
        )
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
        "name_tag": info.get("name_tag"),
        "language": options.language,
        "model": options.model or "selected in MacWhisper",
        "macwhisper_setting": options.macwhisper,
        "priority": list(options.priority),
        "sources": {},
        "status": "processing",
        "updated_utc": utc_now(),
    }


def _forget_other_language(extras_dir: Path, previous: object, profile: LanguageProfile) -> None:
    """Drop captions and transcripts saved for a different language, so they aren't reused."""
    if not previous or same_language(str(previous), profile.code):
        return
    for path in extras_dir.glob("*"):
        if path.is_file() and path.name.startswith(("manual", "auto", "macwhisper")):
            path.unlink()
    print(f"    Saved captions were for {previous}; fetching them again for {profile.code}")


def _collect_macwhisper(
    found: Transcripts, audio: Path, extras_dir: Path, options: Options
) -> None:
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
            macwhisper.transcribe(audio, wanted, options.model, options.profile.macwhisper_code)
            for path in others:
                path.unlink(missing_ok=True)  # now out of date
            saved = wanted
        cues = macwhisper.read_transcript(saved, options.profile.cleanup)
        grouped = group_macwhisper_cues(cues, options.profile)
        qa = found.add("macwhisper", grouped)
        overlong = count_overlong_cues(grouped, options.profile)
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
    audio: Path,
    delivered_audio: Path,
    srt_file: Path,
    extras_dir: Path,
    options: Options,
    pairs_only: bool,
) -> str | None:
    """Save the preferred transcript as the episode's SRT; return which source it came from."""
    chosen = next((source for source in options.priority if source in found.srt), None)
    if chosen:
        if audio != delivered_audio:
            audio.replace(delivered_audio)
        save_text_atomic(srt_file, found.srt[chosen])
        print(f"    READY [{chosen}]: {srt_file}", flush=True)
        for warning in found.sources[chosen]["qa"]["warnings"]:
            print(f"    CHECK [{chosen}]: {warning}")
        return chosen
    # Don't leave an outdated or unpaired file looking ready to import.
    srt_file.unlink(missing_ok=True)
    if pairs_only and audio == delivered_audio:
        audio.replace(extras_dir / audio.name)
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
    """Produce one episode's audio and SRT, keeping the source material in extras_dir.

    With pairs_only, the audio is placed in deliver_dir only when it has an SRT.
    """
    deliver_dir.mkdir(parents=True, exist_ok=True)
    extras_dir.mkdir(parents=True, exist_ok=True)
    report_file = extras_dir / REPORT_FILE
    previous = read_saved_json(report_file).get("language")
    _forget_other_language(extras_dir, previous, options.profile)
    source = sources.source_for_info(info, url)
    options = options.for_source(source.name)
    for message in source.notices(info, options):
        print(f"    {message}", flush=True)
    report = _new_report(url, info, stem, options)
    write_json(report_file, report)
    try:
        delivered_audio = deliver_dir / f"{stem}{source.audio_suffix(info)}"
        if not is_valid_file(delivered_audio) and (reason := source.skip_reason(info, options)):
            raise SkipEpisode(reason)
        audio = (
            delivered_audio
            if is_valid_file(delivered_audio)
            else source.download_audio(
                url, info, extras_dir if pairs_only else deliver_dir, delivered_audio.name, options
            )
        )
        found = Transcripts(tools.audio_duration_ms(audio), report["sources"], options.profile)
        source.collect_captions(found, url, info, extras_dir, options)
        _collect_macwhisper(found, audio, extras_dir, options)
        chosen = _deliver(
            found,
            audio,
            delivered_audio,
            deliver_dir / f"{stem}.srt",
            extras_dir,
            options,
            pairs_only,
        )
        if chosen:
            report["import_source"] = chosen
        report["status"] = "failed" if not chosen else "partial" if found.failures else "complete"
        if found.failures:
            report["errors"] = found.failures
    except ProRequiredError:
        raise
    except SkipEpisode as exc:
        report["status"] = "skipped"
        report["skip_reason"] = str(exc)
        print(f"    SKIPPED: {exc}", flush=True)
    except Exception as exc:
        report["status"] = "failed"
        report["errors"] = [str(exc)]
    report["updated_utc"] = utc_now()
    write_json(report_file, report)
    return report
