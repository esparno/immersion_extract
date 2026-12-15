"""Tests for uploading a bulk folder to LingQ, against a local stand-in for LingQ."""

import json
import re
import subprocess
import threading
import time
import unittest
from urllib import parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from helpers import FakeToolsTestCase

from lingq_videos import upload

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
                    reply = {"id": int(detail[1]), "originalUrl": merged.get("originalUrl"),
                             "videoUrl": merged.get("video")}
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
                reply = json.dumps({"collection": owner.course_id, "lessons": lessons})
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
        folder = folder or self.folder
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
        return self.read_json((folder or self.folder) / "Extras" / upload.UPLOAD_FILE)

    def titles(self, request):
        return [item["title"] for item in request["lessons"]]


class UploadTests(UploadTestCase):
    def test_a_new_course_gets_every_pair_with_matching_titles_and_files(self):
        self.make_folder(["Uno 오늘", "Dos", "Tres"])

        result = self.upload(self.folder)

        (request,) = self.lingq.requests
        self.assertEqual(request["path"], "/api/v3/es/collections/import/")
        self.assertEqual(request["auth"], f"Token {KEY}")
        self.assertEqual(request["fields"]["collection_title"], "Mi Lista")
        self.assertNotIn("collection", request["fields"])
        self.assertEqual(request["fields"]["status"], "private")
        self.assertEqual(self.titles(request), ["Uno 오늘", "Dos", "Tres"])
        self.assertEqual([item["pos"] for item in request["lessons"]], [1, 2, 3])
        for item in request["lessons"]:
            audio, subtitles = (request["files"][i] for i in item["files"])
            self.assertEqual(audio, (f"{item['title']}.mp3", f"audio of {item['title']}".encode()))
            self.assertEqual(
                subtitles, (f"{item['title']}.srt", f"subtitles of {item['title']}".encode())
            )
        self.assertIn(f"Created course {COURSE_ID}", result.stdout)
        self.assertEqual(self.record()["course"], COURSE_ID)
        self.assertEqual(set(self.record()["lessons"]), {"Uno 오늘", "Dos", "Tres"})

    def test_a_folder_without_extras_still_records_what_was_uploaded(self):
        self.make_folder(["Uno"])
        import shutil

        shutil.rmtree(self.folder / "Extras")

        self.upload(self.folder, "--language", "es")
        result = self.upload(self.folder, "--language", "es")

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertIn("Nothing to upload", result.stdout)

    def test_lessons_follow_the_playlist_order_not_the_alphabet(self):
        self.make_folder(["Zeta", "Alfa", "Mike"])

        self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Zeta", "Alfa", "Mike"])

    def test_a_second_run_skips_what_was_uploaded(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)

        result = self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertIn("Nothing to upload", result.stdout)

    def test_new_episodes_go_to_the_course_made_before(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])

        self.upload(self.folder)

        second = self.lingq.requests[1]
        self.assertEqual(second["fields"]["collection"], str(COURSE_ID))
        self.assertNotIn("collection_title", second["fields"])
        self.assertEqual(self.titles(second), ["Tres"])
        self.assertEqual(second["lessons"][0]["pos"], 3)

    def test_an_existing_course_can_be_chosen(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", 4242)

        (request,) = self.lingq.requests
        self.assertEqual(request["fields"]["collection"], "4242")
        self.assertNotIn("collection_title", request["fields"])
        self.assertEqual(self.record()["course"], 4242)  # later runs add to the same course

    def test_lessons_sent_to_one_course_are_sent_again_to_another(self):
        self.make_folder(["Uno"])
        self.upload(self.folder, "--course", 1)
        self.lingq.course_id = 2

        self.upload(self.folder, "--course", 2)

        self.assertEqual(len(self.lingq.requests), 2)

    def test_lessons_go_in_requests_up_to_the_size_limit_into_one_course(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(5)])

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        self.assertEqual(self.lingq.requests[1]["fields"]["collection"], str(COURSE_ID))
        self.assertEqual(self.lingq.requests[2]["lessons"][0]["pos"], 5)

    def test_small_lessons_all_fit_in_one_request_by_default(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(25)])

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [25])

    def test_a_lesson_too_big_for_a_request_is_left_out_with_a_note(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.mp3").write_bytes(b"x" * 500)

        result = self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("Dos: ", result.stdout)
        self.assertIn("more than one request may hold", result.stdout)

    def test_a_lesson_that_lingq_refuses_is_not_recorded_and_is_tried_again(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.lingq.failing = {"Dos": "bad subtitles"}

        result = self.upload(self.folder, expect=1)

        self.assertIn("NOT UPLOADED: Dos: bad subtitles", result.stdout)
        self.assertEqual(set(self.record()["lessons"]), {"Uno", "Tres"})
        self.lingq.failing = {}
        self.upload(self.folder)
        self.assertEqual(self.titles(self.lingq.requests[1]), ["Dos"])

    def test_a_dry_run_sends_nothing_and_needs_no_key(self):
        self.make_folder(["Uno", "Dos"])
        del self.env["LINGQ_API_KEY"]

        result = self.upload(self.folder, "--dry-run")

        self.assertEqual(self.lingq.requests, [])
        self.assertFalse((self.folder / "Extras" / upload.UPLOAD_FILE).exists())
        self.assertIn("2 lessons to upload to a new course, 'Mi Lista'", result.stdout)
        self.assertIn("1. Uno", result.stdout)
        self.assertIn("Dry run: nothing was sent", result.stdout)


class CoursesTests(UploadTestCase):
    def courses(self, *args, expect=0):
        result = subprocess.run(
            [*self.command, "courses", *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        self.assertNotIn(KEY, result.stdout + result.stderr)
        return result

    def test_every_course_is_listed_with_its_number_across_pages(self):
        result = self.courses("--language", "es")

        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "3005692  test upload course")
        self.assertEqual(len(lines), 6)  # five courses and the count
        self.assertIn("5 es courses found.", lines[-1])
        self.assertEqual(len(self.lingq.gets), 3)  # three pages of two
        self.assertTrue(all(auth == f"Token {KEY}" for _, auth in self.lingq.gets))
        self.assertIn("/api/v3/es/collections/my/", self.lingq.gets[0][0])

    def test_a_search_word_keeps_matching_titles_ignoring_capitals(self):
        result = self.courses("QUICK", "--language", "es")

        self.assertEqual(
            result.stdout.splitlines(),
            ["2954961  Quick Imports", "2954962  Quick Imports 2", "2 es courses found."],
        )

    def test_nothing_found_is_said_plainly(self):
        result = self.courses("zzz", "-l", "es")

        self.assertEqual(result.stdout.strip(), "No es courses found.")

    def test_the_language_comes_from_config_ini_when_not_given(self):
        self.courses()

        self.assertIn("/api/v3/ko/collections/my/", self.lingq.gets[0][0])  # tests use ko

    def test_a_missing_key_or_a_refused_one_is_explained(self):
        self.lingq.status = 401
        result = self.courses("-l", "es", expect=2)
        self.assertIn("refused the API key", result.stderr)

        del self.env["LINGQ_API_KEY"]
        result = self.courses("-l", "es", expect=2)
        self.assertIn("LINGQ_API_KEY", result.stderr)

    def test_a_course_can_be_given_to_upload_by_its_title(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course", "test upload course")

        self.assertIn("is number 3005692", result.stdout)
        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "3005692")

    def test_a_title_that_is_part_of_one_course_is_enough(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "venezuela")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "3005710")

    def test_an_exact_title_wins_over_longer_matches(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "quick imports")

        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "2954961")

    def test_a_title_that_matches_several_courses_lists_them(self):
        self.make_folder(["Uno"])
        self.lingq.courses.append((1, "Quick Notes"))

        result = self.upload(self.folder, "--course", "quick", expect=2)

        self.assertIn("More than one course matches", result.stderr)
        self.assertIn("2954961  Quick Imports", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_title_that_matches_nothing_is_an_error_and_sends_nothing(self):
        self.make_folder(["Uno"])

        result = self.upload(self.folder, "--course", "nonexistent", expect=2)

        self.assertIn("No es course", result.stderr)
        self.assertIn("courses command", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_number_is_used_without_looking_anything_up(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", "4242")

        self.assertFalse([g for g in self.lingq.gets if "/collections/my/" in g[0]])
        self.assertEqual(self.lingq.requests[0]["fields"]["collection"], "4242")


class VideoLinkTests(UploadTestCase):
    def link_of(self, title):
        """The link LingQ was asked to put on the lesson with this title, or None."""
        ids = {x["id"]: x["title"] for x in self.lingq.lessons}
        found = [body for lesson_id, body, _ in self.lingq.patches if ids[lesson_id] == title]
        self.assertLessEqual(len(found), 1, f"{title} was updated more than once")
        return found[0] if found else None

    def test_each_uploaded_lesson_gets_its_own_youtube_link(self):
        self.make_folder(["Uno", "Dos", "Tres"])  # more lessons than the stand-in's page size

        result = self.upload(self.folder)

        for index, title in enumerate(["Uno", "Dos", "Tres"]):
            self.assertEqual(
                self.link_of(title),
                {
                    "originalUrl": f"https://www.youtube.com/watch?v=vid{index:03d}",
                    "external_type": "youtube",
                    "video": f"https://www.youtube.com/watch?v=vid{index:03d}",
                },
            )
        self.assertTrue(all(auth == f"Token {KEY}" for _, _, auth in self.lingq.patches))
        self.assertIn("Adding YouTube links to 3 lessons", result.stdout)
        self.assertEqual(set(self.record()["linked"]), {"Uno", "Dos", "Tres"})

    def test_a_lesson_that_already_has_its_link_is_not_updated_again(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)

        result = self.upload(self.folder)

        self.assertEqual(len(self.lingq.patches), 2)
        self.assertIn("Nothing to upload", result.stdout)

    def test_a_link_that_fails_leaves_the_lesson_uploaded_and_is_retried_alone(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.patch_status = 500

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno", result.stdout)
        self.assertEqual(set(self.record()["lessons"]), {"Uno", "Dos"})
        self.assertEqual(self.record().get("linked", {}), {})
        self.lingq.patch_status = 200
        self.lingq.patches.clear()

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)  # no second import
        self.assertEqual(len(self.lingq.patches), 2)

    def test_lessons_uploaded_without_links_get_them_on_a_later_run(self):
        self.make_folder(["Uno", "Dos"])
        episodes = (self.folder / "episodes.txt").read_text(encoding="utf-8")
        (self.folder / "episodes.txt").unlink()
        self.upload(self.folder)
        self.assertEqual(self.lingq.patches, [])
        (self.folder / "episodes.txt").write_text(episodes, encoding="utf-8")

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)
        self.assertEqual(len(self.lingq.patches), 2)

    def test_lessons_with_no_link_are_uploaded_anyway_and_counted(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "episodes.txt").unlink()

        result = self.upload(self.folder)

        self.assertEqual(self.lingq.patches, [])
        self.assertIn("No YouTube link found for 2 of the lessons", result.stdout)
        self.assertEqual(sorted(self.titles(self.lingq.requests[0])), ["Dos", "Uno"])

    def test_the_link_is_the_plain_watch_address_of_the_video(self):
        self.make_folder(["Uno"])
        (self.folder / "episodes.txt").write_text(
            "Title: Uno\nURL: https://www.youtube.com/watch?v=vid000&list=PLX&index=3\n",
            encoding="utf-8",
        )

        self.upload(self.folder)

        self.assertEqual(
            self.link_of("Uno")["originalUrl"], "https://www.youtube.com/watch?v=vid000"
        )

    def test_an_update_that_lingq_forgets_is_sent_again_until_it_is_kept(self):
        self.make_folder(["Uno"])
        self.lingq.lose_updates = 2

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.patches), 3)
        self.assertEqual(set(self.record()["linked"]), {"Uno"})

    def test_a_link_that_is_never_kept_is_reported_and_not_recorded(self):
        self.make_folder(["Uno"])
        self.lingq.lose_updates = 99

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno: LingQ did not keep the link", result.stdout)
        self.assertEqual(len(self.lingq.patches), 4)
        self.assertEqual(self.record().get("linked", {}), {})

    def test_a_title_used_twice_in_the_course_is_not_guessed(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.lessons.append({"id": 1, "course": COURSE_ID, "title": "Uno"})

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno: more than one lesson has this title", result.stdout)
        self.assertIsNone(self.link_of("Uno"))
        self.assertIsNotNone(self.link_of("Dos"))

    def test_links_go_to_the_lessons_of_a_chosen_course(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--course", 4242)

        self.assertEqual(self.lingq.lessons[0]["course"], 4242)
        self.assertEqual(len(self.lingq.patches), 1)

    def test_a_dry_run_reports_the_links_without_sending_anything(self):
        self.make_folder(["Uno", "Dos"])

        result = self.upload(self.folder, "--dry-run")

        self.assertIn("YouTube links to add to 2 lessons", result.stdout)
        self.assertEqual(self.lingq.patches, [])
        self.assertEqual(self.lingq.gets, [])

    def test_a_folder_from_an_older_version_gets_links_from_its_own_list(self):
        titles = [
            "Agua el recurso estratégico del siglo XXI",
            "Archivo General. Congresos feministas",
        ]
        folder = self.make_folder(titles)
        (folder / "episodes.txt").unlink()
        (folder / "Extras" / "filenames.json").unlink()
        (folder / "playlist_episodes.txt").write_text(
            "Playlist: X.\n\nEpisode title | YouTube URL\n\n"
            "049. Agua: el recurso estratégico del siglo XXI | "
            "https://www.youtube.com/watch?v=sSNwTXZXEO8\n"
            "050. Archivo General de los Feminismos en México. Congresos feministas | "
            "https://youtu.be/AbCdEfGhIjK\n",
            encoding="utf-8",
        )
        (folder / "rename_map.json").write_text(
            json.dumps(
                {
                    "original_to_new": {
                        "Archivo General de los Feminismos en México. Congresos feministas": (
                            titles[1]
                        )
                    }
                }
            ),
            encoding="utf-8",
        )

        self.upload(folder)

        self.assertEqual(
            self.link_of(titles[0])["originalUrl"], "https://www.youtube.com/watch?v=sSNwTXZXEO8"
        )
        self.assertEqual(
            self.link_of(titles[1])["originalUrl"], "https://www.youtube.com/watch?v=AbCdEfGhIjK"
        )


class UploadPacingTests(UploadTestCase):
    def test_each_batch_waits_for_the_one_before_it_to_finish(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.delay = 0.3

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual(len(self.lingq.requests), 3)
        self.assertEqual(self.lingq.most_in_flight, 1)  # never two requests at once

    def test_a_failed_batch_stops_the_run_before_the_next_one_is_sent(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.lingq.status = 500

        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST, expect=2)

        self.assertEqual(len(self.lingq.requests), 1)


class UploadLimitTests(UploadTestCase):
    def test_a_limit_uploads_that_many_per_run_into_the_same_course(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        first = self.upload(self.folder, "--limit", 3)
        self.assertIn("9 more left for the next run", first.stdout)
        for _ in range(3):
            self.upload(self.folder, "-n", 3)

        sizes = [len(r["lessons"]) for r in self.lingq.requests]
        self.assertEqual(sizes, [3, 3, 3, 3])
        self.assertIn("collection_title", self.lingq.requests[0]["fields"])
        for request in self.lingq.requests[1:]:
            self.assertEqual(request["fields"]["collection"], str(COURSE_ID))
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(12)])
        self.assertEqual(self.lingq.requests[3]["lessons"][0]["pos"], 10)

    def test_a_run_sends_its_limit_in_requests_and_the_next_run_continues(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(20)])

        self.upload(self.folder, "--limit", 12, "--request-mb", TWO_PER_REQUEST)
        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 6)
        self.upload(self.folder, "--request-mb", TWO_PER_REQUEST)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2] * 10)
        sent = [t for r in self.lingq.requests for t in self.titles(r)]
        self.assertEqual(sent, [f"Episodio {i:02d}" for i in range(20)])
        self.assertTrue(all("collection" in r["fields"] for r in self.lingq.requests[1:]))

    def test_without_a_limit_everything_in_the_folder_is_uploaded(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(12)])

        result = self.upload(self.folder)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 12)
        self.assertNotIn("left for the next run", result.stdout)
        self.assertEqual(len(self.record()["lessons"]), 12)

    def test_a_limit_of_zero_means_no_limit_even_if_config_ini_sets_one(self):
        self.make_folder([f"Episodio {i:02d}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder, "--limit", 0)

        self.assertEqual(len(self.titles(self.lingq.requests[0])), 6)

    def test_the_request_size_can_come_from_config_ini(self):
        self.make_folder([f"Episodio {i}" for i in range(5)])
        self.write_config(limits={"upload_request_mb": TWO_PER_REQUEST})

        self.upload(self.folder)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 2, 1])

    def test_the_limit_can_come_from_config_ini_and_the_command_line_wins(self):
        self.make_folder([f"Episodio {i}" for i in range(6)])
        self.write_config(limits={"upload": 2})

        self.upload(self.folder)
        self.upload(self.folder, "--limit", 3)
        self.upload(self.folder, "--limit", 0)

        self.assertEqual([len(r["lessons"]) for r in self.lingq.requests], [2, 3, 1])

    def test_a_limit_counts_only_lessons_still_to_send(self):
        self.make_folder(["Uno", "Dos", "Tres"])
        self.upload(self.folder, "-n", 2)
        self.lingq.failing = {"Tres": "bad"}

        self.upload(self.folder, "-n", 2, expect=1)

        self.assertEqual(self.titles(self.lingq.requests[1]), ["Tres"])

    def test_a_dry_run_shows_the_limit(self):
        self.make_folder(["Uno", "Dos", "Tres"])

        result = self.upload(self.folder, "--dry-run", "-n", 2)

        self.assertIn("2 lessons to upload", result.stdout)
        self.assertIn("1 more left for the next run", result.stdout)
        self.assertNotIn("Tres", result.stdout.split("more left")[1])


class UploadChoicesTests(UploadTestCase):
    def test_a_regional_language_is_sent_as_its_base_language(self):
        self.make_folder(["Uno"], language="pt-br")

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/pt/collections/import/")

    def test_language_can_be_chosen_but_not_changed_after_uploading(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder, "--language", "ko")
        self.assertEqual(self.lingq.requests[0]["path"], "/api/v3/ko/collections/import/")

        result = self.upload(self.folder, "--language", "es", expect=2)

        self.assertIn("uploaded as ko", result.stderr)

    def test_the_course_title_is_the_folder_name_without_its_id_and_fits_the_limit(self):
        folder = self.make_folder(
            ["Uno"], folder=self.root / ("Una lista con un nombre muy largo " * 3 + "__PLABC")
        )

        self.upload(folder)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertLessEqual(len(title.encode()), 60)
        self.assertTrue(title.startswith("Una lista con un nombre muy largo"))
        self.assertNotIn("PLABC", title)

    def test_a_course_title_can_be_given_and_is_shortened(self):
        self.make_folder(["Uno"])

        self.upload(self.folder, "--title", "Mi curso " + "largo " * 20)

        title = self.lingq.requests[0]["fields"]["collection_title"]
        self.assertTrue(title.startswith("Mi curso largo"))
        self.assertLessEqual(len(title.encode()), 60)

    def test_title_conflicts_are_explained(self):
        self.make_folder(["Uno", "Dos"])
        result = self.upload(self.folder, "--course", 5, "--title", "X", expect=2)
        self.assertIn("can't be used with --course", result.stderr)

        self.upload(self.folder)
        self.make_folder(["Uno", "Dos", "Tres"])
        result = self.upload(self.folder, "--title", "Otro", expect=2)
        self.assertIn(f"course {COURSE_ID}", result.stderr)

    def test_a_folder_can_be_given_by_its_name_in_the_output_folder(self):
        self.make_folder(["Uno"], folder=self.out / "Mi Lista__PLX")
        self.out.mkdir(exist_ok=True)

        self.upload("Mi Lista__PLX", "--output-dir", self.out)

        self.assertEqual(len(self.lingq.requests), 1)

    def test_a_pair_missing_its_subtitles_is_left_out_with_a_note(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "LingQ_Bulk_Import" / "Dos.srt").unlink()

        result = self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno"])
        self.assertIn("Dos: no subtitles, left out", result.stdout)

    def test_names_still_waiting_to_be_shortened_stop_the_upload(self):
        self.make_folder(["Uno"])
        (self.folder / "Extras" / "pending_names.json").write_text('{"vid000": null}')

        result = self.upload(self.folder, expect=2)

        self.assertIn("final names", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_folder_that_is_not_a_bulk_import_is_refused(self):
        (self.root / "plain").mkdir()

        result = self.upload(self.root / "plain", expect=2)

        self.assertIn("not a bulk import", result.stderr)


class UploadKeyTests(UploadTestCase):
    def test_a_missing_key_sends_nothing_and_says_where_to_set_it(self):
        self.make_folder(["Uno"])
        del self.env["LINGQ_API_KEY"]

        result = self.upload(self.folder, expect=2)

        self.assertIn("LINGQ_API_KEY", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_the_key_can_come_from_config_ini(self):
        self.make_folder(["Uno"])
        del self.env["LINGQ_API_KEY"]
        self.write_config(lingq={"api_key": "from-config"})

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests[0]["auth"], "Token from-config")

    def test_the_environment_wins_over_config_ini(self):
        self.make_folder(["Uno"])
        self.write_config(lingq={"api_key": "from-config"})

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests[0]["auth"], f"Token {KEY}")

    def test_a_refused_key_is_reported_without_showing_it(self):
        self.make_folder(["Uno"])
        self.lingq.status = 401

        result = self.upload(self.folder, expect=2)

        self.assertIn("refused the API key", result.stderr)
        self.assertFalse((self.folder / "Extras" / upload.UPLOAD_FILE).exists())

    def test_another_error_shows_what_lingq_said(self):
        self.make_folder(["Uno"])
        self.lingq.status = 500

        result = self.upload(self.folder, expect=2)

        self.assertIn("HTTP 500", result.stderr)

    def test_a_too_large_request_is_explained_without_raw_html(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.status = 413
        self.lingq.error_body = b"<html><title>413 Payload Too Large</title></html>"

        result = self.upload(self.folder, expect=2)

        self.assertIn("too large for LingQ", result.stderr)
        self.assertIn("2 lessons", result.stderr)
        self.assertIn("--request-mb", result.stderr)
        self.assertNotIn("<html>", result.stderr)

    def test_a_dropped_connection_suggests_the_request_was_too_large(self):
        self.make_folder(["Uno"])
        self.lingq.status = "drop"

        result = self.upload(self.folder, expect=2)

        self.assertIn("closed the connection", result.stderr)
        self.assertIn("--request-mb", result.stderr)

    def test_another_http_error_has_its_html_removed(self):
        self.make_folder(["Uno"])
        self.lingq.status = 502
        self.lingq.error_body = b"<html><body><h1>Bad Gateway</h1></body></html>"

        result = self.upload(self.folder, expect=2)

        self.assertIn("(HTTP 502): Bad Gateway", result.stderr)

    def test_requests_only_go_to_https_or_localhost(self):
        self.make_folder(["Uno"])
        self.env["LINGQ_API_BASE"] = "http://example.com"

        result = self.upload(self.folder, expect=2)

        self.assertIn("https", result.stderr)

    def test_the_example_config_does_not_set_a_key(self):
        from helpers import ROOT

        text = (ROOT / "config.example.ini").read_text(encoding="utf-8")
        keys = [line for line in text.splitlines() if line.strip().startswith("api_key")]
        self.assertEqual(keys, [])


class UploadUnitTests(unittest.TestCase):
    def test_the_streamed_body_has_the_length_it_declares(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "Ü.mp3"
            audio.write_bytes(b"x" * 100_000)
            body = upload._Body([("collection", "1")], [audio])
            data = body.read()
            body.close()

        self.assertEqual(len(data), body.length)
        parts = parse_multipart(f"multipart/form-data; boundary={body.boundary}", data)
        self.assertEqual([(n, f) for n, f, _ in parts], [("collection", None), ("files", "Ü.mp3")])
        self.assertEqual(parts[1][2], b"x" * 100_000)

    def test_replies_are_matched_by_title_when_the_count_differs(self):
        lessons = [(1, upload.Lesson(t, Path(), Path())) for t in ("A", "B")]
        reply = {"lessons": [{"title": "B", "status": "error", "error": "bad"}]}

        self.assertEqual(
            upload._outcomes(reply, lessons), ["not mentioned in LingQ's reply", "bad"]
        )


if __name__ == "__main__":
    unittest.main()
