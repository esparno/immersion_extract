"""Uploading to LingQ as part of a download run.

A run says at the start what it is doing and, when it is uploading, finds the course first
(begin), so a problem with the key or the course stops it before any downloading. After the
downloads, the episodes that were processed are uploaded. A failure during the upload never
stops the run: it is reported and the exit status says so.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from . import api, course_target, reading, models, planning, upload
from .. import splitting
from ..sources import youtube
from .. import limits
from ..errors import WorkflowError
from ..files import AUDIO_SUFFIXES, EXTRAS_FOLDER, MIB, REPORT_FILE, read_saved_json
from .api import CourseLesson
from ..run_options import Options
from .upload import Lesson, Target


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
    target = course_target.resolve_target(
        choices.key or "",
        course_target.lingq_language(options.language),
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
        """What these course lessons hold: their titles (and split-from titles) and videos."""
        titles = {lesson.title for lesson in lessons}
        titles |= {t for lesson in lessons if (t := planning.split_title(lesson.title))}
        videos = {youtube.video_id_from_url(lesson.video or "") for lesson in lessons}
        return cls(frozenset(titles), frozenset(v for v in videos if v))

    def has(self, video_id: str | None, stem: str | None, parts: list[str] | None = None) -> bool:
        """True if the course has a lesson with this video, or with this title.

        An episode that was split is in the course when all its parts are (each part has the
        episode's video, so one part being there says nothing about the rest).
        """
        if parts:
            return all(title in self.titles for title in parts)
        return bool(video_id and video_id in self.video_ids) or bool(stem and stem in self.titles)


def course_contents(options: Options, target: Target | None) -> CourseContents | None:
    """What the course holds now, or None if not uploading (or the course can't be read)."""
    if target is None:
        return None
    if target.course_id is None:  # a new course: nothing is in it yet
        return CourseContents.of([])
    try:
        lessons = api.list_course_lessons(
            options.upload.key or "", target.language, target.course_id
        )
    except WorkflowError:
        return None
    return CourseContents.of(lessons)


def upload_status(
    contents: CourseContents | None,
    video_id: str | None,
    stem: str | None,
    parts: list[str] | None = None,
) -> str:
    """The upload's status for an episode, for the line saying its download was skipped."""
    if contents is None:
        return ""
    return "upload complete" if contents.has(video_id, stem, parts) else "not uploaded"


@dataclass
class UploadRun:
    """How an upload went. The run's summary prints it, after the download lines."""

    failed: bool = False  # something could not be uploaded
    result: models.Result | None = None  # None if nothing was sent


def lessons_without_video(options: Options, target: Target, titles: set[str]) -> int:
    """How many lessons of these episodes the course holds without a YouTube video.

    Only the folder's own episodes count, not lessons that were imported by hand. A lesson LingQ
    split counts once for each part. Returns 0 if the course can't be read.
    """
    if target.course_id is None or options.upload.upload_all:  # --upload-all just tried to add them
        return 0
    try:
        lessons = api.list_course_lessons(
            options.upload.key or "", target.language, target.course_id
        )
    except WorkflowError:
        return 0
    return sum(
        1
        for c in lessons
        if not c.video and (c.title in titles or planning.split_title(c.title) in titles)
    )


def print_closing(
    options: Options, target: Target | None, run: UploadRun, titles: set[str]
) -> None:
    """Print the upload's part of the run summary (after the download lines)."""
    if target is None:
        return
    missing = lessons_without_video(options, target, titles)
    if run.result:
        upload.print_summary(run.result, target, heading=None, without_video=missing)
    elif missing:
        print(upload.without_video_message(missing))


def _send(options: Options, target: Target, lessons: list[Lesson], earlier: bool) -> UploadRun:
    """Upload lessons and say how it went.

    `earlier` says these are episodes from earlier runs (--upload-all), not this run's. Their
    summary is printed now, since the downloads come next; this run's goes in the run summary.
    """
    if not lessons:
        return UploadRun()
    choices = options.upload
    which = (
        "earlier episodes to LingQ (--upload-all)" if earlier else "this run's episodes to LingQ"
    )
    print(f"\nUploading {which}", flush=True)
    try:
        result = upload.run_upload(
            choices.key or "",
            target,
            lessons,
            request_bytes=int((choices.request_mb or limits.DEFAULT_REQUEST_MB) * MIB),
            limit=choices.limit,
        )
    except WorkflowError as exc:  # the run carries on; the status says it went wrong
        print(f"UPLOAD FAILED: {exc}", file=sys.stderr, flush=True)
        return UploadRun(failed=True)
    if earlier:
        upload.print_summary(result, target)
    return UploadRun(result.has_problems, result)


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
) -> UploadRun:
    """Upload the episodes of a playlist or batch folder; ids limits them to those episodes.

    `names` maps a video ID to its (final) file name. With no ids, every episode in the
    folder is considered, and the course decides which ones are already there.
    """
    try:
        lessons, notes = reading.find_lessons(folder)
    except WorkflowError as exc:
        print(f"UPLOAD FAILED: {exc}", file=sys.stderr, flush=True)
        return UploadRun(failed=True)
    if ids is not None:
        stems = {names[i] for i in ids if i in names}
        for parts in splitting.parts_of(folder, stems).values():  # an episode split into parts
            stems |= {part.title for part in parts}
        lessons = _only(lessons, notes, stems)
    return _send(options, target, lessons, earlier)


def video_folder_lessons(folder: Path) -> list[Lesson]:
    """The lessons in a video's own folder (episode layout): one, or its parts if it was split.

    Nothing if the video isn't finished.
    """
    report = read_saved_json(folder / EXTRAS_FOLDER / REPORT_FILE)
    stem = report.get("filename_stem")
    if report.get("status") != "complete" or not stem:
        return []
    url = str(report.get("url") or "")
    link, page = reading.watch_url(url), reading.web_link(url)
    episode = splitting.Episode.in_video_folder(folder)
    if episode and (parts := splitting.current_parts(episode)):
        return [Lesson(part.title, part.audio, part.subtitles, link, page) for part in parts]
    audio = next(
        (folder / f"{stem}{s}" for s in AUDIO_SUFFIXES if (folder / f"{stem}{s}").is_file()), None
    )
    subtitles = folder / f"{stem}.srt"
    if not (audio and subtitles.is_file()):
        return []
    return [Lesson(str(stem), audio, subtitles, link, page)]


def upload_videos(
    options: Options, target: Target, folders: list[Path], earlier: bool = False
) -> UploadRun:
    """Upload the lessons in these video folders, in this order (a URL list)."""
    lessons = [lesson for f in folders for lesson in video_folder_lessons(f)]
    return _send(options, target, _distinct(lessons), earlier)


def _distinct(lessons: list[Lesson]) -> list[Lesson]:
    """Give lessons that share a title their video ID too, so each is a lesson of its own."""
    counts: dict[str, int] = {}
    for lesson in lessons:
        counts[lesson.title] = counts.get(lesson.title, 0) + 1
    return [
        planning.with_video_id(lesson) if counts[lesson.title] > 1 and lesson.link else lesson
        for lesson in lessons
    ]
