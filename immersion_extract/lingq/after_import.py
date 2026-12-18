"""What happens after lessons are sent: their links, LingQ's changes and the library's titles."""

from __future__ import annotations


from . import api
from ..errors import WorkflowError
from .api import CourseLesson
from .models import Lesson, MissingLink, Outcome, Result, Target, VideoJob
from .planning import is_split_part, same_title

LIBRARY_POLL_SECONDS = 5.0  # how often to look at the library listing while waiting for it
LIBRARY_WAIT_SECONDS = 30.0  # how long to wait for it to show a new title before nudging it
LIBRARY_NUDGE_SECONDS = 10.0  # between renaming a lesson away and renaming it back
LIBRARY_NUDGE_SUFFIX = " (renaming)"  # what the title briefly ends with while it is nudged
SPLIT_WAITS = (2.0, 4.0, 8.0, 16.0, 30.0)  # seconds between looks at the course for split parts


def _note_changes(
    key: str,
    target: Target,
    lesson: Lesson,
    lesson_id: int | None,
    by_id: dict[int, CourseLesson],
    parts: list[CourseLesson],
    result: Result,
) -> tuple[int, str] | None:
    """Note when LingQ split a lesson; rename a lesson LingQ gave another title back.

    The parts of a split lesson keep the names LingQ gave them ("1: Title", "2: Title").
    Returns the lesson's number and title if it was renamed.
    """
    got = by_id.get(lesson_id) if lesson_id is not None else None
    if parts and (got is None or is_split_part(got.title, lesson.title)):
        result.split_lessons += 1
        result.extra_parts += len(parts) - 1
        if len(parts) == 1:  # a split lesson has two parts or more, so the rest are still coming
            result.notes.append(
                f"LingQ had made only the first part of {lesson.title!r} when the course was last "
                "read; its other parts have no video yet (run with --upload-all later to add it)"
            )
        else:
            result.notes.append(f"LingQ split {lesson.title!r} into {len(parts)} lessons")
        return None
    if got is None or lesson_id is None or same_title(got.title, lesson.title):
        return None
    text = f"LingQ titled the lesson for {lesson.title!r} as {got.title!r}"
    renamed = None
    try:
        api.set_lesson_title(key, target.language, lesson_id, lesson.title)
        text += f"; renamed it to {lesson.title!r}"
        renamed = (lesson_id, lesson.title)
    except WorkflowError as exc:
        text += f"; could not rename it: {exc}"
    result.notes.append(text)
    return renamed


def _read_course_when_split(key: str, target: Target, sent: list[Lesson]) -> list[CourseLesson]:
    """The course's lessons, read again until the parts of each split lesson have appeared.

    LingQ makes a split lesson's parts one after another, so just after an import the last
    lessons may show only their first part. A split lesson has at least two parts, so the
    course is read again until no lesson shows a lone part and the number of parts of each has
    stopped changing. A course with nothing split is read once, with no waiting.
    """
    lessons = api.list_course_lessons(key, target.language, target.course_id)
    seen: dict[str, int] | None = None  # the parts of each lesson at the look before
    for wait in SPLIT_WAITS:
        counts = {
            x.title: len([c for c in lessons if is_split_part(c.title, x.title)]) for x in sent
        }
        if not any(counts.values()):
            return lessons  # nothing was split
        if counts == seen and 1 not in counts.values():
            return lessons  # the same as the last look, and no lesson shows a lone part
        seen = counts
        api.pause(wait)
        try:
            lessons = api.list_course_lessons(key, target.language, target.course_id)
        except WorkflowError:
            return lessons  # keep the last good look
    return lessons  # still changing after the last wait: use what is there


def _stale_in_library(key: str, language: str, expected: dict[int, str]) -> dict[int, str]:
    """The lessons whose title in LingQ's library listing is not the expected one."""
    shown = api.library_titles(key, language, set(expected))
    # A lesson the listing doesn't show at all can't be checked, so it isn't called stale.
    return {i: t for i, t in expected.items() if i in shown and not same_title(shown[i], t)}


def _wait_for_library(key: str, language: str, expected: dict[int, str]) -> dict[int, str]:
    """Wait for the library listing to show the expected titles; return those it doesn't."""
    waited = 0.0
    while True:
        stale = _stale_in_library(key, language, expected)
        if not stale or waited >= LIBRARY_WAIT_SECONDS:
            return stale
        api.pause(LIBRARY_POLL_SECONDS)
        waited += LIBRARY_POLL_SECONDS


def _settle_library_titles(
    key: str, target: Target, renamed: dict[int, str], result: Result
) -> None:
    """Make sure LingQ's library pages show the titles lessons were renamed to.

    A rename made right after an import can be overwritten in the library's own copy of the
    title. If the listing still has the old title after a wait, renaming the lesson away and
    back (a real change, unlike saving the same title again) makes LingQ refresh it.
    """
    if not renamed:
        return
    try:
        stale = _stale_in_library(key, target.language, renamed)
        if stale:
            print(f"Waiting for LingQ's library to show {len(stale)} new titles", flush=True)
            stale = _wait_for_library(key, target.language, stale)
        nudged = dict(stale)  # the lessons that needed it, for the notes at the end
        for lesson_id, title in stale.items():
            nudged_title = title + LIBRARY_NUDGE_SUFFIX
            api.set_lesson_title(key, target.language, lesson_id, nudged_title)
            api.pause(LIBRARY_NUDGE_SECONDS)
            api.set_lesson_title(key, target.language, lesson_id, title)
        if stale:
            stale = _wait_for_library(key, target.language, stale)
    except WorkflowError as exc:
        result.notes.append(f"could not check LingQ's library listing: {exc}")
        return
    for lesson_id, title in nudged.items():
        if lesson_id in stale:
            result.notes.append(
                f"LingQ's library may still show the old title for {title!r}; "
                "it can take a while to catch up"
            )
        else:
            result.notes.append(
                f"LingQ's library showed the old title for {title!r}; "
                "renamed it away and back to refresh it"
            )


def _new_lesson_job(
    lesson: Lesson,
    outcome: Outcome,
    in_course: list[CourseLesson],
    parts: list[CourseLesson],
    unreadable: str | None,
) -> VideoJob:
    """Where a just-sent lesson's video goes: the number LingQ gave it, and any split parts."""
    ids = [outcome.id] if outcome.id is not None else []
    ids += [c.id for c in parts if c.id not in ids]
    if ids:
        return VideoJob(lesson, ids)
    if unreadable:
        return VideoJob(lesson, [], unreadable)
    same = [c.id for c in in_course if c.title == lesson.title]  # no number in the reply
    if len(same) == 1:
        return VideoJob(lesson, same)
    return VideoJob(
        lesson, [], "more than one lesson has this title" if same else "not found in the course"
    )


def _lock_patience() -> api.LockPatience:
    """The waiting a step may do for lessons LingQ is still working on, shared by all of them."""
    return api.LockPatience(
        notice=lambda wait, left: print(
            f"  LingQ is still working on a lesson; trying again in {wait:.0f} s "
            f"({left:.0f} s of waiting left)",
            flush=True,
        )
    )


def _add_videos(key: str, target: Target, jobs: list[VideoJob], result: Result) -> None:
    """Put each lesson's YouTube video on its course lessons, reporting any that fail."""
    wanted = [job for job in jobs if job.lesson.link]
    if not wanted:
        return
    print(f"Adding YouTube videos to {len(wanted)} lessons", flush=True)
    patience = _lock_patience()
    failures_before = len(result.failed)
    for job in wanted:
        try:
            if job.problem or not job.ids:
                raise WorkflowError(job.problem or "not found in the course")
            for lesson_id in job.ids:
                api.set_video_link(key, target.language, lesson_id, job.lesson.link or "", patience)
        except WorkflowError as exc:
            print(f"  LINK NOT ADDED: {job.lesson.title}: {exc}", flush=True)
            result.failed.append((job.lesson.title, f"link not added: {exc}"))
    added = len(wanted) - (len(result.failed) - failures_before)
    of = f" of {len(wanted)}" if added < len(wanted) else ""
    print(f"Added videos to {added}{of} lessons.", flush=True)


def _add_source_links(key: str, target: Target, jobs: list[VideoJob], result: Result) -> None:
    """Put the page each podcast lesson came from on its course lessons.

    Stops at the first refusal from LingQ, since the rest would meet the same one.
    """
    wanted = [job for job in jobs if job.lesson.source_url and not job.lesson.link]
    if not wanted:
        return
    print(f"Adding source links to {len(wanted)} lessons", flush=True)
    patience = _lock_patience()
    added = 0
    for number, job in enumerate(wanted):
        try:
            if job.problem or not job.ids:
                raise WorkflowError(job.problem or "not found in the course")
            for lesson_id in job.ids:
                api.set_source_link(
                    key, target.language, lesson_id, job.lesson.source_url or "", patience
                )
            added += 1
        except WorkflowError as exc:
            print(f"  LINK NOT ADDED: {job.lesson.title}: {exc}", flush=True)
            result.failed.append((job.lesson.title, f"link not added: {exc}"))
            if not job.problem and job.ids and not isinstance(exc, api.LockedError):
                # LingQ itself said no; a lesson it was still busy with is only that lesson's
                for later in wanted[number + 1 :]:
                    result.failed.append((later.lesson.title, "link not added: not tried"))
                break
    of = f" of {len(wanted)}" if added < len(wanted) else ""
    print(f"Added source links to {added}{of} lessons.", flush=True)


def _after_import(
    key: str,
    target: Target,
    accepted: list[tuple[Lesson, Outcome]],
    missing: list[MissingLink],
    result: Result,
) -> None:
    """Note what LingQ changed, put each lesson's YouTube video on it, and fix library titles.

    A lesson that was just sent is found by the number LingQ gave it, so a changed title
    doesn't matter; a split lesson's parts all get the video. A lesson that was already in
    the course was found by its title when the upload was planned.
    """
    if (not accepted and not missing) or target.course_id is None:
        return
    in_course: list[CourseLesson] = []
    unreadable = None
    try:
        in_course = _read_course_when_split(key, target, [lesson for lesson, _ in accepted])
    except WorkflowError as exc:
        unreadable = f"could not read the course's lessons: {exc}"
    by_id = {c.id: c for c in in_course}
    renamed: dict[int, str] = {}  # lessons given back their title: number -> title
    jobs: list[VideoJob] = []
    for lesson, outcome in accepted:
        parts = [c for c in in_course if is_split_part(c.title, lesson.title)]
        if renamed_lesson := _note_changes(key, target, lesson, outcome.id, by_id, parts, result):
            renamed[renamed_lesson[0]] = renamed_lesson[1]
        jobs.append(_new_lesson_job(lesson, outcome, in_course, parts, unreadable))
    jobs += [VideoJob(m.lesson, [c.id for c in m.targets], m.problem) for m in missing]
    _add_videos(key, target, jobs, result)
    _add_source_links(key, target, jobs, result)
    _settle_library_titles(key, target, renamed, result)
