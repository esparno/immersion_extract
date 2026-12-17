"""A local stand-in for LingQ, and the base class for tests that upload to it."""

import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse

from helpers import FakeToolsTestCase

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
    """A local server that answers like LingQ and keeps what it is sent, for tests to inspect."""

    def __init__(self):
        self.courses = [
            {"id": 3005692, "title": "test upload course"},
            {"id": 3005055, "title": "El Colmex: conocimiento, ciencia y cultura"},
            {"id": 3005710, "title": "Venezuela. Revolución bolivariana"},
            {"id": 2954961, "title": "Quick Imports"},
            {"id": 2954962, "title": "Quick Imports 2"},
        ]
        self.lessons = []  # {"id", "course", "title", "video"} for each lesson in a course
        self.requests = []  # each import request: path, auth, fields, lessons, files
        self.gets = []  # (path, Authorization) of each GET
        self.patches = []  # (lesson id, body, Authorization) of each update request
        self.next_course_id = COURSE_ID  # the number the next new course gets
        self.page_size = 2  # lists come in pages of this size, whatever size is asked for
        self.status = 200  # what lookups and updates are answered with (not 200: an error)
        self.import_status = 200  # what imports are answered with ("drop": hang up on them)
        self.patch_status = 200
        self.title_update_status = 200  # what updates that change a title are answered with
        self.library_stale_updates = 0  # renames the library listing will not pick up
        self.search_status = 200  # what the library listing is answered with
        self.lose_updates = 0  # how many updates to accept and then forget
        self.locked_updates = 0  # updates to refuse as "locked" (LingQ still reading the text)
        self.locked_reads = 0  # reads of a lesson to refuse in the same way
        self.failing = {}  # lesson title: the error LingQ reports for it
        self.error_body = b'{"detail": "no"}'
        self.reply_text = None  # when set, sent as the reply to an import instead of the usual
        self.title_by_position = False  # LingQ gives lesson N the title that was sent as N
        self.splits = set()  # titles of lessons that LingQ splits into two parts
        self.late_parts = {}  # split title: course listings before its second part appears
        self.waiting_parts = []  # second parts still being made: course, title, listings left
        self.retitled = {}  # sent title: the title LingQ gives the lesson instead
        self.shuffle_reply = False  # answer with the lessons in the other order
        self.delay = 0.0  # seconds an import takes to answer
        self.in_flight = 0
        self.most_in_flight = 0
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body, status=200):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                owner.gets.append((self.path, self.headers.get("Authorization")))
                if owner.status != 200:
                    self.send_response(owner.status)
                    self.end_headers()
                    return
                split = parse.urlsplit(self.path)
                query = parse.parse_qs(split.query)
                page = int(query.get("page", ["1"])[0])
                start = (page - 1) * owner.page_size
                if detail := re.fullmatch(r"/api/v3/[^/]+/lessons/(\d+)/", split.path):
                    if owner.locked_reads > 0:
                        owner.locked_reads -= 1
                        return self.reply({"errorType": "locked", "isLocked": "TOKENIZE_TEXT"}, 400)
                    lesson = owner.lesson(int(detail[1]))
                    return self.reply(
                        {
                            "id": lesson["id"],
                            "title": lesson["title"],
                            "videoUrl": lesson["video"],
                            "originalUrl": lesson.get("source"),
                        }
                    )
                if course := re.fullmatch(r"/api/v3/[^/]+/collections/(\d+)/", split.path):
                    found = owner.course(int(course[1]))
                    return self.reply(found or {}, 200 if found else 404)
                if re.fullmatch(r"/api/v3/[^/]+/search/", split.path):  # the library's listing
                    if owner.search_status != 200:
                        return self.reply({}, owner.search_status)
                    rows = [{"id": x["id"], "title": x["library"]} for x in reversed(owner.lessons)]
                elif listed := re.fullmatch(
                    r"/api/v3/[^/]+/collections/(\d+)/lessons/", split.path
                ):
                    if not owner.course(int(listed[1])):
                        return self.reply({}, 404)
                    if start == 0:  # a new look at the course: parts being made get closer
                        owner.make_waiting_parts(int(listed[1]))
                    rows = [
                        {"id": x["id"], "title": x["title"], "videoUrl": x["video"]}
                        for x in owner.lessons
                        if x["course"] == int(listed[1])
                    ]
                else:
                    rows = [{"id": c["id"], "title": c["title"]} for c in owner.courses]
                shown = rows[start : start + owner.page_size]
                more = start + owner.page_size < len(rows)
                self.reply({"count": len(rows), "next": "more" if more else None, "results": shown})

            def do_PATCH(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                lesson_id = int(re.search(r"/lessons/(\d+)/", self.path)[1])
                owner.patches.append((lesson_id, body, self.headers.get("Authorization")))
                if "title" in body and owner.title_update_status != 200:
                    return self.reply({}, owner.title_update_status)
                if owner.locked_updates > 0:
                    owner.locked_updates -= 1
                    return self.reply({"errorType": "locked", "isLocked": "TOKENIZE_TEXT"}, 400)
                if owner.lose_updates > 0:  # accepted, then forgotten
                    owner.lose_updates -= 1
                else:
                    lesson = owner.lesson(lesson_id)
                    for field in ("title", "video"):
                        if field in body:
                            lesson[field] = body[field]
                    if "originalUrl" in body:
                        lesson["source"] = body["originalUrl"]
                    if "title" in body:
                        if owner.library_stale_updates > 0:  # the library keeps the old title
                            owner.library_stale_updates -= 1
                        else:
                            lesson["library"] = body["title"]
                self.reply({}, owner.patch_status)

            def do_POST(self):
                with owner.lock:
                    owner.in_flight += 1
                    owner.most_in_flight = max(owner.most_in_flight, owner.in_flight)
                body = self.rfile.read(int(self.headers["Content-Length"]))
                time.sleep(owner.delay)
                parts = parse_multipart(self.headers["Content-Type"], body)
                fields = {n: d.decode() for n, f, d in parts if f is None}
                owner.requests.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "fields": fields,
                        "lessons": json.loads(fields["lessons"]),
                        "files": [(f, d) for n, f, d in parts if f is not None],
                    }
                )
                with owner.lock:
                    owner.in_flight -= 1
                if owner.import_status == "drop":  # hang up without answering
                    self.close_connection = True
                    return
                if owner.import_status != 200:
                    self.send_response(owner.import_status)
                    self.end_headers()
                    self.wfile.write(owner.error_body)
                    return
                course_id = owner.course_for(fields)
                sent = json.loads(fields["lessons"])
                sent_titles = {item["pos"]: item["title"] for item in sent}
                lessons = []
                for index, item in enumerate(sent, 1):
                    if owner.title_by_position:  # LingQ's quirk: lesson N gets the title sent as N
                        item = item | {"title": sent_titles.get(index, item["title"])}
                    # The reply numbers the lessons 1, 2, 3... in the order sent, whatever
                    # positions were sent.
                    lesson = {"pos": index, "title": item["title"], "status": "created"}
                    if item["title"] in owner.failing:
                        lesson |= {"status": "error", "error": owner.failing[item["title"]]}
                    elif item["title"] in owner.splits:  # a long lesson becomes two
                        title = item["title"]
                        lesson["id"] = owner.add_lesson(course_id, f"1: {title}")
                        if title in owner.late_parts:  # the second part is made a little later
                            owner.waiting_parts.append(
                                [course_id, f"2: {title}", owner.late_parts[title]]
                            )
                        else:
                            owner.add_lesson(course_id, f"2: {title}")
                    else:  # a lesson can end up under another title than the one it was sent with
                        title = owner.retitled.get(item["title"], item["title"])
                        lesson["id"] = owner.add_lesson(course_id, title)
                    lessons.append(lesson)
                if owner.shuffle_reply:
                    lessons.reverse()
                text = owner.reply_text or json.dumps({"collection": course_id, "lessons": lessons})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        # A short poll interval makes close() quick: it waits for the loop to notice the request.
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def course(self, course_id):
        """The course with this number, or None."""
        return next((c for c in self.courses if c["id"] == course_id), None)

    def lesson(self, lesson_id):
        """The lesson with this number."""
        return next(x for x in self.lessons if x["id"] == lesson_id)

    def add_lesson(self, course_id, title, video=None):
        """Put a lesson in a course, as if it had been imported earlier."""
        lesson = {"id": 48000000 + len(self.lessons), "course": course_id, "title": title}
        self.lessons.append(lesson | {"video": video, "library": title})
        return lesson["id"]

    def make_waiting_parts(self, course_id):
        """Each look at a course brings its unfinished parts a step closer to appearing."""
        for waiting in list(self.waiting_parts):
            if waiting[0] != course_id:
                continue
            if waiting[2] <= 0:
                self.add_lesson(course_id, waiting[1])
                self.waiting_parts.remove(waiting)
            else:
                waiting[2] -= 1

    def course_for(self, fields):
        """The course an import goes to: the one named by number, or a new one made now."""
        if "collection" in fields:
            return int(fields["collection"])
        course_id = self.next_course_id
        self.next_course_id += 1
        self.courses.append({"id": course_id, "title": fields["collection_title"]})
        return course_id

    def titles(self, course_id):
        """The titles of the lessons in a course, in the order they were added."""
        return [x["title"] for x in self.lessons if x["course"] == course_id]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# Lessons here are 42 to 44 bytes, so a request of this many megabytes holds two of them.
TWO_PER_REQUEST = "0.0001"


def make_bulk_folder(folder, stems, language="es", layout="bulk"):
    """Make a finished playlist folder with a small audio/SRT pair for each stem, in order.

    Video IDs are vid000, vid001... and each lesson's text says which lesson it belongs to.
    The bulk layout has the pairs together in LingQ_Bulk_Import; the episode layout has a
    folder for each.
    """
    extras = folder / "Extras"
    extras.mkdir(parents=True, exist_ok=True)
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
        where = folder / "LingQ_Bulk_Import" if layout == "bulk" else folder / stem
        where.mkdir(parents=True, exist_ok=True)
        (where / f"{stem}.mp3").write_bytes(f"audio of {stem}".encode())
        (where / f"{stem}.srt").write_text(f"subtitles of {stem}", encoding="utf-8")
    return folder


class UploadTestCase(FakeToolsTestCase):
    """Runs the program against a local stand-in for LingQ, with a made-up API key."""

    def setUp(self):
        super().setUp()
        self.lingq = FakeLingQ()
        self.addCleanup(self.lingq.close)
        self.env["LINGQ_API_BASE"] = self.lingq.url
        self.env["LINGQ_API_KEY"] = KEY
        self.env["LINGQ_WAIT_SCALE"] = "0"  # the tool's waits (for LingQ to settle) take no time
        self.folder = self.root / "Mi Lista__PLX"

    def make_folder(self, stems, language="es", folder=None, layout="bulk"):
        """A finished playlist folder with a pair for each stem, in playlist order."""
        return make_bulk_folder(folder or self.folder, stems, language, layout)

    def command_line(self, command, *args, expect=0):
        """Run `command` (upload or courses) and return the process; the key never shows."""
        result = subprocess.run(
            [*self.command, command, *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        self.assertNotIn(KEY, result.stdout + result.stderr)
        return result

    def upload(self, *args, expect=0):
        """Run the upload command."""
        return self.command_line("upload", *args, expect=expect)

    def titles(self, request):
        """The lesson titles in one import request the stand-in received."""
        return [item["title"] for item in request["lessons"]]
