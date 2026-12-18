"""Tests for renaming a bulk import's files to their final names at the end of a run."""

import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the project root on sys.path)

from immersion_extract import limits
from immersion_extract.naming import names as naming
from immersion_extract.naming import renaming

SHARED = "Homenaje a las mujeres de El Colegio de México por"
TITLES = {
    "aaa": f"{SHARED} Alejandra Karina Pérez Hernández",
    "bbb": f"{SHARED} Rocío Ramírez Gil",
    "ccc": f"{SHARED} Flora Botton Beja",
}


class RenamingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.bulk = self.folder / "LingQ_Bulk_Import"
        self.extras = self.folder / "Extras"
        self.bulk.mkdir()
        self.extras.mkdir()
        self.names_file = self.extras / "filenames.json"
        self.pending_file = self.extras / renaming.PENDING_FILE
        self.names = {}
        self.pending = {}

    def add_episode(self, video_id, title, with_pair=True):
        """Make an episode the way a run does: named from its own title, waiting to be renamed."""
        stem = naming.shorten_title(title)
        self.names[video_id] = stem
        self.pending[video_id] = None
        folder = self.extras / stem
        folder.mkdir()
        (folder / "report.json").write_text(
            json.dumps({"title": title, "filename_stem": stem}), encoding="utf-8"
        )
        if with_pair:
            (self.bulk / f"{stem}.mp3").write_bytes(b"audio")
            (self.bulk / f"{stem}.srt").write_text("subtitles", encoding="utf-8")
        return stem

    def finalize(self):
        return renaming.finalize_names(
            self.folder, "bulk", self.names, self.names_file, self.pending, self.pending_file
        )

    def stems(self, suffix):
        return {path.stem for path in self.bulk.glob(f"*{suffix}")}

    def test_every_episode_gets_a_unique_name_and_its_pair_still_matches(self):
        for video_id, title in TITLES.items():
            self.add_episode(video_id, title)

        changed = self.finalize()

        self.assertEqual(changed, 3)
        self.assertEqual(self.stems(".mp3"), self.stems(".srt"))
        self.assertEqual(self.stems(".mp3"), set(self.names.values()))
        self.assertEqual(len(self.stems(".mp3")), 3)
        sizes = [naming.byte_size(stem) for stem in self.stems(".mp3")]
        self.assertTrue(all(size <= limits.MAX_TITLE_BYTES for size in sizes))
        # What differs between them is kept, which names made one at a time would have cut off.
        self.assertTrue(any(s.endswith("Rocío Ramírez Gil") for s in self.stems(".mp3")))
        self.assertTrue(any(s.endswith("Flora Botton Beja") for s in self.stems(".mp3")))

    def test_the_report_folder_and_saved_names_follow_the_rename(self):
        stem = self.add_episode("aaa", TITLES["aaa"])
        self.add_episode("bbb", TITLES["bbb"])

        self.finalize()

        new = self.names["aaa"]
        self.assertNotEqual(new, stem)
        self.assertFalse((self.extras / stem).exists())
        report = json.loads((self.extras / new / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["filename_stem"], new)
        self.assertEqual(json.loads(self.names_file.read_text(encoding="utf-8")), self.names)
        self.assertEqual(json.loads(self.pending_file.read_text(encoding="utf-8")), {})

    def test_an_episode_with_no_files_yet_is_renamed_without_error(self):
        self.add_episode("aaa", TITLES["aaa"], with_pair=False)
        self.add_episode("bbb", TITLES["bbb"], with_pair=False)

        self.finalize()

        self.assertEqual(self.pending, {})
        self.assertTrue((self.extras / self.names["aaa"]).is_dir())

    def test_names_are_not_renamed_twice(self):
        for video_id, title in TITLES.items():
            self.add_episode(video_id, title)
        self.finalize()
        names_after = dict(self.names)

        self.assertEqual(self.finalize(), 0)
        self.assertEqual(self.names, names_after)

    def test_names_that_were_already_final_are_left_alone(self):
        self.add_episode("aaa", TITLES["aaa"])
        self.add_episode("bbb", TITLES["bbb"])
        done = self.add_episode("old", "Un episodio de una carpeta anterior que ya se subió ya")
        del self.pending["old"]  # not waiting to be renamed

        self.finalize()

        self.assertEqual(self.names["old"], done)
        self.assertTrue((self.bulk / f"{done}.mp3").exists())

    def test_a_new_name_never_takes_a_name_already_in_use(self):
        taken = "Homenaje a las mujeres Rocío Ramírez Gil"
        self.names["zzz"] = taken  # finished in an earlier run
        (self.bulk / f"{taken}.mp3").write_bytes(b"other episode")
        self.add_episode("aaa", TITLES["aaa"])
        self.add_episode("bbb", TITLES["bbb"])

        self.finalize()

        self.assertNotEqual(self.names["bbb"], taken)
        self.assertEqual((self.bulk / f"{taken}.mp3").read_bytes(), b"other episode")
        self.assertEqual(len({n.casefold() for n in self.names.values()}), 3)

    def test_an_interrupted_rename_is_finished_with_the_names_already_chosen(self):
        first = self.add_episode("aaa", TITLES["aaa"])
        self.add_episode("bbb", TITLES["bbb"])
        self.add_episode("ccc", TITLES["ccc"])
        renaming._choose(self.pending, self.names, self.folder, "bulk")
        chosen = dict(self.pending)
        # The run stopped after moving the first episode's audio, before saving anything else.
        (self.bulk / f"{first}.mp3").rename(self.bulk / f"{chosen['aaa']}.mp3")

        self.finalize()

        self.assertEqual(self.names, chosen)
        self.assertEqual(self.stems(".mp3"), self.stems(".srt"))
        self.assertEqual(self.stems(".mp3"), set(chosen.values()))
        self.assertEqual(self.pending, {})

    def test_an_episode_without_a_saved_title_waits_for_a_later_run(self):
        stem = self.add_episode("aaa", TITLES["aaa"])
        (self.extras / stem / "report.json").unlink()

        self.assertEqual(self.finalize(), 0)

        self.assertEqual(self.names["aaa"], stem)
        self.assertIn("aaa", self.pending)

    def test_a_pending_file_must_be_readable(self):
        self.pending_file.write_text("[1]", encoding="utf-8")

        with self.assertRaises(renaming.WorkflowError):
            renaming.load_pending(self.pending_file)


if __name__ == "__main__":
    unittest.main()
