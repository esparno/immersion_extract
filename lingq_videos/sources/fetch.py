"""Plain HTTP requests for podcast feeds, Apple's public lookup and audio files."""

from __future__ import annotations

import json
from pathlib import Path
from collections.abc import Callable
from typing import Any
from urllib import error, parse
from urllib.request import Request, urlopen

from ..errors import WorkflowError

USER_AGENT = "immersion-extract"
TIMEOUT_SECONDS = 60
AUDIO_TIMEOUT_SECONDS = 120  # for each wait on the server while an audio file comes in
CHUNK_BYTES = 1024 * 1024


class AccessDeniedError(WorkflowError):
    """The server wants a login for this address (HTTP 401 or 403)."""


def _open(url: str, timeout: float, extra_headers: dict[str, str] | None = None) -> Any:
    """Open an http or https address; failures become WorkflowErrors."""
    if parse.urlsplit(url).scheme not in ("http", "https"):
        raise WorkflowError(f"Not a web address: {url}")
    request = Request(url, headers={"User-Agent": USER_AGENT, **(extra_headers or {})})
    try:
        return urlopen(request, timeout=timeout)  # noqa: S310
    except error.HTTPError as exc:
        exc.close()  # the error is also a response, and holds a connection
        if exc.code in (401, 403):
            raise AccessDeniedError(f"{url} needs a login (HTTP {exc.code})") from exc
        raise WorkflowError(f"{url} answered with HTTP {exc.code}") from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise WorkflowError(f"Could not reach {url}: {getattr(exc, 'reason', exc)}") from exc


def get_bytes(url: str, timeout: float = TIMEOUT_SECONDS) -> bytes:
    """The body of a web address."""
    with _open(url, timeout) as response:
        return response.read()


def get_start(url: str, size: int, timeout: float = TIMEOUT_SECONDS) -> bytes:
    """The first bytes of a web address; the rest is not read (a server that doesn't take a
    range may still start sending it, which is dropped)."""
    with _open(url, timeout, {"Range": f"bytes=0-{size - 1}"}) as response:
        return response.read(size)


def get_json(url: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    """A web address that answers with JSON."""
    try:
        return json.loads(get_bytes(url, timeout))
    except ValueError as exc:
        raise WorkflowError(f"{url} did not answer with JSON") from exc


def download(
    url: str,
    destination: Path,
    check: Callable[[int | None, str], None] | None = None,
    check_start: Callable[[bytes], None] | None = None,
) -> int:
    """Save a web address to a file, following redirects. Returns the size in bytes.

    The file is written under another name and renamed when complete, so an interrupted
    download never leaves a file that looks finished. `check` is given the size the server
    announces (None if it doesn't) and its kind of content, before any audio is read, and can
    refuse the download by raising an error. `check_start` is given the first bytes that
    arrive and can refuse in the same way, so a wrong kind of file is dropped at once.
    """
    partial = destination.with_name(destination.name + ".part")
    size = 0
    try:
        with _open(url, AUDIO_TIMEOUT_SECONDS) as response, partial.open("wb") as handle:
            if check:
                announced = response.headers.get("Content-Length", "")
                check(
                    int(announced) if announced.isdigit() else None,
                    response.headers.get("Content-Type", ""),
                )
            while chunk := response.read(CHUNK_BYTES):
                if check_start and not size:
                    check_start(chunk)
                handle.write(chunk)
                size += len(chunk)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(destination)
    return size
