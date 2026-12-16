"""Uploading to LingQ as part of a download run.

A run says at the start what it is doing and, when it is uploading, finds the course first
(begin), so a problem with the key or the course stops it before any downloading. After the
downloads, the episodes that were processed are uploaded. A failure during the upload never
stops the run: it is reported and the exit status says so.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import lingq_api, upload, youtube
from .errors import WorkflowError
from .files import EXTRAS_FOLDER, REPORT_FILE, read_saved_json
from .settings import Options
from .lingq_api import CourseLesson
from .upload import DEFAULT_REQUEST_MB, MIB, Lesson, Target


def not_saved_message(options: Options) -> str:
    """The part of a run's first line for a run that is not uploading."""
    setting = f"upload_{options.upload.layout}"
    ignored = (
        " (--course-name and --course-id are ignored while upload is off)"
        if options.upload.course_name or options.upload.course_id is not None
        else ""
    )
    return (
        "this import is not getting saved to LingQ "
        f"(turn it on with {setting} = yes in config.ini, or pass --upload){ignored}"
    )


def begin(options: Options, source: str, default_name: str | None) -> Target | None:
    """Print the run's first line; when uploading, also find the course (or say it is new).

    `source` says what is being imported, and `default_name` is the course name to use when
    none was given (None if a name or number is required). Returns None when not uploading.
    """
    label = "Bulk import" if options.layout == "bulk" else "Episode import"
    choices = options.upload
    if not choices.enabled:
        print(f"{label} for {source} — {not_saved_message(options)}", flush=True)
        return None
    name = choices.course_name or default_name
    if choices.course_id is None and not name:
        raise WorkflowError("Uploading needs --course-name or --course-id.")
    target = upload.resolve_target(
        choices.key or "",
        upload.lingq_language(options.language),
        course_id=choices.course_id,
        course_name=name,
    )
    print(f"{label} for {source} — {target.describe()}", flush=True)
    return target


@dataclass(frozen=True)
class CourseContents:
    """What a course holds, to tell whether an episode is already in it."""

    titles: frozenset[str]  # lesson titles, and the title a split lesson's parts come from
    video_ids: frozenset[str]  # the YouTube videos its lessons have

    @classmethod
    def of(cls, lessons: list[CourseLesson]) -> CourseContents:
        titles = {lesson.title for lesson in lessons}
        for lesson in lessons:
            if part := re.fullmatch(r"\d+: (.+)", lesson.title):
                titles.add(part[1])
        videos = {youtube.video_id_from_url(lesson.video or "") for lesson in lessons}
        return cls(frozenset(titles), frozenset(v for v in videos if v))

    def has(self, video_id: str | None, stem: str | None) -> bool:
        """True if the course has a lesson with this video, or with this title."""
        return bool(video_id and video_id in self.video_ids) or bool(stem and stem in self.titles)


def course_contents(options: Options, target: Target | None) -> CourseContents | None:
    """What the course holds now, or None if not uploading (or the course can't be read)."""
    if target is None:
        return None
    if target.course_id is None:  # a new course: nothing is in it yet
        return CourseContents.of([])
    try:
        lessons = lingq_api.list_course_lessons(
            options.upload.key or "", target.language, target.course_id
        )
    except WorkflowError:
        return None
    return CourseContents.of(lessons)


def upload_status(contents: CourseContents | None, video_id: str | None, stem: str | None) -> str:
    """The upload's status for an episode, for the line saying its download was skipped."""
    if contents is None:
        return ""
    return "upload complete" if contents.has(video_id, stem) else "not uploaded"


def _send(options: Options, target: Target, lessons: list[Lesson], earlier: bool) -> int:
    """Upload lessons and print the summary; return 1 if any could not be uploaded.

    `earlier` says these are episodes from earlier runs (--upload-all), not this run's.
    """
    choices = options.upload
    if not lessons:
        return 0
    which = (
        "earlier episodes to LingQ (--upload-all)" if earlier else "this run's episodes to LingQ"
    )
    print(f"\nUploading {which}", flush=True)
    try:
        result = upload.run_upload(
            choices.key or "",
            target,
            lessons,
            request_bytes=int((choices.request_mb or DEFAULT_REQUEST_MB) * MIB),
            limit=choices.limit,
        )
    except WorkflowError as exc:  # the run carries on; the status says it went wrong
        print(f"UPLOAD FAILED: {exc}", file=sys.stderr, flush=True)
        return 1
    upload.print_summary(result, target)
    return 1 if result.has_problems else 0


def _only(lessons: list[Lesson], notes: list[str], stems: set[str]) -> list[Lesson]:
    """The lessons whose names are in stems, printing any notes about them."""
    for note in notes:
        if note.split(":", 1)[0] in stems:
            print(f"  Note: {note}")
    return [lesson for lesson in lessons if lesson.title in stems]


def upload_collection(
    options: Options,
    target: Target,
    folder: Path,
    names: dict[str, str],
    ids: set[str] | None,
    earlier: bool = False,
) -> int:
    """Upload the episodes of a playlist or batch folder; ids limits them to those episodes.

    `names` maps a video ID to its (final) file name. With no ids, every episode in the
    folder is considered, and the course decides which ones are already there.
    """
    try:
        lessons, notes = upload.find_lessons(folder)
    except WorkflowError as exc:
        print(f"UPLOAD FAILED: {exc}", file=sys.stderr, flush=True)
        return 1
    if ids is not None:
        lessons = _only(lessons, notes, {names[i] for i in ids if i in names})
    return _send(options, target, lessons, earlier)


def video_folder_lesson(folder: Path) -> Lesson | None:
    """The lesson in a video's own folder (episode layout), or None if it isn't finished."""
    report = read_saved_json(folder / EXTRAS_FOLDER / REPORT_FILE)
    stem = report.get("filename_stem")
    if report.get("status") != "complete" or not stem:
        return None
    audio, subtitles = folder / f"{stem}.mp3", folder / f"{stem}.srt"
    if not (audio.is_file() and subtitles.is_file()):
        return None
    link = upload.watch_url(str(report.get("url") or ""))
    return Lesson(str(stem), audio, subtitles, link)


def upload_videos(
    options: Options, target: Target, folders: list[Path], earlier: bool = False
) -> int:
    """Upload the lessons in these video folders, in this order (a URL list)."""
    lessons = [lesson for f in folders if (lesson := video_folder_lesson(f))]
    return _send(options, target, _distinct(lessons), earlier)


def _distinct(lessons: list[Lesson]) -> list[Lesson]:
    """Give lessons that share a title their video ID too, so each is a lesson of its own."""
    counts: dict[str, int] = {}
    for lesson in lessons:
        counts[lesson.title] = counts.get(lesson.title, 0) + 1
    return [
        upload.with_video_id(lesson) if counts[lesson.title] > 1 and lesson.link else lesson
        for lesson in lessons
    ]
