"""Tests for language codes and the settings that depend on the language."""

import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the project root on sys.path)
from helpers import profile_for

from lingq_videos import errors, grouping, languages, quality, settings, subtitles, youtube

VTT = [{"ext": "vtt"}]


def cue(start, end, text):
    return {"start": start, "end": end, "text": text}


def load(text):
    """The language settings in some config.ini text."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.ini"
        path.write_text(text, encoding="utf-8")
        return settings.load_settings(path)


class CodeTests(unittest.TestCase):
    def test_any_language_code_is_accepted_and_tidied(self):
        for given, expected in (("ko", "ko"), ("FR", "fr"), ("pt-BR", "pt-br"), ("yue", "yue")):
            self.assertEqual(languages.language_code(given), expected)

    def test_things_that_are_not_codes_are_refused(self):
        for bad in ("", "korean", "k", "es_MX", "1", "ko-", "pt br"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                languages.language_code(bad)

    def test_a_common_wrong_code_says_what_was_probably_meant(self):
        with self.assertRaisesRegex(ValueError, 'did you mean "ja"'):
            languages.language_code("jp")

    def test_codes_for_the_same_language_are_recognized(self):
        self.assertTrue(languages.same_language("pt", "pt-BR"))
        self.assertTrue(languages.same_language("es-419", "ES"))
        self.assertFalse(languages.same_language("ko", "es"))
        self.assertEqual(languages.base_language("zh-Hans"), "zh")


class ProfileTests(unittest.TestCase):
    def profile(self, config, code):
        return languages.resolve_profile(code, load(config).languages)

    def test_a_language_with_no_settings_gets_the_general_limits(self):
        profile = languages.resolve_profile("fr")

        self.assertEqual((profile.target_ms, profile.max_ms, profile.max_chars), (5000, 8000, 120))
        self.assertTrue(profile.join_with_space)
        self.assertEqual((profile.youtube_code, profile.macwhisper_code), ("fr", "fr"))
        self.assertFalse(profile.has_markers)

    def test_korean_and_spanish_have_their_own_built_in_lengths(self):
        self.assertEqual(languages.resolve_profile("ko").max_chars, 90)
        self.assertEqual(languages.resolve_profile("es").max_chars, 120)

    def test_settings_replace_the_numbers_most_specific_first(self):
        config = "[languages]\nmax_chars = 100\nmax_seconds = 9\n[languages.ja]\nmax_chars = 70\n"

        self.assertEqual(self.profile(config, "ja").max_chars, 70)
        self.assertEqual(self.profile(config, "ja").max_ms, 9000)
        self.assertEqual(self.profile(config, "fr").max_chars, 100)

    def test_a_regional_code_uses_the_settings_of_its_language(self):
        config = "[languages.pt]\nmax_chars = 80\n[languages.pt-br]\nmax_seconds = 6\n"

        profile = self.profile(config, "pt-br")

        self.assertEqual((profile.max_chars, profile.max_ms), (80, 6000))
        self.assertEqual(self.profile(config, "pt-pt").max_chars, 80)

    def test_cleanup_lists_are_added_together_for_a_language(self):
        config = (
            "[languages]\nremove_markers =\n    [music]\n    [applause]\nspeaker_labels = speaker\n"
            "[languages.es]\nremove_markers =\n    [música]\nspeaker_labels = hablante\n"
        )

        spanish = self.profile(config, "es").cleanup
        french = self.profile(config, "fr").cleanup

        self.assertEqual(spanish.markers, {"[music]", "[applause]", "[música]"})
        self.assertEqual(french.markers, {"[music]", "[applause]"})
        self.assertTrue(spanish.speaker_label.match("Hablante 2: hola"))
        self.assertTrue(spanish.speaker_label.match("SPEAKER 1: hello"))
        self.assertFalse(french.speaker_label.match("Hablante 2: hola"))

    def test_markers_may_contain_commas(self):
        config = "[languages]\nremove_markers =\n    [music, applause]\n    (laughs, softly)\n"

        markers = self.profile(config, "en").cleanup.markers

        self.assertEqual(markers, {"[music, applause]", "(laughs, softly)"})

    def test_with_no_lists_nothing_is_cleaned_up(self):
        text = "[music]\nSpeaker 1: Hello"

        cleanup = languages.resolve_profile("en").cleanup

        self.assertEqual(subtitles.prepare_text(text, cleanup), "[music] Speaker 1: Hello")

    def test_languages_written_without_spaces_come_from_the_list(self):
        config = "[languages]\nno_space_languages = ja, zh, th\n"

        self.assertFalse(self.profile(config, "ja").join_with_space)
        self.assertFalse(self.profile(config, "zh-Hans").join_with_space)
        self.assertTrue(self.profile(config, "ko").join_with_space)
        self.assertTrue(languages.resolve_profile("ja").join_with_space)  # no list, no rule

    def test_separate_variants_are_listed_by_language(self):
        config = "[languages]\nseparate_variants = zh, sr\n"

        self.assertTrue(self.profile(config, "zh-hant").separate)
        self.assertFalse(self.profile(config, "pt-br").separate)

    def test_codes_for_the_other_tools_come_from_the_language_unless_set(self):
        config = (
            "[languages.pt-br]\nyoutube_code = pt-BR\nmacwhisper_code = pt\n"
            "[languages.zh]\nmacwhisper_code = zh\n"
        )

        self.assertEqual(self.profile(config, "pt-br").youtube_code, "pt-br")
        self.assertEqual(self.profile(config, "pt-br").macwhisper_code, "pt")
        self.assertEqual(self.profile(config, "zh-hans").macwhisper_code, "zh")
        # With nothing set, MacWhisper gets only the language, and YouTube gets the whole code.
        plain = languages.resolve_profile("pt-br")
        self.assertEqual((plain.youtube_code, plain.macwhisper_code), ("pt-br", "pt"))

    def test_the_maximum_may_not_be_less_than_the_target(self):
        with self.assertRaisesRegex(ValueError, "max_seconds"):
            self.profile("[languages]\ntarget_seconds = 9\nmax_seconds = 4\n", "fr")


class ConfigTests(unittest.TestCase):
    def test_the_default_language_is_read_and_tidied(self):
        self.assertEqual(load("[output]\nlanguage = ES\n").language, "es")
        self.assertIsNone(load("").language)

    def test_models_can_be_set_for_any_language(self):
        loaded = load("[models]\nfr = a:b\npt-BR = c:d\ndefault = e:f\n")

        self.assertEqual(loaded.models, {"fr": "a:b", "pt-br": "c:d", "default": "e:f"})

    def test_mistakes_in_language_settings_are_reported(self):
        mistakes = (
            "[output]\nlanguage = korean\n",
            "[output]\nlanguage = jp\n",
            "[languages]\nmax_chars = many\n",
            "[languages]\nmax_chars = 0\n",
            "[languages]\nprefer_original = maybe\n",
            "[languages]\nno_space_languages = japanese\n",
            "[languages]\nyoutube_code = pt\n",  # a setting for one language only
            "[languages.es]\nno_space_languages = ja\n",  # a setting for all languages only
            "[languages.es]\ncaption_variants =\n    pt-br\n",  # not a Spanish code
            "[languages.not a code]\nmax_chars = 5\n",
            "[languages.es]\nmystery = 1\n",
        )
        for content in mistakes:
            with self.subTest(content=content), self.assertRaises(errors.WorkflowError):
                load(content)

    def test_the_example_config_has_the_language_settings_it_describes(self):
        loaded = settings.load_settings(helpers.ROOT / "config.example.ini")

        self.assertEqual(loaded.language, "es")
        self.assertIn("ja", loaded.languages.no_space)
        self.assertEqual(loaded.languages.by_code["ko"]["max_chars"], 90)
        spanish = languages.resolve_profile("es", loaded.languages)
        self.assertEqual(spanish.caption_variants[:3], ("es", "es-419", "es-mx"))
        self.assertIn("[música]", spanish.cleanup.markers)
        self.assertIn("[music]", spanish.cleanup.markers)


class NoSpaceGroupingTests(unittest.TestCase):
    def grouped(self, code, cues):
        return grouping.group_macwhisper_cues(cues, profile_for(code))

    def test_pieces_are_joined_without_a_space_in_a_language_without_spaces(self):
        cues = [cue(0, 1000, "今日は"), cue(1000, 2000, "いい天気ですね。")]

        self.assertEqual(self.grouped("ja", cues), [cue(0, 2000, "今日はいい天気ですね。")])

    def test_pieces_are_still_joined_with_a_space_everywhere_else(self):
        cues = [cue(0, 1000, "Hola"), cue(1000, 2000, "amigos.")]

        self.assertEqual(self.grouped("es", cues), [cue(0, 2000, "Hola amigos.")])

    def test_a_long_run_is_split_at_the_character_limit_without_losing_text(self):
        cues = [cue(i * 1000, i * 1000 + 900, "あいうえお") for i in range(40)]

        result = self.grouped("ja", cues)

        self.assertGreater(len(result), 1)
        self.assertEqual("".join(c["text"] for c in result), "あいうえお" * 40)

    def test_a_short_tail_stays_with_its_sentence_by_characters_not_words(self):
        cues = [cue(0, 4000, "今日は本当にとてもいい天気で"), cue(4100, 5000, "すね。")]

        result = self.grouped("ja", cues)

        self.assertEqual([c["text"] for c in result], ["今日は本当にとてもいい天気ですね。"])

    def test_the_word_count_warning_is_skipped_without_spaces(self):
        cues = [cue(i, i + 1, f"word{i}") for i in range(0, 7000)]
        srt = subtitles.render_srt(cues)

        with_count = quality.audit(cues, srt)
        without = quality.audit(cues, srt, count_words=False)

        self.assertTrue(any("space-delimited" in w for w in with_count["warnings"]))
        self.assertEqual(without["warnings"], [])


class SentenceEndTests(unittest.TestCase):
    def test_sentence_ends_in_other_scripts_end_a_subtitle(self):
        for text in ("هل أنت بخير؟", "यह एक वाक्य है।", "میں ٹھیک ہوں۔", "これは文です。"):
            with self.subTest(text=text):
                self.assertTrue(grouping.SENTENCE_END_RE.search(text))


class CaptionChoiceTests(unittest.TestCase):
    def manual(self, *codes):
        return {"subtitles": {code: VTT for code in codes}}

    def profile(self, extra, code="es"):
        config = f"[languages.es]\ncaption_variants =\n    es-mx\n    es-419\n{extra}\n"
        return languages.resolve_profile(code, load(config).languages)

    def test_the_preferred_variants_are_tried_in_order_then_any_other(self):
        profile = self.profile("")

        pick = lambda *codes: youtube.select_subtitle(self.manual(*codes), profile, "manual")
        self.assertEqual(pick("es-es", "es-419", "es-mx"), "es-mx")
        self.assertEqual(pick("es-es", "es-419"), "es-419")
        self.assertEqual(pick("es-es", "es-ar"), "es-es")  # anything in Spanish is better than none
        self.assertEqual(pick("es", "es-es"), "es")  # the plain code comes before other variants
        self.assertIsNone(pick("fr", "ko"))  # never another language

    def test_a_language_code_with_a_region_prefers_that_region_then_the_rest(self):
        profile = languages.resolve_profile("es-mx")

        pick = lambda *codes: youtube.select_subtitle(self.manual(*codes), profile, "manual")
        self.assertEqual(pick("es", "es-es", "es-mx"), "es-mx")
        self.assertEqual(pick("es", "es-es"), "es")

    def test_a_missing_track_with_no_files_is_not_chosen(self):
        info = {"subtitles": {"es-mx": [], "es": VTT}}

        self.assertEqual(youtube.select_subtitle(info, self.profile(""), "manual"), "es")

    def test_the_original_automatic_track_is_the_one_marked_orig(self):
        info = {"automatic_captions": {"es": VTT, "es-orig": VTT, "ko": VTT, "ko-orig": VTT}}
        first = self.profile("prefer_original = no")
        original_first = self.profile("prefer_original = yes")

        self.assertEqual(youtube.select_subtitle(info, first, "auto"), "es")
        self.assertEqual(youtube.select_subtitle(info, original_first, "auto"), "es-orig")

    def test_the_original_manual_track_is_the_one_named_as_the_videos_language(self):
        info = {**self.manual("es-mx", "es-es"), "language": "es-ES"}

        normal = youtube.plan_captions(info, self.profile("prefer_original = no"), "manual")
        first = self.profile("prefer_original = yes")
        original_first = youtube.plan_captions(info, first, "manual")

        self.assertEqual(normal, ("es-mx", None))
        self.assertEqual(original_first, ("es-es", None))

    def test_the_original_is_preferred_unless_the_settings_say_otherwise(self):
        info = {**self.manual("es-mx", "es-es"), "language": "es-es"}

        self.assertTrue(languages.resolve_profile("es").prefer_original)
        self.assertEqual(youtube.plan_captions(info, self.profile(""), "manual"), ("es-es", None))

    def test_both_keeps_the_other_one_too(self):
        info = {**self.manual("es-mx", "es-es"), "language": "es-es"}

        mine = youtube.plan_captions(
            info, self.profile("save_both = yes\nprefer_original = no"), "manual"
        )
        theirs = youtube.plan_captions(
            info, self.profile("save_both = yes\nprefer_original = yes"), "manual"
        )

        self.assertEqual(mine, ("es-mx", "es-es"))
        self.assertEqual(theirs, ("es-es", "es-mx"))

    def test_both_saves_nothing_extra_when_the_original_is_unknown_or_the_same(self):
        profile = self.profile("save_both = yes")

        unknown = youtube.plan_captions(self.manual("es-mx", "es-es"), profile, "manual")
        only = {**self.manual("es-mx"), "language": "es-mx"}
        same = youtube.plan_captions(only, profile, "manual")

        self.assertEqual(unknown, ("es-mx", None))
        self.assertEqual(same, ("es-mx", None))

    def test_a_hint_lists_the_manual_tracks_and_original_when_nothing_matches(self):
        info = {
            "subtitles": {"ko": VTT},
            "automatic_captions": {"ko-orig": VTT, **{f"x{i}": VTT for i in range(50)}},
        }

        hint = youtube.caption_hint(info, languages.resolve_profile("fr"))

        self.assertIn('No captions in "fr"', hint)
        self.assertIn("ko, ko-orig", hint)
        self.assertNotIn("x1", hint)  # the machine translations are not listed
        self.assertIn("youtube_code", hint)

    def test_there_is_no_hint_when_captions_match_or_the_video_has_none(self):
        profile = languages.resolve_profile("ko")

        self.assertIsNone(youtube.caption_hint({"subtitles": {"ko": VTT}}, profile))
        self.assertIsNone(youtube.caption_hint({}, profile))


class SpokenLanguageTests(unittest.TestCase):
    def audio(self, language, note=None):
        return {"vcodec": "none", "acodec": "opus", "language": language, "format_note": note}

    def test_a_video_marked_with_its_own_audio_is_judged_by_that_audio(self):
        info = {  # what a real video with an original and a dubbed track looks like
            "language": "ko",
            "formats": [
                self.audio("ko", "Korean original, medium"),
                self.audio("en-US", "English (US) (default), medium"),
            ],
        }

        self.assertEqual(youtube.spoken_languages(info), {"ko"})
        self.assertIsNone(youtube.language_warning(info, languages.resolve_profile("ko")))
        english = languages.resolve_profile("en")
        self.assertIn("seems to be in ko", youtube.language_warning(info, english))

    def test_without_marked_audio_the_videos_language_and_orig_tracks_are_used(self):
        info = {"language": "es", "automatic_captions": {"es-orig": VTT, "es": VTT}, "formats": []}

        self.assertEqual(youtube.spoken_languages(info), {"es"})
        self.assertIsNone(youtube.language_warning(info, languages.resolve_profile("es-mx")))
        self.assertIn('not "ko"', youtube.language_warning(info, languages.resolve_profile("ko")))

    def test_a_video_with_one_unmarked_audio_track_is_judged_by_it(self):
        info = {"formats": [self.audio("es")]}

        self.assertEqual(youtube.spoken_languages(info), {"es"})

    def test_no_information_means_no_warning(self):
        self.assertEqual(youtube.spoken_languages({"formats": [{"vcodec": "avc1"}]}), set())
        self.assertIsNone(youtube.language_warning({}, languages.resolve_profile("fr")))

    def test_a_regional_code_is_never_a_mismatch(self):
        info = {"language": "es"}

        for code in ("es", "es-mx", "es-419"):
            self.assertIsNone(youtube.language_warning(info, languages.resolve_profile(code)))


if __name__ == "__main__":
    unittest.main()
