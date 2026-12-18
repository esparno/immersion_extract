"""Talking to LingQ's web service: the API key, courses, lessons and the bulk import request.

Everything here is a plain HTTPS request with the API key in an Authorization header. The
import request has the format of LingQ's own "Lessons in Bulk" page, which was read from the
page's code, not from documentation, so LingQ can change it.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable
from typing import Any
from urllib import error, parse
from urllib.request import Request, urlopen

from ..errors import WorkflowError

API_KEY_VARIABLE = "LINGQ_API_KEY"
BASE_URL_VARIABLE = "LINGQ_API_BASE"  # only for tests: where requests are sent
DEFAULT_BASE_URL = "https://www.lingq.com"
LINGQ_LIMIT_MB = 200  # LingQ's servers refuse requests of about this size (HTTP 413)
IMPORT_TIMEOUT_SECONDS = 600  # an import request can carry hundreds of megabytes
TIMEOUT_SECONDS = 60
MAX_PAGES = 50  # a stop, in case LingQ never says a list has ended
LINK_WAITS = (0.0, 1.0, 3.0, 8.0)  # seconds before each try at putting a video on a lesson
LOCK_WAITS = (2.0, 4.0, 8.0, 16.0, 30.0)  # seconds before each new try at a locked lesson
LOCK_PATIENCE_SECONDS = 300.0  # in all, how long a step waits for lessons LingQ is working on
LIBRARY_PAGES = 10  # pages of 100 lessons to look through for a lesson in the library listing
AUDIO_KINDS = {".mp3": "audio/mpeg", ".m4a": "audio/x-m4a"}  # what is said of each audio file
WAIT_SCALE_VARIABLE = "LINGQ_WAIT_SCALE"  # tests set this to 0 so waiting takes no time


class RequestTooLargeError(WorkflowError):
    """LingQ refused an import request, or hung up on it, because it was too big."""


class LockPatience:
    """How long a step is still willing to wait for lessons LingQ is working on.

    It is shared by all the lessons of the step, so one lesson that never unlocks can't hold up
    a whole run: when it is used up, each remaining lesson gets one try and is then reported.
    """

    def __init__(
        self,
        seconds: float = LOCK_PATIENCE_SECONDS,
        notice: Callable[[float, float], None] | None = None,
    ) -> None:
        self.seconds = seconds
        self.notice = notice  # told how long this wait is, and how much waiting is left after it

    def wait(self, tries: int) -> bool:
        """Wait before another try at a locked lesson; False if the patience is used up."""
        seconds = LOCK_WAITS[min(tries, len(LOCK_WAITS) - 1)]
        if seconds > self.seconds:
            return False
        self.seconds -= seconds
        if self.notice:
            self.notice(seconds, self.seconds)
        pause(seconds)
        return True


class LockedError(WorkflowError):
    """LingQ is still working on a lesson (for example reading its text) and won't change it yet."""


class NotFoundError(WorkflowError):
    """LingQ has no such thing (HTTP 404), for example a course number that doesn't exist."""


@dataclass(frozen=True)
class CourseLesson:
    """A lesson that is already in a course."""

    id: int
    title: str
    video: str | None  # its YouTube link, if it has one


def pause(seconds: float) -> None:
    """Wait for LingQ to catch up. (LINGQ_WAIT_SCALE shortens or removes every wait.)"""
    time.sleep(seconds * float(os.environ.get(WAIT_SCALE_VARIABLE, "1")))


def base_url() -> str:
    """Where requests go: LingQ, unless a test points the tool at a local server."""
    url = os.environ.get(BASE_URL_VARIABLE, DEFAULT_BASE_URL).rstrip("/")
    parts = parse.urlsplit(url)
    local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
    if parts.scheme != "https" and not local:
        raise WorkflowError(f"{BASE_URL_VARIABLE} must be an https address (or http://localhost)")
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


def _is_locked(body: str) -> bool:
    """True if a reply says the lesson is locked while LingQ processes it."""
    try:
        reply = json.loads(body)
    except ValueError:
        return False
    return isinstance(reply, dict) and reply.get("errorType") == "locked"


def _http_error(exc: error.HTTPError, doing: str) -> WorkflowError:
    """An error reply from LingQ as a message ("doing" says what was being asked)."""
    if exc.code in (401, 403):
        return WorkflowError(
            f"LingQ refused the API key (HTTP {exc.code}). Check {API_KEY_VARIABLE}."
        )
    if exc.code == 404:
        return NotFoundError(f"LingQ could not find what {doing} asked for (HTTP 404)")
    body = exc.read().decode("utf-8", errors="replace")
    if exc.code == 400 and _is_locked(body):
        return LockedError(f"LingQ is still working on the lesson ({_readable(body)})")
    detail = _readable(body)
    return WorkflowError(f"LingQ rejected {doing} (HTTP {exc.code}): {detail}")


def _send(request: Request, doing: str, timeout: int = TIMEOUT_SECONDS) -> str:
    """Send a request and return the reply's text; failures become WorkflowErrors."""
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.read().decode("utf-8", errors="replace")
    except error.HTTPError as exc:
        raise _http_error(exc, doing) from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise WorkflowError(f"Could not reach LingQ: {getattr(exc, 'reason', exc)}") from exc


def _headers(key: str, **more: str) -> dict[str, str]:
    """The headers every request carries."""
    return {
        "Authorization": f"Token {key}",
        "Accept": "application/json",
        "User-Agent": "immersion-extract",
        **more,
    }


def _parse_object(text: str) -> dict[str, Any]:
    """A reply that should be a JSON object."""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise WorkflowError(f"LingQ's reply was not understood: {text[:200]!r}")
    return value


def get_json(key: str, path: str) -> dict[str, Any]:
    """Read something from LingQ (GET)."""
    request = Request(f"{base_url()}{path}", headers=_headers(key))
    return _parse_object(_send(request, "the request"))


def patch_json(key: str, path: str, body: dict[str, Any]) -> None:
    """Change something on LingQ (PATCH, with a JSON body)."""
    request = Request(
        f"{base_url()}{path}",
        data=json.dumps(body).encode(),
        method="PATCH",
        headers=_headers(key, **{"Content-Type": "application/json"}),
    )
    _send(request, "the update")


def _list_results(key: str, path: str, query: str) -> list[dict[str, Any]]:
    """Every entry of one of LingQ's paged lists."""
    results: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        reply = get_json(key, f"{path}?page={page}&page_size=100&{query}")
        results += [i for i in reply.get("results") or [] if isinstance(i, dict)]
        if not reply.get("next"):
            break
    return results


def list_courses(key: str, language: str) -> list[tuple[int, str]]:
    """Your courses in a language as (id, title), most recently used first."""
    results = _list_results(
        key, f"/api/v3/{parse.quote(language)}/collections/my/", "sort=recentUsed"
    )
    return [(c["id"], str(c.get("title") or "")) for c in results if isinstance(c.get("id"), int)]


def find_courses_named(key: str, language: str, name: str) -> list[tuple[int, str]]:
    """Your courses whose title is exactly this name, ignoring capitals and outer spaces."""
    wanted = " ".join(name.split()).casefold()
    return [c for c in list_courses(key, language) if " ".join(c[1].split()).casefold() == wanted]


def course_details(key: str, language: str, course_id: int) -> tuple[str, int]:
    """A course's title and how many lessons it has; NotFoundError if there is no such course."""
    base = f"/api/v3/{parse.quote(language)}/collections/{course_id}/"
    title = str(get_json(key, base).get("title") or "")
    count = get_json(key, f"{base}lessons/?page=1&page_size=1").get("count")
    return title, count if isinstance(count, int) else 0


def list_course_lessons(key: str, language: str, course_id: int) -> list[CourseLesson]:
    """The lessons of a course, with their YouTube links if they have them."""
    results = _list_results(
        key, f"/api/v3/{parse.quote(language)}/collections/{course_id}/lessons/", "sortBy=pos"
    )
    return [
        CourseLesson(item["id"], str(item.get("title") or ""), item.get("videoUrl") or None)
        for item in results
        if isinstance(item.get("id"), int)
    ]


def library_titles(key: str, language: str, lesson_ids: set[int]) -> dict[int, str]:
    """The titles LingQ's library pages show for these lessons (those it could find).

    LingQ's library pages read their own copy of each title, which can differ from the
    lesson's real one. The listing is newest first, so just-uploaded lessons come early.
    """
    found: dict[int, str] = {}
    for page in range(1, LIBRARY_PAGES + 1):
        reply = get_json(
            key,
            f"/api/v3/{parse.quote(language)}/search/"
            f"?shelf=my_lessons&type=content&sortBy=recentlyOpened&page={page}&page_size=100",
        )
        for item in reply.get("results") or []:
            if isinstance(item, dict) and item.get("id") in lesson_ids:
                found[item["id"]] = str(item.get("title") or "")
        if len(found) == len(lesson_ids) or not reply.get("next"):
            break
    return found


def _while_locked(patience: LockPatience, call: Callable[[], Any]) -> Any:
    """Make a request, and make it again after a wait for as long as LingQ says the lesson is
    locked (it is still working on it) and the patience lasts."""
    tries = 0
    while True:
        try:
            return call()
        except LockedError:
            if not patience.wait(tries):
                raise
            tries += 1


def _update_until_kept(
    key: str,
    path: str,
    body: dict[str, Any],
    field: str,
    expected: str,
    what: str,
    patience: LockPatience | None = None,
) -> None:
    """Update a lesson and check that LingQ kept it, sending the update again if it did not.

    LingQ can accept an update and then lose it (a lesson is still being processed just
    after it is imported), so the lesson is read back after each try.
    """
    patience = patience or LockPatience()
    for wait in LINK_WAITS:
        pause(wait)
        _while_locked(patience, lambda: patch_json(key, path, body))
        # LingQ can accept the update and then refuse to show the lesson while it is still
        # working on it, so reading it back waits in the same way.
        if _while_locked(patience, lambda: get_json(key, path)).get(field) == expected:
            return
    raise WorkflowError(f"LingQ did not keep the {what}")


def set_video_link(
    key: str, language: str, lesson_id: int, link: str, patience: LockPatience | None = None
) -> None:
    """Put a YouTube video on a lesson. `video` is what makes LingQ attach the video; the
    other two fields say where it is from."""
    path = f"/api/v3/{parse.quote(language)}/lessons/{lesson_id}/"
    body = {"originalUrl": link, "external_type": "youtube", "video": link}
    _update_until_kept(key, path, body, "videoUrl", link, "video link", patience)


def set_source_link(
    key: str, language: str, lesson_id: int, link: str, patience: LockPatience | None = None
) -> None:
    """Say which web page a lesson came from (no video; for a podcast episode)."""
    path = f"/api/v3/{parse.quote(language)}/lessons/{lesson_id}/"
    _update_until_kept(
        key, path, {"originalUrl": link}, "originalUrl", link, "source link", patience
    )


def set_lesson_title(key: str, language: str, lesson_id: int, title: str) -> None:
    """Change a lesson's title."""
    path = f"/api/v3/{parse.quote(language)}/lessons/{lesson_id}/"
    _update_until_kept(key, path, {"title": title}, "title", title, "title")


class MultipartBody(io.RawIOBase):
    """A multipart/form-data body that reads its files as it is sent, not all at once."""

    def __init__(self, fields: list[tuple[str, str]], files: list[Path]) -> None:
        self.boundary = uuid.uuid4().hex
        self._chunks: list[bytes | Path] = []  # text to send, or a file to read and send
        for name, value in fields:
            self._chunks.append(
                f'--{self.boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{value}\r\n".encode()
            )
        for path in files:
            kind = AUDIO_KINDS.get(path.suffix, "application/x-subrip")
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
        self._index = 0  # the chunk being sent
        self._open_file: Any = None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        """Fill the buffer from the current chunk (text or file), moving on when it runs out."""
        while self._index < len(self._chunks):
            chunk = self._chunks[self._index]
            if isinstance(chunk, Path):
                if self._open_file is None:
                    self._open_file = chunk.open("rb")
                data = self._open_file.read(len(buffer))
                if not data:
                    self._open_file.close()
                    self._open_file = None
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
        if self._open_file is not None:
            self._open_file.close()
        super().close()


def send_import(
    key: str,
    language: str,
    course_id: int | None,
    course_title: str,
    lessons: list[tuple[str, Path, Path]],
) -> dict[str, Any]:
    """Send one import request and return LingQ's reply.

    Each lesson is (title, audio file, subtitle file). The request adds them to the course,
    or makes a new course with that title when there is no ID.

    The lessons are numbered 1, 2, 3... within the request, whatever their place in the
    course. LingQ numbers the lessons it makes that way and looks up titles by number, so
    other numbers can give a lesson another lesson's title. LingQ adds the lessons to the end
    of an existing course in the order sent.
    """
    files: list[Path] = []
    described = []
    for number, (title, audio, subtitles) in enumerate(lessons, 1):
        described.append({"pos": number, "title": title, "files": [len(files), len(files) + 1]})
        files += [audio, subtitles]
    course = ("collection", str(course_id)) if course_id else ("collection_title", course_title)
    body = MultipartBody(
        [
            course,
            ("lessons", json.dumps(described, ensure_ascii=False)),
            ("status", "private"),
            ("save", "true"),
            ("saved", "true"),
        ],
        files,
    )
    request = Request(
        f"{base_url()}/api/v3/{parse.quote(language)}/collections/import/",
        data=body,
        method="POST",
        headers=_headers(
            key,
            **{
                "Content-Type": f"multipart/form-data; boundary={body.boundary}",
                "Content-Length": str(body.length),
            },
        ),
    )
    size = f"{len(lessons)} lessons, {body.length / (1024 * 1024):.0f} MB"
    too_large = (
        f"This request ({size}) was too large for LingQ, which refuses requests of about "
        f"{LINGQ_LIMIT_MB} MB or more."
    )
    try:
        text = _send(request, "the upload", IMPORT_TIMEOUT_SECONDS)
    except WorkflowError as exc:
        cause = exc.__cause__
        if isinstance(cause, error.HTTPError) and cause.code == 413:
            raise RequestTooLargeError(too_large) from exc
        reason = getattr(cause, "reason", cause)
        if isinstance(reason, (BrokenPipeError, ConnectionResetError)):  # hung up mid-upload
            raise RequestTooLargeError(
                f"LingQ closed the connection while the request was being sent. {too_large}"
            ) from exc
        raise
    finally:
        body.close()
    return _parse_object(text)
