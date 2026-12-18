"""Tests for splitting an episode that is too big for LingQ into parts."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the project root on sys.path)

from immersion_extract import limits
from immersion_extract.naming import names
from immersion_extract.lingq import splitting
from immersion_extract import tools
from immersion_extract.errors import WorkflowError
from immersion_extract.files import MIB
from immersion_extract.lingq.splitting import Episode
from immersion_extract.transcripts.subtitles import parse_srt

CUE_SECONDS = 10
GAP_SECONDS = 1


def srt_text(count, cue_seconds=CUE_SECONDS):
    """An SRT of cues of 10 seconds (or as long as asked) with a second between them."""

    def stamp(ms):
        return f"{ms // 3_600_000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    blocks = []
    for i in range(count):
        start = i * (cue_seconds + GAP_SECONDS) * 1000
        blocks.append(
            f"{i + 1}\n{stamp(start)} --> {stamp(start + cue_seconds * 1000)}\nFrase {i + 1}"
        )
    return "\n\n".join(blocks) + "\n"


class SplittingTestCase(unittest.TestCase):
    """Splits fake audio: the cut is as big as its share of the length, like a constant bit rate."""

    cues = 12
    cue_seconds = CUE_SECONDS
    heavy_first_part = 1.0  # makes the first part this many times its fair size

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "Lista__PLX"
        self.cuts = []
        self.duration = self.cues * (self.cue_seconds + GAP_SECONDS) * 1000 - GAP_SECONDS * 1000
        patches = (
            mock.patch.object(tools, "run", self.fake_ffmpeg),
            mock.patch.object(tools, "audio_duration_ms", lambda path: self.duration),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_ffmpeg(self, command, **_):
        """Write the cut that an ffmpeg command asks for."""
        self.cuts.append(command)
        source = Path(command[command.index("-i") + 1]).read_bytes()
        start = float(command[command.index("-ss") + 1])
        total = self.duration / 1000
        length = float(command[command.index("-t") + 1]) if "-t" in command else total - start
        size = max(1, round(len(source) * length / total))
        if start == 0:
            size = round(size * self.heavy_first_part)
        Path(command[-1]).write_bytes(b"x" * size)

    def make(self, size=1000, bulk=True, stem="Mi episodio", suffix=".mp3", cues=None):
        """An episode with audio of this size and an SRT; returns the Episode."""
        episode = Episode.in_collection(self.folder, stem, bulk)
        episode.audio_dir.mkdir(parents=True, exist_ok=True)
        (episode.audio_dir / f"{stem}{suffix}").write_bytes(b"a" * size)
        (episode.audio_dir / f"{stem}.srt").write_text(
            srt_text(cues or self.cues, self.cue_seconds), encoding="utf-8"
        )
        return episode

    def split(self, episode, limit):
        with contextlib.redirect_stdout(io.StringIO()):
            return splitting.split_episode(episode, limit)


class LimitTests(unittest.TestCase):
    def test_the_built_in_limit_leaves_room_under_what_lingq_accepts(self):
        self.assertEqual(limits.limit_bytes(None), 190 * MIB)

    def test_a_limit_is_in_megabytes(self):
        self.assertEqual(limits.limit_bytes(100), 100 * MIB)
        self.assertEqual(limits.limit_bytes(200), 200 * MIB)

    def test_a_limit_over_what_lingq_accepts_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(WorkflowError, "max_audio_mb can't be over 200 MB: LingQ"):
            limits.limit_bytes(250, "max_audio_mb")

    def test_a_limit_of_nothing_is_refused(self):
        with self.assertRaisesRegex(WorkflowError, "must be more than 0"):
            limits.limit_bytes(0)


class PartTitleTests(unittest.TestCase):
    def test_a_part_is_named_after_the_episode_with_its_number_and_the_count(self):
        self.assertEqual(
            splitting.part_titles("Mi episodio", 3),
            ["Mi episodio (1-3)", "Mi episodio (2-3)", "Mi episodio (3-3)"],
        )

    def test_numbers_are_as_wide_as_the_largest_so_the_names_sort_in_order(self):
        titles = splitting.part_titles("Mi episodio", 12)

        self.assertEqual(titles[0], "Mi episodio (01-12)")
        self.assertEqual(titles, sorted(titles))

    def test_a_long_name_is_shortened_so_the_whole_title_fits(self):
        stem = "Un nombre largo y acentuado: reflexión sobre canción, país y niñez en México"

        for count in (2, 12):
            with self.subTest(count=count):
                for title in splitting.part_titles(names.shorten_title(stem), count):
                    self.assertLessEqual(names.byte_size(title), limits.MAX_TITLE_BYTES)
                    self.assertTrue(title.endswith(f"-{count})"))

    def test_the_parts_of_one_episode_are_all_as_long_as_each_other(self):
        sizes = {names.byte_size(t) for t in splitting.part_titles("x " * 40, 12)}

        self.assertEqual(len(sizes), 1)


class SplitTests(SplittingTestCase):
    def test_audio_that_fits_is_left_alone(self):
        episode = self.make(size=1000)

        self.assertIsNone(self.split(episode, 1000))
        self.assertEqual(self.cuts, [])
        self.assertFalse(episode.marker.exists())

    def test_audio_over_the_limit_is_cut_into_the_fewest_equal_parts_that_fit(self):
        episode = self.make(size=1000)

        parts = self.split(episode, 600)

        self.assertEqual([p.title for p in parts], ["Mi episodio (1-2)", "Mi episodio (2-2)"])
        self.assertTrue(all(0 < p.audio.stat().st_size <= 600 for p in parts))
        self.assertEqual(sum(p.audio.stat().st_size for p in parts), 1000)

    def test_a_third_part_is_made_when_two_would_be_too_big(self):
        episode = self.make(size=1000)

        parts = self.split(episode, 400)

        self.assertEqual(len(parts), 3)
        self.assertTrue(all(p.audio.stat().st_size <= 400 for p in parts))

    def test_the_audio_is_copied_not_re_encoded(self):
        self.split(self.make(size=1000), 600)

        for command in self.cuts:
            self.assertEqual(command[command.index("-c") + 1], "copy")
            self.assertIn("-map_metadata", command)

    def test_the_cuts_are_in_the_gaps_between_subtitles(self):
        episode = self.make(size=1000)

        self.split(episode, 600)

        # The 12 cues are 11 s apart; a gap is the second after each one, so the cut is in
        # the middle of one: a time ending in .500 that is a multiple of 11 s, past 10 s.
        cut = float(self.cuts[1][self.cuts[1].index("-ss") + 1])
        self.assertEqual(cut % 11, 10.5)

    def test_every_cue_goes_to_exactly_one_part_with_its_time_moved_to_the_part(self):
        episode = self.make(size=1000)

        parts = self.split(episode, 400)

        texts = []
        for part in parts:
            cues = parse_srt(part.subtitles.read_text(encoding="utf-8"))
            self.assertLess(cues[0]["start"], 1000)  # each part starts at its beginning
            texts += [cue["text"] for cue in cues]
        self.assertEqual(texts, [f"Frase {i}" for i in range(1, self.cues + 1)])

    def test_the_last_part_runs_to_the_end_of_the_audio(self):
        self.split(self.make(size=1000), 600)

        self.assertIn("-t", self.cuts[0])
        self.assertNotIn("-t", self.cuts[-1])

    def test_a_part_that_comes_out_over_the_limit_makes_it_try_one_more_part(self):
        self.heavy_first_part = 1.3  # a recording isn't the same size all through
        episode = self.make(size=1000)

        parts = self.split(episode, 600)

        self.assertEqual(len(parts), 3)
        self.assertTrue(all(p.audio.stat().st_size <= 600 for p in parts))
        self.assertEqual(len(list(episode.parts_dir.glob("*.mp3"))), 3)  # none left over

    def test_an_m4a_is_split_into_m4a_parts(self):
        parts = self.split(self.make(size=1000, suffix=".m4a"), 600)

        self.assertEqual({p.audio.suffix for p in parts}, {".m4a"})

    def test_subtitles_with_no_gaps_cannot_be_split_and_say_so(self):
        episode = self.make(size=1000, cues=1)

        with self.assertRaisesRegex(WorkflowError, "could not be split into parts of"):
            self.split(episode, 600)
        self.assertFalse(episode.marker.exists())

    def test_audio_with_no_subtitles_is_left_alone(self):
        episode = self.make(size=1000)
        (episode.audio_dir / f"{episode.stem}.srt").unlink()

        self.assertIsNone(self.split(episode, 600))

    def test_a_length_that_cannot_be_read_stops_the_split(self):
        episode = self.make(size=1000)

        with (
            mock.patch.object(tools, "audio_duration_ms", lambda path: None),
            self.assertRaisesRegex(WorkflowError, "length of the audio can't be read"),
        ):
            self.split(episode, 600)

    def test_a_failed_cut_leaves_no_parts_behind(self):
        episode = self.make(size=1000)

        def fail(command, **_):
            if len(self.cuts) == 1:
                raise WorkflowError("Command failed (1): ffmpeg")
            self.fake_ffmpeg(command)

        with mock.patch.object(tools, "run", fail), self.assertRaises(WorkflowError):
            self.split(episode, 600)

        self.assertEqual([f.name for f in episode.parts_dir.iterdir() if "(" in f.name], [])
        self.assertFalse(episode.marker.exists())


class LongAudioTests(SplittingTestCase):
    """LingQ also refuses audio over 120 minutes, however small the file is."""

    cues = 24
    cue_seconds = 600  # 24 cues of 10 minutes: four hours in all

    def part_minutes(self):
        """How long each cut was, in minutes."""
        return [(float(c[c.index("-t") + 1]) / 60) if "-t" in c else None for c in self.cuts]

    def test_audio_that_is_small_but_too_long_is_split_by_its_length(self):
        episode = self.make(size=100)

        parts = self.split(episode, 1000)  # far under the size limit

        self.assertEqual(len(parts), 3)
        lengths = [m for m in self.part_minutes() if m]
        self.assertTrue(all(m <= limits.MAX_PART_MINUTES for m in lengths), lengths)
        self.assertLessEqual(self.duration / 60000 - sum(lengths), limits.MAX_PART_MINUTES)

    def test_audio_under_the_length_limit_and_the_size_limit_is_left_alone(self):
        self.cues = 8  # 80 minutes
        self.duration = 8 * 601 * 1000 - 1000
        episode = self.make(size=100, cues=8)

        self.assertIsNone(self.split(episode, 1000))
        self.assertEqual(self.cuts, [])

    def test_a_length_that_cannot_be_read_does_not_split_audio_that_fits_the_size(self):
        episode = self.make(size=100)

        with mock.patch.object(tools, "audio_duration_ms", lambda path: None):
            self.assertIsNone(self.split(episode, 1000))


class WhereTheFilesGoTests(SplittingTestCase):
    def test_in_the_bulk_layout_the_parts_join_the_files_to_import_and_the_original_moves(self):
        episode = self.make(size=1000, bulk=True)

        parts = self.split(episode, 600)

        self.assertEqual({p.audio.parent for p in parts}, {episode.audio_dir})
        self.assertEqual(
            sorted(p.name for p in episode.audio_dir.iterdir()),
            sorted(f"Mi episodio ({n}-2).{x}" for n in (1, 2) for x in ("mp3", "srt")),
        )
        self.assertTrue((episode.extras_dir / "Mi episodio.mp3").is_file())
        self.assertTrue((episode.extras_dir / "Mi episodio.srt").is_file())
        self.assertTrue(episode.marker.is_file())

    def test_in_the_episode_layout_the_parts_go_in_a_parts_folder_and_the_original_stays(self):
        episode = self.make(size=1000, bulk=False)

        parts = self.split(episode, 600)

        self.assertEqual({p.audio.parent.name for p in parts}, {"parts"})
        self.assertTrue((episode.audio_dir / "Mi episodio.mp3").is_file())
        self.assertEqual(episode.marker.parent.name, "Extras")

    def test_the_marker_lists_the_parts_and_the_size_of_the_audio_that_was_split(self):
        episode = self.make(size=1000)

        self.split(episode, 600)

        saved = json.loads(episode.marker.read_text(encoding="utf-8"))
        self.assertEqual(saved["audio"], "Mi episodio.mp3")
        self.assertEqual(saved["audio_bytes"], 1000)
        self.assertEqual(
            [p["title"] for p in saved["parts"]], ["Mi episodio (1-2)", "Mi episodio (2-2)"]
        )


class RunningAgainTests(SplittingTestCase):
    def test_an_episode_that_was_split_is_left_alone(self):
        episode = self.make(size=1000)
        self.split(episode, 600)
        self.cuts.clear()

        self.assertIsNone(self.split(episode, 600))
        self.assertEqual(self.cuts, [])

    def test_the_parts_are_found_again_in_either_layout(self):
        for bulk in (True, False):
            with self.subTest(bulk=bulk):
                self.folder = self.folder.parent / f"Lista {bulk}__PLX"  # a folder has one layout
                episode = self.make(size=1000, bulk=bulk, stem=f"Ep {bulk}")
                made = self.split(episode, 600)

                found = splitting.parts_of(self.folder, [episode.stem])

                self.assertEqual(found[episode.stem], made)

    def test_a_lower_limit_splits_it_again_into_more_parts_and_removes_the_old_ones(self):
        episode = self.make(size=1000)
        self.split(episode, 600)

        parts = self.split(episode, 400)

        self.assertEqual(len(parts), 3)
        self.assertEqual(
            sorted(p.name for p in episode.audio_dir.glob("*.mp3")),
            sorted(f"Mi episodio ({n}-3).mp3" for n in (1, 2, 3)),
        )

    def test_a_higher_limit_keeps_the_parts_that_were_made(self):
        episode = self.make(size=1000)
        made = self.split(episode, 600)

        self.assertIsNone(self.split(episode, 900))
        self.assertEqual(splitting.parts_of(self.folder, ["Mi episodio"])["Mi episodio"], made)

    def test_audio_that_was_downloaded_again_is_split_again(self):
        episode = self.make(size=1000, bulk=False)
        self.split(episode, 600)
        (episode.audio_dir / "Mi episodio.mp3").write_bytes(b"b" * 1200)

        self.assertEqual(splitting.parts_of(self.folder, ["Mi episodio"]), {})  # out of date
        parts = self.split(episode, 600)

        self.assertEqual(len(parts), 3)

    def test_audio_that_is_back_in_the_folder_after_a_rebuild_is_put_away_not_cut_again(self):
        episode = self.make(size=1000, bulk=True)
        self.split(episode, 600)
        self.cuts.clear()
        (episode.audio_dir / "Mi episodio.mp3").write_bytes(b"a" * 1000)  # as it was
        (episode.audio_dir / "Mi episodio.srt").write_text(srt_text(self.cues), encoding="utf-8")

        self.assertIsNone(self.split(episode, 600))

        self.assertEqual(self.cuts, [])
        self.assertFalse((episode.audio_dir / "Mi episodio.mp3").exists())

    def test_audio_that_now_fits_is_not_split_and_the_old_parts_are_removed(self):
        episode = self.make(size=1000, bulk=False)
        self.split(episode, 600)
        (episode.audio_dir / "Mi episodio.mp3").write_bytes(b"b" * 500)

        self.assertIsNone(self.split(episode, 600))

        self.assertEqual(list(episode.parts_dir.iterdir()), [])
        self.assertFalse(episode.marker.exists())

    def test_a_part_that_went_missing_means_the_episode_is_split_again(self):
        episode = self.make(size=1000, bulk=False)
        parts = self.split(episode, 600)
        parts[0].audio.unlink()

        self.assertEqual(splitting.parts_of(self.folder, ["Mi episodio"]), {})
        self.assertEqual(len(self.split(episode, 600)), 2)

    def test_a_damaged_marker_means_the_episode_is_split_again(self):
        episode = self.make(size=1000, bulk=False)
        self.split(episode, 600)
        episode.marker.write_text("{not json", encoding="utf-8")

        self.assertEqual(len(self.split(episode, 600)), 2)


class SplitEpisodesTests(SplittingTestCase):
    def run_split(self, episodes, limit):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return splitting.split_episodes(episodes, limit), out.getvalue()

    def test_it_says_what_it_split_and_stays_quiet_about_the_rest(self):
        big, small = self.make(size=1000, stem="Grande"), self.make(size=100, stem="Chico")

        result, text = self.run_split([big, small], 600)

        self.assertEqual(result.split, [("Grande", 2)])
        self.assertIn("Splitting Grande\n  Split into 2 parts", text)
        self.assertNotIn("Chico", text)

    def test_an_episode_that_cannot_be_split_does_not_stop_the_others(self):
        broken = self.make(size=1000, stem="Roto", cues=1)
        fine = self.make(size=1000, stem="Bien")

        result, text = self.run_split([broken, fine], 600)

        self.assertEqual([stem for stem, _ in result.failed], ["Roto"])
        self.assertEqual(result.split, [("Bien", 2)])
        self.assertIn("SPLIT FAILED: Roto", text)

    def test_the_episodes_of_a_folder_are_found_by_name(self):
        self.make(size=1000, stem="Uno")
        self.make(size=100, stem="Dos")

        with contextlib.redirect_stdout(io.StringIO()):
            result = splitting.split_collection(self.folder, ["Uno", "Dos", "Tres"], 600)

        self.assertEqual(result.split, [("Uno", 2)])


if __name__ == "__main__":
    unittest.main()
