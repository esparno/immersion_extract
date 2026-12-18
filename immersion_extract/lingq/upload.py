"""Uploading lessons to a LingQ course.

A finished folder is read into lessons (reading.find_lessons), compared with what the course
already holds (planning.make_plan), and sent (run_upload). Nothing is recorded on this computer: the
course itself says what is already there, so deleting lessons in LingQ simply means they are
sent again next time. The requests themselves are in api.py.
"""

from __future__ import annotations

from typing import Any

from . import api
from ..errors import WorkflowError
from .api import RequestTooLargeError
from .after_import import _after_import
from .models import ALREADY_THERE, Lesson, Outcome, Result, Target
from .planning import make_plan


def explained(problem: str) -> str:
    """LingQ's reason for refusing a lesson, with what to do about it when that is known."""
    if "audio length must be" in problem:
        return f"{problem} (the split command makes long audio into parts)"
    return problem


def reply_outcomes(reply: dict[str, Any], sent: list[Lesson]) -> list[Outcome]:
    """What LingQ did with each lesson sent: refused or accepted, and its number if accepted.

    A reply entry carries the lesson's number within the request (1 for the first lesson
    sent, 2 for the second, and so on), which is how it is matched. When the entries carry no
    numbers, the order is used if the counts agree, and then the title.
    """
    returned = [i for i in reply.get("lessons") or [] if isinstance(i, dict)]
    by_number = {i["pos"]: i for i in returned if isinstance(i.get("pos"), int)}
    by_title = {str(i.get("title")): i for i in returned}
    outcomes = []
    for index, lesson in enumerate(sent):
        item = by_number.get(index + 1)
        if item is None and len(returned) == len(sent):
            item = returned[index]
        if item is None:
            item = by_title.get(lesson.title)
        if item is None:
            outcomes.append(Outcome("not mentioned in LingQ's reply", None))
        elif item.get("status") == "error" or item.get("error"):
            problem = str(item.get("error") or "LingQ reported an error")
            outcomes.append(Outcome(explained(problem), None))
        else:
            lesson_id = item.get("id")
            outcomes.append(Outcome(None, lesson_id if isinstance(lesson_id, int) else None))
    return outcomes


def _send_request(key: str, target: Target, sent: list[Lesson]) -> dict[str, Any]:
    """Send one import request; a request that is too large gets advice on what to change."""
    lessons = [(lesson.title, lesson.audio, lesson.subtitles) for lesson in sent]
    try:
        return api.send_import(key, target.language, target.course_id, target.title, lessons)
    except RequestTooLargeError as exc:
        raise WorkflowError(
            f"{exc} Lower upload_request_mb under [limits] in config.ini, or pass "
            "--request-mb, and run it again; lessons already sent are skipped."
        ) from exc


def _made_course_id(reply: dict[str, Any]) -> int:
    """The number of the course LingQ made, from the reply to the first request."""
    made = reply.get("collection")
    made = made.get("id") if isinstance(made, dict) else made
    if not isinstance(made, int):
        raise WorkflowError(f"LingQ did not say which course it made: {reply!r:.200}")
    return made


def run_upload(
    key: str,
    target: Target,
    lessons: list[Lesson],
    *,
    request_bytes: int,
    limit: int | None = None,
) -> Result:
    """Send what the course doesn't have yet, one request at a time, then add the video links.

    Lessons already in the course are skipped with a message, and get their video if they
    lack it. The target's course_id is filled in once a new course has been made.
    """
    in_course = (
        api.list_course_lessons(key, target.language, target.course_id)
        if target.course_id is not None
        else []
    )
    plan = make_plan(lessons, in_course, request_bytes, limit)
    result = Result(skipped=plan.skipped, left_for_later=plan.left_for_later)
    for title, why in plan.skipped:
        print(f"  Skipped ({why}): {title}", flush=True)
    accepted: list[tuple[Lesson, Outcome]] = []
    for number, sent in enumerate(plan.requests, 1):
        print(f"Request {number}/{len(plan.requests)}: {len(sent)} lessons", flush=True)
        reply = _send_request(key, target, sent)
        if target.course_id is None:  # the first request made the course
            target.course_id = _made_course_id(reply)
            print(f"  Created course {target.course_id}: {target.title}", flush=True)
        for lesson, outcome in zip(sent, reply_outcomes(reply, sent), strict=True):
            if outcome.problem is None:
                accepted.append((lesson, outcome))
                result.uploaded.append(lesson.title)
            else:
                print(f"  NOT UPLOADED: {lesson.title}: {outcome.problem}", flush=True)
                result.failed.append((lesson.title, outcome.problem))
    _after_import(key, target, accepted, plan.missing_link, result)
    return result


def without_video_message(count: int) -> str:
    """The line saying how many lessons of the course still have no YouTube video."""
    lessons = "1 lesson in the course has" if count == 1 else f"{count} lessons in the course have"
    return f"{lessons} no YouTube video. Run with --upload-all to add the videos."


def print_summary(
    result: Result,
    target: Target | None = None,
    heading: str | None = "Upload summary:",
    without_video: int = 0,
) -> None:
    """Print how an upload went: what was sent, what LingQ changed, and a closing verdict.

    A download run passes heading=None, since the summary then goes inside the run's own
    summary. `without_video` is how many of the folder's lessons the course holds without a
    video, if any.
    """
    if heading:
        print(heading)
    split = ""
    if result.extra_parts:
        total = len(result.uploaded) + result.extra_parts
        split = f" (LingQ split {result.split_lessons} of them, so the course got {total})"
    print(f"Uploaded {len(result.uploaded)} lessons to LingQ{split}.")
    if result.left_for_later:
        print(f"{result.left_for_later} more are left for the next run (limit).")
    if result.notes:
        print(f"Notes from LingQ ({len(result.notes)}):")
        for note in result.notes:
            print(f"  {note}")
    already_there = sum(1 for _, why in result.skipped if why == ALREADY_THERE)
    if already_there:  # one line however many: each was named as it was skipped
        lessons = "1 lesson" if already_there == 1 else f"{already_there} lessons"
        print(f"Skipped ({ALREADY_THERE}): {lessons}.")
    not_uploaded = result.left_out + result.failed
    if not_uploaded:
        print(f"Not uploaded or not finished ({len(not_uploaded)}):")
        for title, why in not_uploaded:
            print(f"  {title}: {why}")
    if without_video:
        print(without_video_message(without_video))
    problems = len(result.left_out) + len(result.failed)
    where = f' "{target.title}" (course {target.course_id})' if target and target.course_id else ""
    if problems:
        print(f"Finished with problems: {problems} could not be done (listed above).")
    elif result.uploaded:
        print(f"Success: {len(result.uploaded)} lessons uploaded to{where or ' LingQ'}.")
    else:
        print("Nothing new to upload: everything was already in the course.")
