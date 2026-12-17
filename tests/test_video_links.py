"""Tests for putting each lesson's YouTube video on it in LingQ."""

import json
import unittest

from fake_lingq import COURSE_ID, KEY, UploadTestCase

WATCH = "https://www.youtube.com/watch?v="


class VideoLinkTests(UploadTestCase):
    def video_of(self, title, course=COURSE_ID):
        """The video LingQ now has on the lesson with this title."""
        (lesson,) = [x for x in self.lingq.lessons if x["course"] == course and x["title"] == title]
        return lesson["video"]

    def test_each_uploaded_lesson_gets_its_own_youtube_video(self):
        self.make_folder(["Uno", "Dos", "Tres"])  # more lessons than the stand-in's page size

        result = self.upload(self.folder)

        for index, title in enumerate(["Uno", "Dos", "Tres"]):
            self.assertEqual(self.video_of(title), f"{WATCH}vid{index:03d}")
        self.assertEqual(
            self.lingq.patches[0][1],
            {
                "originalUrl": f"{WATCH}vid000",
                "external_type": "youtube",
                "video": f"{WATCH}vid000",
            },
        )
        self.assertTrue(all(auth == f"Token {KEY}" for _, _, auth in self.lingq.patches))
        self.assertIn("Adding YouTube videos to 3 lessons", result.stdout)

    def test_a_lesson_that_already_has_its_video_is_not_touched_again(self):
        self.make_folder(["Uno", "Dos"])
        self.upload(self.folder)
        self.lingq.patches.clear()

        self.upload(self.folder)

        self.assertEqual(self.lingq.patches, [])

    def test_a_lesson_in_the_course_without_its_video_gets_just_the_video(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Uno")  # there already, with no video
        self.lingq.add_lesson(50, "Dos", video=f"{WATCH}vid001")  # there, with its video

        self.upload(self.folder)

        self.assertEqual(self.lingq.requests, [])  # nothing to import
        self.assertEqual([lesson_id for lesson_id, _, _ in self.lingq.patches], [48000000])
        self.assertEqual(self.video_of("Uno", 50), f"{WATCH}vid000")

    def test_a_link_that_fails_leaves_the_lesson_uploaded_and_is_added_by_the_next_run(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.patch_status = 500

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno", result.stdout)
        self.assertEqual(self.lingq.titles(COURSE_ID), ["Uno", "Dos"])
        self.assertIn("link not added", result.stdout.split("Not uploaded or not finished")[1])
        self.lingq.patch_status = 200

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.requests), 1)  # not imported a second time
        self.assertEqual(self.video_of("Uno"), f"{WATCH}vid000")
        self.assertEqual(self.video_of("Dos"), f"{WATCH}vid001")

    def test_an_update_that_lingq_forgets_is_sent_again_until_it_is_kept(self):
        self.make_folder(["Uno"])
        self.lingq.lose_updates = 2

        self.upload(self.folder)

        self.assertEqual(len(self.lingq.patches), 3)
        self.assertEqual(self.video_of("Uno"), f"{WATCH}vid000")

    def test_a_lesson_lingq_is_still_working_on_is_tried_again_until_it_is_ready(self):
        self.make_folder(["Uno"])
        self.lingq.locked_updates = 3  # "locked" while LingQ reads the text

        result = self.upload(self.folder)

        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertEqual(self.video_of("Uno"), f"{WATCH}vid000")

    def test_a_lesson_that_is_locked_when_it_is_read_back_is_waited_for_too(self):
        self.make_folder(["Uno"])
        self.lingq.locked_reads = 3  # the update is accepted; the check that it was kept is not

        result = self.upload(self.folder)

        self.assertNotIn("LINK NOT ADDED", result.stdout)
        self.assertEqual(self.video_of("Uno"), f"{WATCH}vid000")
        self.assertEqual(len(self.lingq.patches), 1)  # not sent again: only the read waited

    def test_a_link_that_is_never_kept_is_reported(self):
        self.make_folder(["Uno"])
        self.lingq.lose_updates = 99

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno: LingQ did not keep the video link", result.stdout)
        self.assertEqual(len(self.lingq.patches), 4)

    def test_lessons_with_no_link_are_uploaded_anyway(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "episodes.txt").unlink()

        result = self.upload(self.folder)

        self.assertEqual(self.lingq.patches, [])
        self.assertEqual(sorted(self.titles(self.lingq.requests[0])), ["Dos", "Uno"])
        self.assertNotIn("Adding YouTube videos", result.stdout)

    def test_a_dry_run_says_how_many_lessons_have_no_link(self):
        self.make_folder(["Uno", "Dos"])
        (self.folder / "episodes.txt").unlink()

        result = self.upload(self.folder, "--dry-run")

        self.assertIn("No source link found for 2 of these lessons", result.stdout)

    def test_the_link_is_the_plain_watch_address_of_the_video(self):
        self.make_folder(["Uno"])
        (self.folder / "episodes.txt").write_text(
            "Title: Uno\nURL: https://www.youtube.com/watch?v=vid000&list=PLX&index=3\n",
            encoding="utf-8",
        )

        self.upload(self.folder)

        self.assertEqual(self.video_of("Uno"), f"{WATCH}vid000")

    def test_a_title_used_twice_in_the_course_gets_no_guessed_link(self):
        self.make_folder(["Uno", "Dos"])
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Uno")
        self.lingq.add_lesson(50, "Uno")

        result = self.upload(self.folder, expect=1)

        self.assertIn("LINK NOT ADDED: Uno: more than one lesson has this title", result.stdout)
        duplicates = {x["id"] for x in self.lingq.lessons if x["title"] == "Uno"}
        patched = {lesson_id for lesson_id, _, _ in self.lingq.patches}
        self.assertFalse(duplicates & patched)  # neither one was guessed at

    def test_a_lesson_from_a_different_video_with_the_same_title_is_sent_under_its_video_id(self):
        self.make_folder(["Uno"])
        self.lingq.courses.append({"id": 50, "title": "Mi Lista"})
        self.lingq.add_lesson(50, "Uno", video=f"{WATCH}SOMEOTHERID")

        self.upload(self.folder)

        self.assertEqual(self.titles(self.lingq.requests[0]), ["Uno [vid000]"])
        self.assertEqual(self.video_of("Uno [vid000]", 50), f"{WATCH}vid000")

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

        self.assertEqual(self.video_of(titles[0]), f"{WATCH}sSNwTXZXEO8")
        self.assertEqual(self.video_of(titles[1]), f"{WATCH}AbCdEfGhIjK")


if __name__ == "__main__":
    unittest.main()
