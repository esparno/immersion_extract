"""Sending a bulk folder's MP3/SRT pairs to LingQ as the lessons of a course.

This reads a finished bulk folder, plans what to send (make_plan) and sends it (run_upload).
The requests themselves are in lingq_api.py. Lessons that were sent are recorded in
Extras/lingq_upload.json, so a later run skips them and carries on from where it stopped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import lingq_api
from . import names as naming
from . import youtube
from .errors import WorkflowError
from .files import BULK_FOLDER, EXTRAS_FOLDER, read_saved_json, safe_name, write_json
from .lingq_api import RequestTooLargeError
from .renaming import PENDING_FILE, load_pending

RECORD_FILE = "lingq_upload.json"  # in Extras: what was sent, to which course, and linked
MIB = 1024 * 1024
MAX_AUDIO_BYTES = 200 * MIB  # LingQ's import page refuses audio files larger than this
# LingQ refuses requests of about 200 MiB (202 MB went through in tests, 228 MB did not),
# so requests are kept a little under that.
DEFAULT_REQUEST_MB = 195
MAX_COURSE_TITLE_BYTES = naming.MAX_NAME_BYTES  # a guess: LingQ limits lesson titles to 60


@dataclass(frozen=True)
class Lesson:
    """One MP3/SRT pair; its title is the file name without the extension."""

    title: str
    audio: Path
    subtitles: Path

    @property
    def size(self) -> int:
        """The bytes the pair adds to a request."""
        return self.audio.stat().st_size + self.subtitles.stat().st_size


PlacedLesson = tuple[int, Lesson]  # a lesson and its position in the course (1 is first)


@dataclass
class Plan:
    """What an upload will do."""

    language: str  # LingQ's code for the language
    course_id: int | None  # None: make a new course
    course_title: str  # the name for a new course
    requests: list[list[PlacedLesson]]  # the lessons to send, grouped into requests
    already_sent: int = 0  # lessons the record says LingQ already has
    left_for_later: int = 0  # lessons not sent this run because of the limit
    notes: list[str] = field(default_factory=list)  # why some files are left out
    links: dict[str, str] = field(default_factory=dict)  # lesson title: its YouTube link


def lingq_language(folder_language: str) -> str:
    """LingQ's code for a language: the base code, such as pt for pt-br."""
    return folder_language.lower().split("-")[0]


def default_course_title(folder: Path) -> str:
    """A course title from a folder's name, without the ID (and language code) after "__"."""
    name = re.sub(r"__[a-z]{2,3}(-[a-z0-9]{2,8})*$", "", folder.name)  # a language variant
    name = name.rpartition("__")[0] or name  # the video or playlist ID, after the last "__"
    return naming.shorten_title(name, MAX_COURSE_TITLE_BYTES)


def folder_language(folder: Path, language: str | None) -> str:
    """LingQ's language code for a folder: the one given, else the one it was used with."""
    uploaded = read_saved_json(folder / EXTRAS_FOLDER / RECORD_FILE).get("language")
    downloaded = read_saved_json(folder / EXTRAS_FOLDER / "folder.json").get("language")
    code = language or uploaded or downloaded
    if not code:
        raise WorkflowError("Cannot tell the folder's language; pass --language.")
    return lingq_language(str(code))


def _video_ids_in_order(folder: Path) -> list[str]:
    """The video IDs in playlist order, read from episodes.txt."""
    path = folder / "episodes.txt"
    if not path.is_file():
        return []
    found = re.findall(
        r"^URL:\s*\S*?(?:[?&]v=|youtu\.be/|/shorts/)([\w-]{6,})",
        path.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    return list(dict.fromkeys(found))


def watch_url(url: str) -> str | None:
    """A YouTube link in the plain form LingQ shows, or None if it has no video ID."""
    video_id = youtube.video_id_from_url(url)
    return f"https://www.youtube.com/watch?v={video_id}" if video_id else None


def find_links(folder: Path, titles: set[str]) -> dict[str, str]:
    """The YouTube link of each lesson, from the folder's episode list.

    A folder made by this tool has episodes.txt (each video's link) and filenames.json (which
    video each name belongs to). Older folders have playlist_episodes.txt, whose titles are
    the names without the characters a file name can't hold, and rename_map.json, which says
    how long ones were shortened.
    """
    links: dict[str, str] = {}
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    for video_id in _video_ids_in_order(folder):
        if names.get(video_id) in titles:
            links[names[video_id]] = f"https://www.youtube.com/watch?v={video_id}"
    older_list = folder / "playlist_episodes.txt"
    if older_list.is_file():
        renamed = read_saved_json(folder / "rename_map.json").get("original_to_new", {})
        for line in older_list.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s*\d+\.\s*(.+?)\s*\|\s*(https?://\S+)\s*$", line)
            if not match:
                continue
            name = safe_name(match.group(1))
            name = renamed.get(name, name)
            link = watch_url(match.group(2))
            if name in titles and link:
                links.setdefault(name, link)
    return links


def find_lessons(folder: Path) -> tuple[list[Lesson], list[str]]:
    """The MP3/SRT pairs of a bulk folder in playlist order, and notes on files left out."""
    bulk = folder / BULK_FOLDER
    if not bulk.is_dir():
        raise WorkflowError(f"{folder} has no {BULK_FOLDER} folder; it is not a bulk import.")
    if load_pending(folder / EXTRAS_FOLDER / PENDING_FILE):
        raise WorkflowError(
            "Some files in this folder have not been given their final names yet. "
            "Run the same download command again to finish, then upload."
        )
    audio = {p.stem: p for p in sorted(bulk.glob("*.mp3"))}
    subtitles = {p.stem: p for p in sorted(bulk.glob("*.srt"))}
    notes = [f"{stem}: no subtitles, left out" for stem in audio if stem not in subtitles]
    notes += [f"{stem}: no audio, left out" for stem in subtitles if stem not in audio]
    # Playlist order, from episodes.txt; files it doesn't list come last, alphabetically.
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    rank = {names.get(video_id): i for i, video_id in enumerate(_video_ids_in_order(folder))}
    stems = sorted((s for s in audio if s in subtitles), key=lambda s: (rank.get(s, len(rank)), s))
    lessons = []
    for stem in stems:
        if audio[stem].stat().st_size > MAX_AUDIO_BYTES:
            notes.append(f"{stem}: audio is over 200 MB, which LingQ does not accept")
        elif naming.byte_size(stem) > naming.MAX_NAME_BYTES:
            notes.append(f"{stem}: name is over {naming.MAX_NAME_BYTES} bytes, left out")
        else:
            lessons.append(Lesson(stem, audio[stem], subtitles[stem]))
    return lessons, notes


def group_into_requests(lessons: list[PlacedLesson], max_bytes: int) -> list[list[PlacedLesson]]:
    """Group lessons into requests, each as many lessons as fit in max_bytes."""
    requests: list[list[PlacedLesson]] = []
    size = 0
    for placed in lessons:
        if not requests or size + placed[1].size > max_bytes:
            requests.append([])
            size = 0
        requests[-1].append(placed)
        size += placed[1].size
    return requests


def make_plan(
    folder: Path,
    *,
    language: str | None,
    course: int | None,
    title: str | None,
    limit: int | None = None,
    request_bytes: int = DEFAULT_REQUEST_MB * MIB,
) -> tuple[Plan, dict[str, Any]]:
    """Work out what to send, and return it with the record of earlier uploads."""
    lessons, notes = find_lessons(folder)
    record = read_saved_json(folder / EXTRAS_FOLDER / RECORD_FILE)
    code = folder_language(folder, language)
    saved_course = record.get("course")
    if title and saved_course and not course:
        raise WorkflowError(
            f"This folder already has lessons in LingQ course {saved_course}; "
            "--title only names a new course."
        )
    if record.get("language") and record["language"] != code:
        raise WorkflowError(
            f"This folder was uploaded as {record['language']}, not {code}. "
            "Use the language it was uploaded with."
        )
    course_id = course or saved_course
    if title:
        course_title = naming.shorten_title(title, MAX_COURSE_TITLE_BYTES)
    else:
        course_title = record.get("course_title") or default_course_title(folder)
    sent = record.get("lessons", {})  # title: the course it went to
    to_send: list[PlacedLesson] = []
    already_sent = 0
    for position, lesson in enumerate(lessons, 1):
        if course_id is not None and sent.get(lesson.title) == course_id:
            already_sent += 1
        elif lesson.size > request_bytes:
            notes.append(
                f"{lesson.title}: {lesson.size / MIB:.0f} MB is more than one request may hold "
                f"({request_bytes / MIB:.0f} MB), left out"
            )
        else:
            to_send.append((position, lesson))
    left_for_later = max(len(to_send) - limit, 0) if limit else 0
    if limit:
        to_send = to_send[:limit]
    plan = Plan(
        language=code,
        course_id=course_id,
        course_title=course_title,
        requests=group_into_requests(to_send, request_bytes),
        already_sent=already_sent,
        left_for_later=left_for_later,
        notes=notes,
        links=find_links(folder, {lesson.title for lesson in lessons}),
    )
    return plan, record


def lesson_problems(reply: dict[str, Any], sent: list[PlacedLesson]) -> list[str | None]:
    """For each lesson sent: None if LingQ accepted it, else why it did not.

    Replies are matched to lessons by order when they list as many as were sent, else by title.
    """
    returned = reply.get("lessons")
    returned = returned if isinstance(returned, list) else []
    if len(returned) == len(sent):
        matched = returned
    else:
        by_title = {str(item.get("title")): item for item in returned if isinstance(item, dict)}
        matched = [by_title.get(lesson.title) for _, lesson in sent]
    problems: list[str | None] = []
    for item in matched:
        if not isinstance(item, dict):
            problems.append("not mentioned in LingQ's reply")
        elif item.get("status") == "error" or item.get("error"):
            problems.append(str(item.get("error") or "LingQ reported an error"))
        else:
            problems.append(None)
    return problems


def pending_links(plan: Plan, record: dict[str, Any], course_id: int | None) -> list[str]:
    """Titles of the lessons that still need their YouTube link.

    These are the lessons about to be sent and those sent earlier to the same course, that
    have a link but were not yet given it.
    """
    titles = {lesson.title for request in plan.requests for _, lesson in request}
    titles |= {t for t, c in record.get("lessons", {}).items() if course_id and c == course_id}
    done = record.get("linked", {})
    return sorted(
        t for t in titles if t in plan.links and (course_id is None or done.get(t) != course_id)
    )


def add_video_links(
    key: str, plan: Plan, record: dict[str, Any], record_file: Path, course_id: int
) -> int:
    """Put each lesson's YouTube video on it in LingQ; return how many could not be done.

    LingQ's import has no place for a link, so each lesson is found in the course by its title
    and updated. A lesson is marked as linked in the record only once LingQ has kept the link.
    """
    pending = pending_links(plan, record, course_id)
    if not pending:
        return 0
    print(f"Adding YouTube links to {len(pending)} lessons", flush=True)
    try:
        in_course = lingq_api.list_lessons(key, plan.language, course_id)
    except WorkflowError as exc:
        print(f"  LINKS NOT ADDED: could not read the course's lessons: {exc}", flush=True)
        return len(pending)
    ids_by_title: dict[str, list[int]] = {}
    for lesson_id, title in in_course:
        ids_by_title.setdefault(title, []).append(lesson_id)
    linked = dict(record.get("linked", {}))
    failed = 0
    for title in pending:
        ids = ids_by_title.get(title, [])
        if len(ids) != 1:  # none, or two lessons that can't be told apart
            why = "not found in the course" if not ids else "more than one lesson has this title"
            print(f"  LINK NOT ADDED: {title}: {why}", flush=True)
            failed += 1
            continue
        try:
            lingq_api.set_video_link(key, plan.language, ids[0], plan.links[title])
        except WorkflowError as exc:
            print(f"  LINK NOT ADDED: {title}: {exc}", flush=True)
            failed += 1
            continue
        linked[title] = course_id
        record = record | {"linked": linked}
        write_json(record_file, record)
    return failed


def _send_request(
    key: str, plan: Plan, course_id: int | None, sent: list[PlacedLesson]
) -> dict[str, Any]:
    """Send one import request; a request that is too large gets advice on what to change."""
    lessons = [(pos, lesson.title, lesson.audio, lesson.subtitles) for pos, lesson in sent]
    try:
        return lingq_api.send_import(key, plan.language, course_id, plan.course_title, lessons)
    except RequestTooLargeError as exc:
        raise WorkflowError(
            f"{exc} Lower upload_request_mb under [limits] in config.ini, or pass "
            "--request-mb, and run it again; lessons already sent are skipped."
        ) from exc


def run_upload(folder: Path, plan: Plan, record: dict[str, Any], key: str) -> int:
    """Send the planned requests one at a time, then add the YouTube links; return the status.

    Each lesson is written to the record as LingQ accepts it, so a run that stops partway
    loses nothing. The status is 1 if any lesson or link could not be done.
    """
    record_file = folder / EXTRAS_FOLDER / RECORD_FILE
    record_file.parent.mkdir(exist_ok=True)  # older folders have none; checked before sending
    course_id = plan.course_id
    failed = 0
    for number, sent in enumerate(plan.requests, 1):
        print(f"Request {number}/{len(plan.requests)}: {len(sent)} lessons", flush=True)
        reply = _send_request(key, plan, course_id, sent)
        if course_id is None:  # the first request made the course
            made = reply.get("collection")
            made = made.get("id") if isinstance(made, dict) else made
            if not isinstance(made, int):
                raise WorkflowError(f"LingQ did not say which course it made: {reply!r:.200}")
            course_id = made
            print(f"  Created course {course_id}: {plan.course_title}", flush=True)
        lessons = dict(record.get("lessons", {}))
        for (_, lesson), problem in zip(sent, lesson_problems(reply, sent), strict=True):
            if problem is None:
                lessons[lesson.title] = course_id
            else:
                failed += 1
                print(f"  NOT UPLOADED: {lesson.title}: {problem}", flush=True)
        record = record | {
            "language": plan.language,
            "course": course_id,
            "course_title": plan.course_title,
            "lessons": lessons,
        }
        write_json(record_file, record)
    if course_id is not None and plan.links:
        failed += add_video_links(key, plan, record, record_file, course_id)
    return 1 if failed else 0
