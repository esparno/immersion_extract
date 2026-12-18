"""Tests for the API key, error messages and request format of the LingQ requests."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from fake_lingq import KEY, UploadTestCase, parse_multipart

from lingq_videos.lingq import lingq_api, upload
from lingq_videos.errors import WorkflowError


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
        self.assertEqual(self.lingq.requests, [])

    def test_another_error_shows_what_lingq_said(self):
        self.make_folder(["Uno"])
        self.lingq.import_status = 500

        result = self.upload(self.folder, expect=2)

        self.assertIn("HTTP 500", result.stderr)

    def test_a_too_large_request_is_explained_without_raw_html(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.import_status = 413
        self.lingq.error_body = b"<html><title>413 Payload Too Large</title></html>"

        result = self.upload(self.folder, expect=2)

        self.assertIn("too large for LingQ", result.stderr)
        self.assertIn("2 lessons", result.stderr)
        self.assertIn("--request-mb", result.stderr)
        self.assertNotIn("<html>", result.stderr)

    def test_a_dropped_connection_suggests_the_request_was_too_large(self):
        self.make_folder(["Uno"])
        self.lingq.import_status = "drop"

        result = self.upload(self.folder, expect=2)

        self.assertIn("closed the connection", result.stderr)
        self.assertIn("--request-mb", result.stderr)

    def test_another_http_error_has_its_html_removed(self):
        self.make_folder(["Uno"])
        self.lingq.import_status = 502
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


class LockedReplyTests(unittest.TestCase):
    def reply(self, status, body):
        import io
        from urllib import error

        return lingq_api._http_error(
            error.HTTPError("https://x", status, "no", {}, io.BytesIO(body.encode())), "the update"
        )

    def test_a_lesson_lingq_has_locked_is_told_apart_from_other_refusals(self):
        locked = self.reply(400, '{"errorType":"locked","isLocked":"TOKENIZE_TEXT"}')

        self.assertIsInstance(locked, lingq_api.LockedError)
        self.assertIn("still working on the lesson", str(locked))
        for status, body in (
            (400, '{"detail": "bad"}'),
            (400, "not json"),
            (500, '{"errorType":"locked"}'),
        ):
            with self.subTest(status=status, body=body):
                self.assertNotIsInstance(self.reply(status, body), lingq_api.LockedError)


class LockPatienceTests(unittest.TestCase):
    def test_waits_grow_to_thirty_seconds_and_the_total_is_limited_for_everything_it_is_shared_by(
        self,
    ):
        waited = []
        patience = lingq_api.LockPatience(seconds=100)
        with patch.object(lingq_api, "pause", waited.append):
            tries = 0
            while patience.wait(tries):
                tries += 1

        self.assertEqual(waited, [2, 4, 8, 16, 30, 30])  # 90 seconds; another 30 would be over
        self.assertEqual(patience.seconds, 10)

    def test_each_wait_is_announced_with_its_length_and_the_waiting_left(self):
        told = []
        patience = lingq_api.LockPatience(seconds=100, notice=lambda *a: told.append(a))
        with patch.object(lingq_api, "pause", lambda seconds: None):
            patience.wait(0)
            patience.wait(1)

        self.assertEqual(told, [(2, 98), (4, 94)])

    def test_a_patience_that_is_used_up_does_not_wait_or_say_anything(self):
        told = []
        patience = lingq_api.LockPatience(seconds=1, notice=lambda *a: told.append(a))

        self.assertFalse(patience.wait(0))
        self.assertEqual(told, [])


class UploadUnitTests(unittest.TestCase):
    def test_the_streamed_body_has_the_length_it_declares(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "Ü.mp3"
            audio.write_bytes(b"x" * 100_000)
            body = lingq_api.MultipartBody([("collection", "1")], [audio])
            data = body.read()
            body.close()

        self.assertEqual(len(data), body.length)
        parts = parse_multipart(f"multipart/form-data; boundary={body.boundary}", data)
        self.assertEqual([(n, f) for n, f, _ in parts], [("collection", None), ("files", "Ü.mp3")])
        self.assertEqual(parts[1][2], b"x" * 100_000)

    def test_each_kind_of_audio_is_sent_with_its_own_content_type(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            files = [Path(directory) / name for name in ("a.mp3", "b.m4a", "c.srt")]
            for path in files:
                path.write_bytes(b"x")
            body = lingq_api.MultipartBody([], files)
            data = body.read().decode("latin-1")
            body.close()

        self.assertIn('filename="a.mp3"\r\nContent-Type: audio/mpeg', data)
        self.assertIn('filename="b.m4a"\r\nContent-Type: audio/x-m4a', data)
        self.assertIn('filename="c.srt"\r\nContent-Type: application/x-subrip', data)

    def test_replies_are_matched_by_title_when_the_count_differs(self):
        lessons = [upload.Lesson(t, Path(), Path()) for t in ("A", "B")]
        reply = {"lessons": [{"title": "B", "status": "error", "error": "bad"}]}

        problems = [o.problem for o in upload.reply_outcomes(reply, lessons)]

        self.assertEqual(problems, ["not mentioned in LingQ's reply", "bad"])


class ApiHelperTests(unittest.TestCase):
    def test_the_environment_key_wins_over_config_ini_and_is_trimmed(self):
        with patch.dict(os.environ, {"LINGQ_API_KEY": "  from-env \n"}):
            self.assertEqual(lingq_api.find_api_key("from-config"), "from-env")
        with patch.dict(os.environ, {"LINGQ_API_KEY": ""}):
            self.assertEqual(lingq_api.find_api_key("from-config"), "from-config")

    def test_no_key_anywhere_says_where_to_set_one(self):
        with (
            patch.dict(os.environ, {"LINGQ_API_KEY": ""}),
            self.assertRaisesRegex(WorkflowError, "LINGQ_API_KEY.*\\[lingq\\]"),
        ):
            lingq_api.find_api_key(None)

    def test_requests_go_to_lingq_unless_a_test_points_elsewhere(self):
        with patch.dict(os.environ, clear=False):
            os.environ.pop("LINGQ_API_BASE", None)
            self.assertEqual(lingq_api.base_url(), "https://www.lingq.com")
        for url, allowed in {
            "https://example.com/": True,
            "http://localhost:8000": True,
            "http://127.0.0.1:1": True,
            "http://example.com": False,
            "ftp://localhost": False,
        }.items():
            with self.subTest(url=url), patch.dict(os.environ, {"LINGQ_API_BASE": url}):
                if allowed:
                    self.assertEqual(lingq_api.base_url(), url.rstrip("/"))
                else:
                    with self.assertRaises(WorkflowError):
                        lingq_api.base_url()

    def test_html_in_a_reply_is_removed_and_shortened_for_a_message(self):
        text = "<html><head><title>413</title></head><body>" + "word " * 100 + "</body></html>"

        readable = lingq_api._readable(text)

        self.assertTrue(readable.startswith("413 word word"))
        self.assertNotIn("<", readable)
        self.assertLessEqual(len(readable), 200)

    def test_course_names_are_compared_without_capitals_or_extra_spaces(self):
        with patch.object(
            lingq_api,
            "list_courses",
            return_value=[(1, "Quick  Imports"), (2, "Quick Imports 2"), (3, "quick imports")],
        ):
            found = lingq_api.find_courses_named("key", "es", " QUICK imports ")

        self.assertEqual(found, [(1, "Quick  Imports"), (3, "quick imports")])


class UploadFailureTests(UploadTestCase):
    def test_a_server_that_cannot_be_reached_is_reported(self):
        self.make_folder(["Uno"])
        self.env["LINGQ_API_BASE"] = "http://127.0.0.1:9"  # nothing listens there

        result = self.upload(self.folder, expect=2)

        self.assertIn("Could not reach LingQ", result.stderr)
        self.assertEqual(self.lingq.requests, [])

    def test_a_reply_that_is_not_json_stops_the_run(self):
        self.make_folder(["Uno"])
        self.lingq.reply_text = "<html>maintenance</html>"

        result = self.upload(self.folder, expect=2)

        self.assertIn("reply was not understood", result.stderr)

    def test_a_new_course_without_an_id_in_the_reply_stops_the_run(self):
        self.make_folder(["Uno"])
        self.lingq.reply_text = json.dumps({"lessons": []})

        result = self.upload(self.folder, expect=2)

        self.assertIn("did not say which course it made", result.stderr)

    def test_the_course_id_may_be_inside_an_object(self):
        self.make_folder(["Uno"])
        self.lingq.course_id = 31
        self.lingq.next_course_id = 31
        self.lingq.reply_text = json.dumps(
            {"collection": {"id": 31}, "lessons": [{"title": "Uno", "status": "success"}]}
        )

        self.upload(self.folder)

        self.assertEqual(self.lingq.titles(31), ["Uno"])

    def test_a_run_with_a_refused_lesson_says_so_at_the_end(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.failing = {"Dos": "bad subtitles"}

        result = self.upload(self.folder, expect=1)

        self.assertIn("NOT UPLOADED: Dos: bad subtitles", result.stdout)
        self.assertIn("Not uploaded or not finished (1):", result.stdout)


class CommandLineTests(UploadTestCase):
    def run_module(self, *args, expect=0):
        result = subprocess.run(
            [*self.command, *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.script_dir,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"{result.stdout}\n{result.stderr}")
        return result

    def test_the_main_help_points_to_the_other_commands(self):
        result = self.run_module("--help")

        self.assertIn("upload FOLDER", result.stdout)
        self.assertIn("courses [TEXT]", result.stdout)

    def test_each_command_has_its_own_help(self):
        upload_help = self.run_module("upload", "--help").stdout
        courses_help = self.run_module("courses", "--help").stdout

        for option in ("--course-name", "--course-id", "--limit", "--request-mb", "--dry-run"):
            self.assertIn(option, upload_help)
        for gone in ("--batch-size", "--title", "--course "):
            self.assertNotIn(gone, upload_help)
        self.assertIn("search", courses_help)

    def test_upload_needs_a_folder(self):
        result = self.run_module("upload", expect=2)

        self.assertIn("folder", result.stderr)

    def test_a_folder_that_does_not_exist_is_reported(self):
        result = self.run_module("upload", self.root / "nowhere", expect=2)

        self.assertIn("Folder not found", result.stderr)

    def test_upload_does_not_need_the_download_tools(self):
        self.make_folder(["Uno"])
        self.env["PATH"] = "/usr/bin:/bin"  # no yt-dlp, ffmpeg or mw

        self.run_module("upload", self.folder, "--dry-run")


if __name__ == "__main__":
    unittest.main()
