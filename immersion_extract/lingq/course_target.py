"""Finding the course an upload goes to: its name, its language and the course itself."""

from __future__ import annotations

import re
from pathlib import Path

from .. import limits
from ..errors import WorkflowError
from ..files import (
    EXTRAS_FOLDER,
    read_saved_json,
)
from ..naming import names as naming
from . import api
from .api import NotFoundError
from .models import Target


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
    if naming.byte_size(text) <= limits.MAX_TITLE_BYTES:
        return text
    return naming.shorten_title(text, limits.MAX_TITLE_BYTES)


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
            title, count = api.course_details(key, language, course_id)
        except NotFoundError:
            raise WorkflowError(f"You have no {language} course numbered {course_id}.") from None
        return Target(language, course_id, title, count)
    name = course_title(course_name or "")
    matches = api.find_courses_named(key, language, name)
    if len(matches) > 1:
        listing = "\n".join(f"  {number}  {title}" for number, title in matches[:10])
        raise WorkflowError(
            f"More than one {language} course is named {name!r}; choose one with --course-id:\n"
            f"{listing}"
        )
    if not matches:
        return Target(language, None, name)
    title, count = api.course_details(key, language, matches[0][0])
    return Target(language, matches[0][0], title, count)
