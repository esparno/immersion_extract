"""Tests for putting each lesson's YouTube video on it in LingQ."""

import json
import unittest

from fake_lingq import COURSE_ID, KEY, UploadTestCase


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

        self.assertIn("LINK NOT ADDED: Uno: LingQ did not keep the video link", result.stdout)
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


if __name__ == "__main__":
    unittest.main()
