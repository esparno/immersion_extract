"""Uploading lessons to a LingQ course.

A finished folder is read into lessons (find_lessons), compared with what the course already
holds (make_plan), and sent (run_upload). Nothing is recorded on this computer: the course
itself says what is already there, so deleting lessons in LingQ simply means they are sent
again next time. The requests themselves are in lingq_api.py.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import lingq_api, splitting
from .. import sources
from ..naming import names as naming
from ..sources import youtube
from ..errors import WorkflowError
from ..files import (
    AUDIO_SUFFIXES,
    BULK_FOLDER,
    EXTRAS_FOLDER,
    MAX_AUDIO_BYTES,
    MIB,
    read_saved_json,
    safe_name,
)
from .lingq_api import CourseLesson, NotFoundError, RequestTooLargeError
from ..naming.renaming import PENDING_FILE, load_pending

# LingQ refuses requests of about 200 MiB (202 MB went through in tests, 228 MB did not),
# so requests are kept a little under that.
DEFAULT_REQUEST_MB = 195
MAX_COURSE_TITLE_BYTES = naming.MAX_NAME_BYTES  # a guess: LingQ limits lesson titles to 60
ALREADY_THERE = "already in the course"  # why a lesson isn't sent when the course has it
LIBRARY_POLL_SECONDS = 5.0  # how often to look at the library listing while waiting for it
LIBRARY_WAIT_SECONDS = 30.0  # how long to wait for it to show a new title before nudging it
LIBRARY_NUDGE_SECONDS = 10.0  # between renaming a lesson away and renaming it back
LIBRARY_NUDGE_SUFFIX = " (renaming)"  # what the title briefly ends with while it is nudged
SPLIT_WAITS = (2.0, 4.0, 8.0, 16.0, 30.0)  # seconds between looks at the course for split parts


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


def lingq_language(folder_language: str) -> str:
    """LingQ's code for a language: the base code, such as pt for pt-br."""
    return folder_language.lower().split("-")[0]


def course_title(name: str) -> str:
    """A course name as LingQ gets it: tidied, and shortened only if it is too long.

    A name that fits is kept exactly (courses can have characters such as ":" that file names
    can't), so it still matches a course made earlier. A longer one is shortened like the
    file names are.
    """
    text = " ".join(name.split())
    if naming.byte_size(text) <= MAX_COURSE_TITLE_BYTES:
        return text
    return naming.shorten_title(text, MAX_COURSE_TITLE_BYTES)


def default_course_title(folder: Path) -> str:
    """The course name for a folder: the playlist's real title if the run saved it, else the
    folder's name without the ID (and language code) after "__"."""
    if saved := read_saved_json(folder / "report.json").get("title"):
        return course_title(str(saved))
    name = re.sub(r"__[a-z]{2,3}(-[a-z0-9]{2,8})*$", "", folder.name)  # a language variant
    name = name.rpartition("__")[0] or name  # the video or playlist ID, after the last "__"
    return course_title(name)


def folder_language(folder: Path, language: str | None) -> str:
    """LingQ's language code for a folder: the one given, else the one it was downloaded in."""
    downloaded = read_saved_json(folder / EXTRAS_FOLDER / "folder.json").get("language")
    code = language or downloaded
    if not code:
        raise WorkflowError("Cannot tell the folder's language; pass --language.")
    return lingq_language(str(code))


def resolve_target(
    key: str, language: str, *, course_id: int | None, course_name: str | None
) -> Target:
    """Find the course an upload goes to, or say it will be made. Needs the API key.

    A course number must exist. A name is matched exactly against your courses: one match is
    used, none means a new course with that name, and several is an error.
    """
    if course_id is not None:
        try:
            title, count = lingq_api.course_details(key, language, course_id)
        except NotFoundError:
            raise WorkflowError(f"You have no {language} course numbered {course_id}.") from None
        return Target(language, course_id, title, count)
    name = course_title(course_name or "")
    matches = lingq_api.find_courses_named(key, language, name)
    if len(matches) > 1:
        listing = "\n".join(f"  {number}  {title}" for number, title in matches[:10])
        raise WorkflowError(
            f"More than one {language} course is named {name!r}; choose one with --course-id:\n"
            f"{listing}"
        )
    if not matches:
        return Target(language, None, name)
    title, count = lingq_api.course_details(key, language, matches[0][0])
    return Target(language, matches[0][0], title, count)


def _episodes_in_order(folder: Path) -> list[tuple[str, str]]:
    """Each episode's (ID, link) in the order episodes.txt lists them.

    The ID is the line the run wrote for an episode whose link doesn't contain it, or else
    the one in the link.
    """
    path = folder / "episodes.txt"
    if not path.is_file():
        return []
    found: dict[str, str] = {}
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        url = fields.get("URL", "")
        if episode_id := fields.get("ID") or sources.episode_id(url):
            found.setdefault(episode_id, url)
    return list(found.items())


def watch_url(url: str) -> str | None:
    """A YouTube link in the plain form LingQ shows, or None if it has no video ID."""
    video_id = youtube.video_id_from_url(url)
    return youtube.watch_link(video_id) if video_id else None


def web_link(url: str | None) -> str | None:
    """The address to show as a non-YouTube lesson's source: any web link that isn't a video."""
    url = (url or "").strip()
    if url.startswith(("http://", "https://")) and not youtube.video_id_from_url(url):
        return url
    return None


def find_source_links(folder: Path, titles: set[str]) -> dict[str, str]:
    """The page each podcast lesson came from, from the folder's episode list."""
    links: dict[str, str] = {}
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    for episode_id, url in _episodes_in_order(folder):
        if names.get(episode_id) in titles and (link := web_link(url)):
            links[names[episode_id]] = link
    return links


def find_links(folder: Path, titles: set[str]) -> dict[str, str]:
    """The YouTube link of each lesson, from the folder's episode list.

    A folder made by this tool has episodes.txt (each video's link) and filenames.json (which
    video each name belongs to). Older folders have playlist_episodes.txt, whose titles are
    the names without the characters a file name can't hold, and rename_map.json, which says
    how long ones were shortened.
    """
    links: dict[str, str] = {}
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    for episode_id, url in _episodes_in_order(folder):
        # Only a YouTube video has a video link; a podcast's page link comes from find_source_links.
        if names.get(episode_id) in titles and youtube.video_id_from_url(url) == episode_id:
            links[names[episode_id]] = youtube.watch_link(episode_id)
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


def _pairs_in(folder: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """The audio and SRT files of a folder, by name: from its bulk folder, or one folder each."""
    bulk = folder / BULK_FOLDER
    if bulk.is_dir():
        return (
            {p.stem: p for p in sorted(bulk.iterdir()) if p.suffix in AUDIO_SUFFIXES},
            {p.stem: p for p in sorted(bulk.glob("*.srt"))},
        )
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    if not names:
        raise WorkflowError(f"{folder} is not a folder made by a playlist or batch run.")
    audio: dict[str, Path] = {}
    subtitles: dict[str, Path] = {}
    for stem in names.values():
        for files, suffixes in ((audio, AUDIO_SUFFIXES), (subtitles, (".srt",))):
            for suffix in suffixes:
                if (folder / stem / f"{stem}{suffix}").is_file():
                    files[stem] = folder / stem / f"{stem}{suffix}"
                    break
    return audio, subtitles


def find_lessons(folder: Path) -> tuple[list[Lesson], list[str]]:
    """The audio/SRT pairs of a playlist or batch folder, in order, and notes on files left out."""
    if load_pending(folder / EXTRAS_FOLDER / PENDING_FILE):
        raise WorkflowError(
            "Some files in this folder have not been given their final names yet. "
            "Run the same download command again to finish, then upload."
        )
    audio, subtitles = _pairs_in(folder)
    notes = [f"{stem}: no subtitles, left out" for stem in audio if stem not in subtitles]
    notes += [f"{stem}: no audio, left out" for stem in subtitles if stem not in audio]
    # Playlist order, from episodes.txt; files it doesn't list come last, alphabetically.
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    order = [episode_id for episode_id, _ in _episodes_in_order(folder)]
    rank = {names.get(episode_id): i for i, episode_id in enumerate(order)}
    # An episode that was split is uploaded as its parts, in order, each with the episode's link.
    split = splitting.parts_of(folder, names.values())
    whole: dict[str, str] = {}  # a part's title: the episode it is a part of
    place: dict[str, int] = {}  # a part's title: its number
    for stem, parts in split.items():
        audio.pop(stem, None)
        subtitles.pop(stem, None)
        for number, part in enumerate(parts):
            audio[part.title], subtitles[part.title] = part.audio, part.subtitles
            whole[part.title], place[part.title] = stem, number
    stems = sorted(
        (s for s in audio if s in subtitles),
        key=lambda s: (rank.get(whole.get(s, s), len(rank)), place.get(s, 0), s),
    )
    episodes = {whole.get(stem, stem) for stem in stems}
    links = find_links(folder, episodes)
    pages = find_source_links(folder, episodes)
    return _lessons(stems, audio, subtitles, links, pages, whole, notes), notes


def _lessons(
    stems: list[str],
    audio: dict[str, Path],
    subtitles: dict[str, Path],
    links: dict[str, str],
    pages: dict[str, str],
    whole: dict[str, str],
    notes: list[str],
) -> list[Lesson]:
    """The lessons for these names, in order; a note says why any is left out."""
    lessons = []
    for stem in stems:
        episode = whole.get(stem, stem)
        if audio[stem].stat().st_size > MAX_AUDIO_BYTES:
            notes.append(
                f"{stem}: audio is over {MAX_AUDIO_BYTES // MIB} MB, which LingQ does not accept "
                f"(the split command makes it into parts)"
            )
        elif naming.byte_size(stem) > naming.MAX_NAME_BYTES:
            notes.append(f"{stem}: name is over {naming.MAX_NAME_BYTES} bytes, left out")
        else:
            lessons.append(
                Lesson(stem, audio[stem], subtitles[stem], links.get(episode), pages.get(episode))
            )
    return lessons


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
    short = naming.shorten_title(lesson.title, naming.MAX_NAME_BYTES - naming.byte_size(suffix))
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
        return lingq_api.send_import(key, target.language, target.course_id, target.title, lessons)
    except RequestTooLargeError as exc:
        raise WorkflowError(
            f"{exc} Lower upload_request_mb under [limits] in config.ini, or pass "
            "--request-mb, and run it again; lessons already sent are skipped."
        ) from exc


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
        lingq_api.set_lesson_title(key, target.language, lesson_id, lesson.title)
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
    lessons = lingq_api.list_course_lessons(key, target.language, target.course_id)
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
        lingq_api.pause(wait)
        try:
            lessons = lingq_api.list_course_lessons(key, target.language, target.course_id)
        except WorkflowError:
            return lessons  # keep the last good look
    return lessons  # still changing after the last wait: use what is there


def _stale_in_library(key: str, language: str, expected: dict[int, str]) -> dict[int, str]:
    """The lessons whose title in LingQ's library listing is not the expected one."""
    shown = lingq_api.library_titles(key, language, set(expected))
    # A lesson the listing doesn't show at all can't be checked, so it isn't called stale.
    return {i: t for i, t in expected.items() if i in shown and not same_title(shown[i], t)}


def _wait_for_library(key: str, language: str, expected: dict[int, str]) -> dict[int, str]:
    """Wait for the library listing to show the expected titles; return those it doesn't."""
    waited = 0.0
    while True:
        stale = _stale_in_library(key, language, expected)
        if not stale or waited >= LIBRARY_WAIT_SECONDS:
            return stale
        lingq_api.pause(LIBRARY_POLL_SECONDS)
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
            lingq_api.set_lesson_title(key, target.language, lesson_id, nudged_title)
            lingq_api.pause(LIBRARY_NUDGE_SECONDS)
            lingq_api.set_lesson_title(key, target.language, lesson_id, title)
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


def _lock_patience() -> lingq_api.LockPatience:
    """The waiting a step may do for lessons LingQ is still working on, shared by all of them."""
    return lingq_api.LockPatience(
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
                lingq_api.set_video_link(
                    key, target.language, lesson_id, job.lesson.link or "", patience
                )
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
                lingq_api.set_source_link(
                    key, target.language, lesson_id, job.lesson.source_url or "", patience
                )
            added += 1
        except WorkflowError as exc:
            print(f"  LINK NOT ADDED: {job.lesson.title}: {exc}", flush=True)
            result.failed.append((job.lesson.title, f"link not added: {exc}"))
            if not job.problem and job.ids and not isinstance(exc, lingq_api.LockedError):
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
        lingq_api.list_course_lessons(key, target.language, target.course_id)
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
