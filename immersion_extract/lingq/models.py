"""The things an upload passes around: lessons, the course, what is planned and what happened."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .api import CourseLesson

ALREADY_THERE = "already in the course"  # why a lesson isn't sent when the course has it


@dataclass(frozen=True)
class Lesson:
    """One audio/SRT pair to upload. Its title is the file name without the extension."""

    title: str
    audio: Path
    subtitles: Path
    link: str | None = None  # the YouTube video it came from
    source_url: str | None = None  # the web page it came from, for a lesson with no video

    @property
    def size(self) -> int:
        """The bytes the pair adds to a request."""
        return self.audio.stat().st_size + self.subtitles.stat().st_size


@dataclass
class Target:
    """The course an upload goes to."""

    language: str  # LingQ's code for the language
    course_id: int | None  # None: a new course, made by the first request
    title: str  # the course's name
    lesson_count: int = 0  # how many lessons it has now

    def describe(self) -> str:
        """The part of a run's first line that says where it is saved."""
        if self.course_id is None:
            return f'saving to LingQ course name = "{self.title}" (new course)'
        lessons = f"{self.lesson_count} lesson{'' if self.lesson_count == 1 else 's'}"
        return (
            f'saving to LingQ course name = "{self.title}" '
            f"(existing course {self.course_id}, {lessons})"
        )


@dataclass(frozen=True)
class MissingLink:
    """A lesson already in the course that still needs its video, or can't be matched."""

    lesson: Lesson
    targets: list[CourseLesson]  # the course lessons that should get the video
    problem: str | None = None  # why it can't be done, if it can't


@dataclass(frozen=True)
class VideoJob:
    """A lesson whose YouTube video is to be put on lessons of the course."""

    lesson: Lesson
    ids: list[int]  # the course lessons that get the video (a split lesson has several)
    problem: str | None = None  # why it can't be done, if it can't


@dataclass(frozen=True)
class Outcome:
    """What LingQ did with one lesson of an import request."""

    problem: str | None  # why it was refused, or None if it was accepted
    id: int | None  # the lesson's number in LingQ


@dataclass
class UploadPlan:
    """What an upload will send, and what it leaves alone."""

    requests: list[list[Lesson]]  # the lessons to send, grouped into requests
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (title, why it isn't sent)
    left_for_later: int = 0  # lessons not sent this time because of the limit
    missing_link: list[MissingLink] = field(default_factory=list)  # in the course, no video yet


@dataclass
class Result:
    """What an upload did, for the summary."""

    uploaded: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (title, why)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (title, why)
    notes: list[str] = field(default_factory=list)  # what LingQ changed in what it was sent
    split_lessons: int = 0  # lessons LingQ split into parts
    extra_parts: int = 0  # the lessons that made beyond the ones sent
    left_for_later: int = 0

    @property
    def left_out(self) -> list[tuple[str, str]]:
        """Lessons not sent for a reason that is a problem (not just "already in the course")."""
        return [(title, why) for title, why in self.skipped if why != ALREADY_THERE]

    @property
    def has_problems(self) -> bool:
        """True if a lesson or a video could not be done."""
        return bool(self.failed or self.left_out)
