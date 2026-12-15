"""Sending a bulk folder's MP3/SRT pairs to LingQ as the lessons of a course.

This does what LingQ's "Lessons in Bulk" import page does: one request holds the audio and
subtitle files of several lessons, and a JSON list says which files belong to which lesson.
The request is signed with your LingQ API key (an environment variable or config.ini; it is
never written anywhere by this program).

The format of the request was read from LingQ's public web page, not from documentation, so
it can change. Lessons that were uploaded are recorded in Extras/lingq_upload.json, and a
later run skips them.
"""

from __future__ import annotations

import io
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib import error, parse, request

from . import names as naming
from .errors import WorkflowError
from .files import BULK_FOLDER, EXTRAS_FOLDER, read_saved_json, write_json
from .renaming import PENDING_FILE, load_pending

API_KEY_VARIABLE = "LINGQ_API_KEY"
BASE_URL_VARIABLE = "LINGQ_API_BASE"  # only for tests: where requests are sent
DEFAULT_BASE_URL = "https://www.lingq.com"
UPLOAD_FILE = "lingq_upload.json"
MAX_FILE_BYTES = 200 * 1024 * 1024  # LingQ's page refuses audio files larger than this
MIB = 1024 * 1024
# LingQ's servers refuse a request of about 200 MiB or more (found by testing: 202 MB went
# through, 228 MB got HTTP 413), so requests are kept a little under that.
DEFAULT_REQUEST_MB = 195
LINGQ_LIMIT_MB = 200
TIMEOUT_SECONDS = 600
MAX_COURSE_TITLE_BYTES = naming.MAX_NAME_BYTES  # a guess: the page limits lesson titles to 60


@dataclass(frozen=True)
class Lesson:
    """One MP3/SRT pair: its title is the file name without the extension."""

    title: str
    audio: Path
    subtitles: Path

    @property
    def size(self) -> int:
        return self.audio.stat().st_size + self.subtitles.stat().st_size


@dataclass
class Plan:
    """What an upload would do."""

    language: str
    course_id: int | None
    course_title: str
    batches: list[list[tuple[int, Lesson]]]  # lessons with their position in the course
    already_uploaded: int = 0
    remaining: int = 0  # lessons left for a later run because of the limit
    skipped: list[str] = field(default_factory=list)  # reasons a file was left out


def lingq_language(folder_language: str) -> str:
    """LingQ's code for a language: the base code, such as pt for pt-br."""
    return folder_language.lower().split("-")[0]


def default_course_title(folder: Path) -> str:
    """A course title from a folder's name, without the video or playlist ID after "__"."""
    name = re.sub(r"(__[\w-]+){1,2}$", "", folder.name) or folder.name
    return naming.shorten_title(name, MAX_COURSE_TITLE_BYTES)


def _video_ids_in_order(folder: Path) -> list[str]:
    """Video IDs in playlist order, read from episodes.txt."""
    path = folder / "episodes.txt"
    if not path.is_file():
        return []
    found = re.findall(
        r"^URL:\s*\S*?(?:[?&]v=|youtu\.be/|/shorts/)([\w-]{6,})",
        path.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    return list(dict.fromkeys(found))


def find_lessons(folder: Path) -> tuple[list[Lesson], list[str]]:
    """The MP3/SRT pairs of a bulk folder, in playlist order, and notes on files left out."""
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
    stems = [stem for stem in audio if stem in subtitles]
    names = read_saved_json(folder / EXTRAS_FOLDER / "filenames.json")
    order = enumerate(_video_ids_in_order(folder))
    rank = {names.get(video_id): index for index, video_id in order}
    stems.sort(key=lambda stem: (rank.get(stem, len(rank)), stem))
    lessons = []
    for stem in stems:
        if audio[stem].stat().st_size > MAX_FILE_BYTES:
            notes.append(f"{stem}: audio is over 200 MB, which LingQ does not accept")
        elif naming.byte_size(stem) > naming.MAX_NAME_BYTES:
            notes.append(f"{stem}: name is over {naming.MAX_NAME_BYTES} bytes, left out")
        else:
            lessons.append(Lesson(stem, audio[stem], subtitles[stem]))
    return lessons, notes


def make_batches(
    lessons: list[tuple[int, Lesson]], max_bytes: int
) -> list[list[tuple[int, Lesson]]]:
    """Group lessons into requests, each as many lessons as fit in max_bytes."""
    batches: list[list[tuple[int, Lesson]]] = []
    size = 0
    for item in lessons:
        if not batches or size + item[1].size > max_bytes:
            batches.append([])
            size = 0
        batches[-1].append(item)
        size += item[1].size
    return batches


def make_plan(
    folder: Path,
    *,
    language: str | None,
    course: int | None,
    title: str | None,
    limit: int | None = None,
    request_bytes: int = DEFAULT_REQUEST_MB * MIB,
) -> tuple[Plan, dict[str, Any]]:
    """Work out what to upload, and return it with the record of earlier uploads."""
    lessons, notes = find_lessons(folder)
    record = read_saved_json(folder / EXTRAS_FOLDER / UPLOAD_FILE)
    saved_language = read_saved_json(folder / EXTRAS_FOLDER / "folder.json").get("language")
    code = language or record.get("language") or saved_language
    if not code:
        raise WorkflowError("Cannot tell the folder's language; pass --language.")
    code = lingq_language(str(code))
    saved_course = record.get("course")
    if title and saved_course and not course:
        raise WorkflowError(
            f"This folder already has lessons in LingQ course {saved_course}; "
            "--title only names a new course."
        )
    course_id = course or saved_course
    if record.get("language") and record["language"] != code:
        raise WorkflowError(
            f"This folder was uploaded as {record['language']}, not {code}. "
            "Use the language it was uploaded with."
        )
    if title:
        course_title = naming.shorten_title(title, MAX_COURSE_TITLE_BYTES)
    else:
        course_title = record.get("course_title") or default_course_title(folder)
    done = record.get("lessons", {})
    todo = []
    for position, lesson in enumerate(lessons, 1):
        if done.get(lesson.title) == course_id and course_id is not None:
            continue
        if lesson.size > request_bytes:
            notes.append(
                f"{lesson.title}: {lesson.size / MIB:.0f} MB is more than one request may hold "
                f"({request_bytes / MIB:.0f} MB), left out"
            )
        else:
            todo.append((position, lesson))
    remaining = max(len(todo) - limit, 0) if limit else 0
    todo = todo[:limit] if limit else todo
    plan = Plan(
        language=code,
        course_id=course_id,
        course_title=course_title,
        batches=make_batches(todo, request_bytes),
        already_uploaded=len(lessons) - len(todo) - remaining,
        remaining=remaining,
        skipped=notes,
    )
    return plan, record


class _Body(io.RawIOBase):
    """A multipart request body that reads files as it is sent, not all at once."""

    def __init__(self, fields: list[tuple[str, str]], files: list[Path]) -> None:
        self.boundary = uuid.uuid4().hex
        self._chunks: list[bytes | Path] = []
        for name, value in fields:
            self._chunks.append(
                f'--{self.boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{value}\r\n".encode()
            )
        for path in files:
            kind = "audio/mpeg" if path.suffix == ".mp3" else "application/x-subrip"
            self._chunks.append(
                f'--{self.boundary}\r\nContent-Disposition: form-data; name="files"; '
                f'filename="{path.name}"\r\nContent-Type: {kind}\r\n\r\n'.encode()
            )
            self._chunks.append(path)
            self._chunks.append(b"\r\n")
        self._chunks.append(f"--{self.boundary}--\r\n".encode())
        self.length = sum(
            chunk.stat().st_size if isinstance(chunk, Path) else len(chunk)
            for chunk in self._chunks
        )
        self._index = 0
        self._handle: Any = None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while self._index < len(self._chunks):
            chunk = self._chunks[self._index]
            if isinstance(chunk, Path):
                if self._handle is None:
                    self._handle = chunk.open("rb")
                data = self._handle.read(len(buffer))
                if not data:
                    self._handle.close()
                    self._handle = None
                    self._index += 1
                    continue
            else:
                data, self._chunks[self._index] = chunk[: len(buffer)], chunk[len(buffer) :]
                if not self._chunks[self._index]:
                    self._index += 1
                if not data:
                    continue
            buffer[: len(data)] = data
            return len(data)
        return 0

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
        super().close()


def base_url() -> str:
    """Where requests go: LingQ, unless a test points the tool at a local server."""
    url = os.environ.get(BASE_URL_VARIABLE, DEFAULT_BASE_URL).rstrip("/")
    host = parse.urlsplit(url)
    if host.scheme != "https" and host.hostname not in ("localhost", "127.0.0.1"):
        raise WorkflowError(f"{BASE_URL_VARIABLE} must be an https address (or localhost)")
    return url


def find_api_key(from_settings: str | None) -> str:
    """The API key: the environment variable first, then config.ini."""
    key = (os.environ.get(API_KEY_VARIABLE) or from_settings or "").strip()
    if not key:
        raise WorkflowError(
            f"No LingQ API key. Set the {API_KEY_VARIABLE} environment variable, or add "
            "'api_key = ...' under [lingq] in config.ini."
        )
    return key


def _readable(text: str) -> str:
    """A reply's text for a message: without HTML tags, and short."""
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())[:200]


def send_batch(
    key: str,
    language: str,
    course_id: int | None,
    course_title: str,
    batch: list[tuple[int, Lesson]],
) -> dict[str, Any]:
    """Send one request of lessons; return LingQ's reply."""
    files: list[Path] = []
    lessons = []
    for position, lesson in batch:
        lessons.append(
            {"pos": position, "title": lesson.title, "files": [len(files), len(files) + 1]}
        )
        files += [lesson.audio, lesson.subtitles]
    fields = [
        ("lessons", json.dumps(lessons, ensure_ascii=False)),
        ("status", "private"),
        ("save", "true"),
        ("saved", "true"),
    ]
    target = ("collection", str(course_id)) if course_id else ("collection_title", course_title)
    fields.insert(0, target)
    body = _Body(fields, files)
    req = request.Request(
        f"{base_url()}/api/v3/{parse.quote(language)}/collections/import/",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Token {key}",
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={body.boundary}",
            "Content-Length": str(body.length),
            "User-Agent": "immersion-extract",
        },
    )
    size = f"{len(batch)} lessons, {body.length / MIB:.0f} MB"
    too_large = (
        f"This request ({size}) was too large for LingQ, which refuses requests of about "
        f"{LINGQ_LIMIT_MB} MB or more. Lower upload_request_mb under [limits] in "
        f"config.ini, or pass --request-mb, and run it again; lessons already sent are skipped."
    )
    try:
        with request.urlopen(req, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            text = response.read().decode("utf-8", errors="replace")
    except error.HTTPError as exc:
        detail = _readable(exc.read().decode("utf-8", errors="replace"))
        if exc.code in (401, 403):
            raise WorkflowError(
                f"LingQ refused the API key (HTTP {exc.code}). Check {API_KEY_VARIABLE}."
            ) from exc
        if exc.code == 413:
            raise WorkflowError(too_large) from exc
        raise WorkflowError(f"LingQ rejected the upload (HTTP {exc.code}): {detail}") from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (BrokenPipeError, ConnectionResetError)):
            raise WorkflowError(
                f"LingQ closed the connection while the request was being sent. {too_large}"
            ) from exc
        raise WorkflowError(f"Could not reach LingQ: {reason}") from exc
    finally:
        body.close()
    try:
        reply = json.loads(text)
        if not isinstance(reply, dict):
            raise ValueError("not an object")
    except ValueError as exc:
        raise WorkflowError(f"LingQ's reply was not understood: {text[:200]!r}") from exc
    return reply


def _outcomes(reply: dict[str, Any], batch: list[tuple[int, Lesson]]) -> list[str | None]:
    """For each lesson sent: None if LingQ accepted it, else why it did not.

    Replies are matched to lessons by order when they list as many as were sent, else by title.
    """
    returned = reply.get("lessons")
    returned = returned if isinstance(returned, list) else []
    if len(returned) == len(batch):
        matched = returned
    else:
        by_title = {str(item.get("title")): item for item in returned if isinstance(item, dict)}
        matched = [by_title.get(lesson.title) for _, lesson in batch]
    results: list[str | None] = []
    for item in matched:
        if not isinstance(item, dict):
            results.append("not mentioned in LingQ's reply")
        elif item.get("status") == "error" or item.get("error"):
            results.append(str(item.get("error") or "LingQ reported an error"))
        else:
            results.append(None)
    return results


def run_upload(folder: Path, plan: Plan, record: dict[str, Any], key: str) -> int:
    """Send the planned batches, recording each lesson as it is accepted; return exit status."""
    record_file = folder / EXTRAS_FOLDER / UPLOAD_FILE
    record_file.parent.mkdir(exist_ok=True)  # older folders have none; check before sending
    course_id = plan.course_id
    failed = 0
    for number, batch in enumerate(plan.batches, 1):
        print(f"Batch {number}/{len(plan.batches)}: {len(batch)} lessons", flush=True)
        reply = send_batch(key, plan.language, course_id, plan.course_title, batch)
        new_id = reply.get("collection")
        if isinstance(new_id, dict):
            new_id = new_id.get("id")
        if course_id is None:
            if not isinstance(new_id, int):
                raise WorkflowError(f"LingQ did not say which course it made: {reply!r:.200}")
            course_id = new_id
            print(f"  Created course {course_id}: {plan.course_title}", flush=True)
        record = record | {
            "language": plan.language,
            "course": course_id,
            "course_title": plan.course_title,
        }
        lessons = dict(record.get("lessons", {}))
        for (_, lesson), problem in zip(batch, _outcomes(reply, batch), strict=True):
            if problem is None:
                lessons[lesson.title] = course_id
            else:
                failed += 1
                print(f"  NOT UPLOADED: {lesson.title}: {problem}", flush=True)
        record["lessons"] = lessons
        write_json(record_file, record)
    return 1 if failed else 0
