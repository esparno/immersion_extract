"""A local stand-in for LingQ, and the base class for tests that upload to it."""

import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse

from helpers import FakeToolsTestCase

from lingq_videos.upload import RECORD_FILE

KEY = "test-key-1234567890abcdef"
COURSE_ID = 777


def parse_multipart(content_type, body):
    """Split a multipart body into (name, filename or None, bytes) parts."""
    boundary = content_type.split("boundary=")[1].encode()
    parts = []
    for raw in body.split(b"--" + boundary)[1:-1]:
        head, _, data = raw.lstrip(b"\r\n").partition(b"\r\n\r\n")
        data = data[:-2] if data.endswith(b"\r\n") else data
        text = head.decode("utf-8")
        name = text.split('name="')[1].split('"')[0]
        filename = text.split('filename="')[1].split('"')[0] if 'filename="' in text else None
        parts.append((name, filename, data))
    return parts


class FakeLingQ:
    """A local server that records the import requests it gets and answers like LingQ."""

    def __init__(self):
        self.requests = []
        self.gets = []  # (path, Authorization) of each GET
        self.courses = [
            (3005692, "test upload course"),
            (3005055, "El Colmex: conocimiento, ciencia y cultura"),
            (3005710, "Venezuela. Revolución bolivariana"),
            (2954961, "Quick Imports"),
            (2954962, "Quick Imports 2"),
        ]
        self.page_size = 2  # the stand-in pages its lists, whatever size is asked for
        self.lessons = []  # what has been imported: {"id", "course", "title", "patch"}
        self.patch_status = 200
        self.patches = []  # (lesson id, body) of each update request
        self.lose_updates = 0  # how many updates to accept and then forget
        self.status = 200
        self.failing = {}  # lesson title: the error LingQ reports for it
        self.error_body = b'{"detail": "no"}'
        self.reply_text = None  # when set, sent as the reply to an import instead of the usual
        self.delay = 0.0  # seconds the stand-in takes to answer
        self.in_flight = 0
        self.most_in_flight = 0
        self.lock = threading.Lock()
        self.course_id = COURSE_ID
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.gets.append((self.path, self.headers.get("Authorization")))
                if owner.status != 200:
                    self.send_response(owner.status)
                    self.end_headers()
                    return
                split = parse.urlsplit(self.path)
                detail = re.fullmatch(r"/api/v3/[^/]+/lessons/(\d+)/", split.path)
                if detail:  # one lesson, as the update has left it
                    merged = {}
                    for lesson_id, body, _ in owner.patches:
                        if lesson_id == int(detail[1]) and not body.get("_lost"):
                            merged |= body
                    reply = {
                        "id": int(detail[1]),
                        "originalUrl": merged.get("originalUrl"),
                        "videoUrl": merged.get("video"),
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(reply).encode())
                    return
                query = parse.parse_qs(split.query)
                page = int(query.get("page", ["1"])[0])
                start = (page - 1) * owner.page_size
                lesson_list = re.search(r"/collections/(\d+)/lessons/", split.path)
                if lesson_list:
                    mine = [x for x in owner.lessons if x["course"] == int(lesson_list[1])]
                    rows = [(x["id"], x["title"]) for x in mine]
                else:
                    rows = owner.courses
                shown = rows[start : start + owner.page_size]
                reply = {
                    "count": len(rows),
                    "next": "more" if start + owner.page_size < len(rows) else None,
                    "results": [{"id": i, "title": t, "imageUrl": None} for i, t in shown],
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            def do_PATCH(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                lesson_id = int(re.search(r"/lessons/(\d+)/", self.path)[1])
                if owner.lose_updates > 0:
                    owner.lose_updates -= 1
                    body = body | {"_lost": True}
                owner.patches.append((lesson_id, body, self.headers.get("Authorization")))
                self.send_response(owner.patch_status)
                self.end_headers()
                self.wfile.write(b"{}")

            def do_POST(self):
                with owner.lock:
                    owner.in_flight += 1
                    owner.most_in_flight = max(owner.most_in_flight, owner.in_flight)
                body = self.rfile.read(int(self.headers["Content-Length"]))
                time.sleep(owner.delay)
                parts = parse_multipart(self.headers["Content-Type"], body)
                fields = {n: d.decode() for n, f, d in parts if f is None}
                files = [(f, d) for n, f, d in parts if f is not None]
                owner.requests.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "fields": fields,
                        "lessons": json.loads(fields["lessons"]),
                        "files": files,
                    }
                )
                if owner.status != 200:
                    with owner.lock:
                        owner.in_flight -= 1
                    if owner.status == "drop":  # hang up without answering
                        self.close_connection = True
                        return
                    self.send_response(owner.status)
                    self.end_headers()
                    self.wfile.write(owner.error_body)
                    return
                lessons = []
                for item in json.loads(fields["lessons"]):
                    lesson = {"title": item["title"], "status": "success"}
                    if item["title"] in owner.failing:
                        lesson |= {"status": "error", "error": owner.failing[item["title"]]}
                    lessons.append(lesson)
                for lesson in lessons:
                    if lesson["status"] != "error":
                        owner.lessons.append(
                            {
                                "id": 48000000 + len(owner.lessons),
                                "course": owner.course_id
                                if "collection_title" in fields
                                else int(fields["collection"]),
                                "title": lesson["title"],
                            }
                        )
                reply = owner.reply_text or json.dumps(
                    {"collection": owner.course_id, "lessons": lessons}
                )
                with owner.lock:
                    owner.in_flight -= 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(reply.encode())

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# Lessons here are 42 to 44 bytes, so a request of this many megabytes holds two of them.
TWO_PER_REQUEST = "0.0001"


def make_bulk_folder(folder, stems, language="es"):
    """Make a finished bulk folder with a small MP3/SRT pair for each stem, in playlist order.

    Video IDs are vid000, vid001... and each lesson's text says which lesson it belongs to.
    """
    bulk, extras = folder / "LingQ_Bulk_Import", folder / "Extras"
    bulk.mkdir(parents=True, exist_ok=True)
    extras.mkdir(exist_ok=True)
    (extras / "folder.json").write_text(json.dumps({"language": language}))
    names = {f"vid{i:03d}": stem for i, stem in enumerate(stems)}
    (extras / "filenames.json").write_text(json.dumps(names), encoding="utf-8")
    (folder / "episodes.txt").write_text(
        "\n\n".join(
            f"Title: {stem}\nURL: https://www.youtube.com/watch?v={video_id}"
            for video_id, stem in names.items()
        )
        + "\n",
        encoding="utf-8",
    )
    for stem in stems:
        (bulk / f"{stem}.mp3").write_bytes(f"audio of {stem}".encode())
        (bulk / f"{stem}.srt").write_text(f"subtitles of {stem}", encoding="utf-8")
    return folder


class UploadTestCase(FakeToolsTestCase):
    def setUp(self):
        super().setUp()
        self.lingq = FakeLingQ()
        self.addCleanup(self.lingq.close)
        self.env["LINGQ_API_BASE"] = self.lingq.url
        self.env["LINGQ_API_KEY"] = KEY
        self.folder = self.root / "Mi Lista__PLX"

    def make_folder(self, stems, language="es", folder=None):
        """A finished bulk folder with a pair for each stem, in playlist order."""
        return make_bulk_folder(folder or self.folder, stems, language)

    def upload(self, *args, expect=0):
        result = subprocess.run(
            [*self.command, "upload", *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        self.assertNotIn(KEY, result.stdout + result.stderr)
        return result

    def record(self, folder=None):
        return self.read_json((folder or self.folder) / "Extras" / RECORD_FILE)

    def titles(self, request):
        return [item["title"] for item in request["lessons"]]
