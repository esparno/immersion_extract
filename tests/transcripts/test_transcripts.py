"""Unit tests for caption selection, transcript cleanup, grouping and quality checks."""

import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the project root on sys.path)
from helpers import profile_for

from immersion_extract import errors, files
from immersion_extract.sources import youtube
from immersion_extract.transcripts import grouping, macwhisper, quality, subtitles


def cue(start, end, text, speaker=None):
    result = {"start": start, "end": end, "text": text}
    if speaker:
        result["speaker"] = speaker
    return result


def joined_text(cues):
    return " ".join(c["text"] for c in cues)


class CaptionSelectionTests(unittest.TestCase):
    def test_manual_and_auto_are_selected_independently(self):
        vtt = [{"ext": "vtt"}]
        info = {"subtitles": {"es-419": vtt}, "automatic_captions": {"es": vtt, "ko": vtt}}

        self.assertEqual(youtube.select_subtitle(info, profile_for("es"), "manual"), "es-419")
        self.assertEqual(youtube.select_subtitle(info, profile_for("es"), "auto"), "es")
        self.assertIsNone(youtube.select_subtitle(info, profile_for("ko"), "manual"))
        self.assertEqual(youtube.select_subtitle(info, profile_for("ko"), "auto"), "ko")


class WebVttTests(unittest.TestCase):
    VTT = (
        "\ufeffWEBVTT - a show\n\nNOTE written by hand\n\nSTYLE\n::cue { color: red }\n\n"
        "intro\n00:01.500 --> 00:03.000 align:start position:0%\n<v Ana>Hola a todos</v>\n\n"
        "01:00:00.250 --> 01:00:02.000\nSegunda línea\nque sigue\n"
    )

    def test_vtt_becomes_srt_with_hours_notes_and_settings_removed(self):
        srt = subtitles.vtt_to_srt(self.VTT)

        self.assertEqual(
            srt,
            "1\n00:00:01,500 --> 00:00:03,000\n<v Ana>Hola a todos</v>\n\n"
            "2\n01:00:00,250 --> 01:00:02,000\nSegunda línea\nque sigue\n",
        )

    def test_the_converted_text_reads_as_cues_without_markup(self):
        cues = subtitles.parse_srt(subtitles.vtt_to_srt(self.VTT))

        self.assertEqual(
            [(c["start"], c["end"], c["text"]) for c in cues],
            [(1500, 3000, "Hola a todos"), (3600250, 3602000, "Segunda línea que sigue")],
        )

    def test_a_cue_with_no_timing_or_an_unreadable_time_is_refused(self):
        for bad in ("WEBVTT\n\njust words\n", "WEBVTT\n\n00:01 --> soon\nhi\n"):
            with self.subTest(bad), self.assertRaises(errors.WorkflowError):
                subtitles.vtt_to_srt(bad)


class TextCleanupTests(unittest.TestCase):
    def test_prepare_text_removes_only_markup_labels_and_stage_directions(self):
        cases = {
            "<i>italics</i>": "italics",
            "<b>bold</b> <u>underline</u>": "bold underline",
            "{\\an8}positioned": "positioned",
            "line one\\Nline two": "line one line two",
            "caf&eacute; &amp; tea": "café & tea",
            "[music]": "",
            "[MUSIC]": "",
            "♪": "",
            "[music]\nHello": "Hello",
            "Speaker 1: Hello": "Hello",
            "HABLANTE A: Hola": "Hola",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(subtitles.prepare_text(raw, profile_for("es").cleanup), expected)

    def test_parse_srt_keeps_disfluencies_and_drops_speaker_labels(self):
        source = (
            "1\n00:00:01,000 --> 00:00:02,000\nSPEAKER 1: Eh, eh, yo... yo creo.\n\n"
            "2\n00:00:02,100 --> 00:00:03,000\nSí, sí.\n"
        )
        cues = subtitles.parse_srt(source, cleanup=profile_for("es").cleanup)

        self.assertEqual([c["text"] for c in cues], ["Eh, eh, yo... yo creo.", "Sí, sí."])
        self.assertNotIn("SPEAKER", subtitles.render_srt(cues))
        quality.audit(cues, subtitles.render_srt(cues), auto_captions=True)

    def test_parse_srt_accepts_byte_order_mark_and_windows_line_endings(self):
        source = "﻿1\r\n00:00:01,000 --> 00:00:02,000\r\nHola\r\n"

        self.assertEqual(subtitles.parse_srt(source), [cue(1000, 2000, "Hola")])

    def test_slug_makes_safe_folder_names(self):
        cases = {
            "Title: A/B": "Title A B",
            "  hello  ": "hello",
            "...": "Untitled",
            "   ": "Untitled",
            "a" * 90: "a" * 88,
            "a" * 87 + " " + "b" * 10: "a" * 87,  # no trailing space after truncation
            "오늘의 이야기": "오늘의 이야기",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(files.slug(raw), expected)


class MacWhisperParsingTests(unittest.TestCase):
    def test_overlapping_speakers_are_kept_without_labels(self):
        cues = subtitles.parse_macwhisper_json(
            {
                "segments": [
                    cue(0, 2100, "어, 저는... 저는요", "Speaker 1"),
                    cue(1900, 3100, "네, 네", "Speaker 2"),
                ]
            }
        )

        self.assertEqual([c["text"] for c in cues], ["어, 저는... 저는요", "네, 네"])
        self.assertNotIn("Speaker", subtitles.render_srt(cues))

    def test_small_timing_glitches_are_repaired_without_reordering_words(self):
        # Shapes seen in real output: a late comma and a zero-length word.
        cues = subtitles.parse_macwhisper_json(
            {
                "segments": [
                    cue(219440, 219760, ","),
                    cue(219100, 222380, "Los gobiernos"),
                    cue(222620, 222620, "de"),
                    cue(223000, 224000, "México."),
                ]
            }
        )

        self.assertEqual(
            cues,
            [
                cue(219100, 219760, ","),
                cue(219100, 222380, "Los gobiernos"),
                cue(222620, 222720, "de"),
                cue(223000, 224000, "México."),
            ],
        )

    def test_large_timing_errors_are_still_rejected(self):
        with self.assertRaises(errors.WorkflowError):
            subtitles.parse_macwhisper_json(
                {"segments": [cue(60_000, 61_000, "late"), cue(1000, 2000, "early")]}
            )

    def test_segment_ending_before_it_starts_is_rejected(self):
        with self.assertRaises(errors.WorkflowError):
            subtitles.parse_macwhisper_json({"segments": [cue(200, 100, "bad")]})


class GroupingTests(unittest.TestCase):
    def test_korean_words_group_into_sentences(self):
        # Word-level segments whose one-word sentence endings must not be stranded.
        words = [
            cue(0, 250, "오늘"),
            cue(400, 2200, "저녁에 무엇을"),
            cue(2400, 2600, "먹을"),
            cue(2800, 4300, "거예요?"),
            cue(4500, 4800, "저는"),
            cue(5000, 5500, "점심에"),
            cue(5700, 6100, "김밥을"),
            cue(6300, 8000, "먹었어요."),
        ]
        grouped = grouping.group_macwhisper_cues(words, profile_for("ko"))

        self.assertEqual(
            grouped,
            [
                cue(0, 4300, "오늘 저녁에 무엇을 먹을 거예요?"),
                cue(4500, 8000, "저는 점심에 김밥을 먹었어요."),
            ],
        )
        quality.audit(grouped, subtitles.render_srt(grouped))  # raises if the SRT differs

    def test_continuous_speech_is_split_without_losing_words(self):
        # 30 seconds with no punctuation or pauses, including fillers and repeats.
        segments = [
            cue(i * 1000, (i + 1) * 1000, "eh, yo... yo" if i % 4 == 0 else f"palabra{i}")
            for i in range(30)
        ]
        grouped = grouping.group_macwhisper_cues(segments, profile_for("es"))

        self.assertGreaterEqual(len(grouped), 4)
        self.assertLessEqual(max(c["end"] - c["start"] for c in grouped), 8000)
        self.assertEqual(joined_text(grouped), joined_text(segments))
        self.assertEqual(grouped[-1]["end"], 30000)

    def test_speaker_changes_split_but_short_sentence_tails_stay(self):
        segments = [
            cue(0, 3500, "이렇게 얇고 넓게 부친 음식을", "Speaker 1"),
            cue(3500, 7900, "전이라고도 할 수", "Speaker 1"),
            cue(8050, 8700, "있어요.", "Speaker 1"),
            cue(8500, 9000, "네, 네.", "Speaker 2"),
        ]
        grouped = grouping.group_macwhisper_cues(segments, profile_for("ko"))

        self.assertEqual(len(grouped), 2)
        self.assertTrue(grouped[0]["text"].endswith("할 수 있어요."))
        self.assertEqual(grouped[0]["end"], 8700)
        self.assertEqual(grouped[1]["start"], 8500)
        self.assertTrue(all("speaker" not in c for c in grouped))

    def test_single_long_segment_is_left_unchanged(self):
        source = [cue(1000, 13000, "Aunque, eh... me parece muy interesante, sí, sí.")]

        self.assertEqual(grouping.group_macwhisper_cues(source, profile_for("es")), source)


class FormatTests(unittest.TestCase):
    def test_json_and_srt_output_are_regrouped_the_same_way(self):
        segments = [
            cue(0, 250, "오늘"),
            cue(400, 2200, "저녁에 무엇을"),
            cue(2400, 2600, "먹을"),
            cue(2800, 4300, "거예요?"),
            cue(4500, 4800, "저는"),
            cue(5000, 8000, "김밥을 먹었어요."),
        ]
        expected = [
            cue(0, 4300, "오늘 저녁에 무엇을 먹을 거예요?"),
            cue(4500, 8000, "저는 김밥을 먹었어요."),
        ]
        with tempfile.TemporaryDirectory() as td:
            as_json = Path(td) / "macwhisper.json"
            as_json.write_text(json.dumps({"segments": segments}), encoding="utf-8")
            as_srt = Path(td) / "macwhisper.srt"
            as_srt.write_text(subtitles.render_srt(segments), encoding="utf-8")

            for path in (as_json, as_srt):
                with self.subTest(format=path.suffix):
                    cues = macwhisper.read_transcript(path)
                    regrouped = grouping.group_macwhisper_cues(cues, profile_for("ko"))
                    self.assertEqual(regrouped, expected)


class AuditWarningTests(unittest.TestCase):
    TEN_MINUTES_MS = 600_000

    def warnings_for(self, text="Hello", start=0, end=1000, audio_ms=None):
        cues = [cue(start, end, text)]
        report = quality.audit(cues, subtitles.render_srt(cues), audio_ms)
        return " ".join(report["warnings"])

    def test_warns_above_6000_words(self):
        self.assertNotIn("6,000", self.warnings_for(" ".join(["word"] * 6000)))
        self.assertIn("6,000", self.warnings_for(" ".join(["word"] * 6001)))

    def test_warns_when_transcript_ends_long_before_audio(self):
        early = self.warnings_for(end=10_000, audio_ms=self.TEN_MINUTES_MS)
        close = self.warnings_for(end=580_000, audio_ms=self.TEN_MINUTES_MS)

        self.assertIn("before the audio", early)
        self.assertNotIn("before the audio", close)

    def test_warns_when_first_cue_starts_late(self):
        late = self.warnings_for(start=100_000, end=101_000, audio_ms=self.TEN_MINUTES_MS)

        self.assertIn("unusually late", late)

    def test_no_timing_warnings_for_unknown_or_short_audio(self):
        self.assertEqual(self.warnings_for(audio_ms=None), "")
        self.assertEqual(self.warnings_for(audio_ms=30_000), "")


if __name__ == "__main__":
    unittest.main()
