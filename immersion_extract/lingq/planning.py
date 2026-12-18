"""Deciding what to send: which lessons the course already has, and how they are grouped."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import replace

from ..naming import names as naming
from ..sources import youtube
from .. import limits
from ..files import (
    MIB,
)
from .api import CourseLesson
from .models import ALREADY_THERE, Lesson, MissingLink, UploadPlan


def group_into_requests(lessons: list[Lesson], max_bytes: int) -> list[list[Lesson]]:
    """Group lessons into requests, each as many lessons as fit in max_bytes."""
    requests: list[list[Lesson]] = []
    size = 0
    for lesson in lessons:
        lesson_size = lesson.size
        if not requests or size + lesson_size > max_bytes:
            requests.append([])
            size = 0
        requests[-1].append(lesson)
        size += lesson_size
    return requests


def same_title(first: str, second: str) -> bool:
    """True if two titles read the same: spacing and accent form (NFC or NFD) don't count."""

    def tidy(text: str) -> str:
        return " ".join(unicodedata.normalize("NFC", text).split())

    return tidy(first) == tidy(second)


def split_title(listed: str) -> str | None:
    """The title a lesson was split from, if LingQ named it "N: title" as it does each part."""
    match = re.fullmatch(r"\d+: (.+)", listed)
    return match[1] if match else None


def is_split_part(listed: str, title: str) -> bool:
    """True if a course lesson's title is one part of the lesson with this title."""
    return split_title(listed) == title


def _lessons_named(
    in_course: list[CourseLesson], title: str
) -> tuple[list[CourseLesson], list[CourseLesson]]:
    """The course lessons titled exactly like this, and the parts LingQ split it into."""
    exact = [c for c in in_course if c.title == title]
    parts = [c for c in in_course if is_split_part(c.title, title)]
    return exact, parts


def _different_video(found: list[CourseLesson], lesson: Lesson) -> bool:
    """True if the lessons found have videos of their own and none is this lesson's."""
    videos = [c.video for c in found if c.video]
    if not videos or not lesson.link:
        return False
    return all(
        youtube.video_id_from_url(v) != youtube.video_id_from_url(lesson.link) for v in videos
    )


def with_video_id(lesson: Lesson) -> Lesson:
    """The lesson under a title that ends with its video's ID, for when its title is taken."""
    suffix = f" [{youtube.video_id_from_url(lesson.link or '')}]"
    short = naming.shorten_title(lesson.title, limits.MAX_TITLE_BYTES - naming.byte_size(suffix))
    return replace(lesson, title=short + suffix)


def _missing_link(
    lesson: Lesson, exact: list[CourseLesson], parts: list[CourseLesson]
) -> MissingLink | None:
    """What a lesson that is already in the course still needs to get its video."""
    problem = None
    if len(exact) > 1:  # two lessons with the title: one can't be picked without guessing
        ours = youtube.video_id_from_url(lesson.link or "")
        if not any(c.video and youtube.video_id_from_url(c.video) == ours for c in exact):
            problem = "more than one lesson has this title"
        exact = []
    targets = [c for c in exact + parts if not c.video]
    return MissingLink(lesson, targets, problem) if targets or problem else None


def make_plan(
    lessons: list[Lesson],
    in_course: list[CourseLesson],
    request_bytes: int,
    limit: int | None = None,
) -> UploadPlan:
    """Decide what to send: lessons the course already has (by title) are left alone.

    The parts of a lesson that LingQ split ("1: title", "2: title") count as the lesson. A
    lesson that is there without its video is listed so the video can be added. A lesson
    whose title is taken by a different video is sent under its video ID too.
    """
    to_send: list[Lesson] = []
    plan = UploadPlan(requests=[])
    for lesson in lessons:
        exact, parts = _lessons_named(in_course, lesson.title)
        if _different_video(exact + parts, lesson):
            lesson = with_video_id(lesson)
            exact, parts = _lessons_named(in_course, lesson.title)
        if exact or parts:
            plan.skipped.append((lesson.title, ALREADY_THERE))
            if lesson.link and (missing := _missing_link(lesson, exact, parts)):
                plan.missing_link.append(missing)
        elif lesson.size > request_bytes:
            plan.skipped.append(
                (
                    lesson.title,
                    f"{lesson.size / MIB:.0f} MB is more than one request may hold "
                    f"({request_bytes / MIB:.0f} MB; the split command makes it into parts)",
                )
            )
        else:
            to_send.append(lesson)
    if limit and len(to_send) > limit:
        plan.left_for_later = len(to_send) - limit
        to_send = to_send[:limit]
    plan.requests = group_into_requests(to_send, request_bytes)
    return plan
