"""Tests for config.ini."""

import dataclasses
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, FakeToolsTestCase

from immersion_extract import config_ini, errors, run_options


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "config.ini"

    def load(self, content):
        self.config.write_text(content, encoding="utf-8")
        return config_ini.load_settings(self.config)

    def test_defaults_without_a_config_file(self):
        loaded = config_ini.load_settings(self.config)

        self.assertEqual(loaded.output_dir, Path.home() / "Lingq_Videos")
        self.assertEqual(loaded.macwhisper, "no_manual")
        self.assertEqual(loaded.priority, ("manual", "macwhisper", "auto"))
        self.assertEqual(loaded.transcript_format, "srt")
        self.assertEqual(loaded.models, {})

    def test_splitting_is_off_unless_a_layout_setting_turns_it_on(self):
        defaults = config_ini.load_settings(self.config)
        self.assertEqual((defaults.split_bulk, defaults.split_episode), (False, False))

        loaded = self.load("[split]\nsplit_bulk = yes\n")
        self.assertEqual((loaded.split_bulk, loaded.split_episode), (True, False))

        loaded = self.load("[split]\nsplit_episode = yes\n")
        self.assertEqual((loaded.split_bulk, loaded.split_episode), (False, True))

        with self.assertRaises(errors.WorkflowError):
            self.load("[split]\nsplit_bulk = maybe\n")

    def test_the_size_over_which_audio_is_split(self):
        self.assertIsNone(config_ini.load_settings(self.config).max_audio_mb)
        self.assertEqual(self.load("[split]\nmax_audio_mb = 100\n").max_audio_mb, 100)
        self.assertEqual(self.load("[split]\nmax_audio_mb = 200\n").max_audio_mb, 200)

    def test_a_size_over_what_lingq_accepts_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(
            errors.WorkflowError, "max_audio_mb under \\[split\\] can't be over 200 MB: LingQ"
        ):
            self.load("[split]\nmax_audio_mb = 250\n")

    def test_a_size_that_is_not_a_number_or_not_positive_is_refused(self):
        for value in ("big", "0", "-5"):
            with self.subTest(value), self.assertRaises(errors.WorkflowError):
                self.load(f"[split]\nmax_audio_mb = {value}\n")

    def test_the_lingq_api_key_setting(self):
        self.assertIsNone(config_ini.load_settings(self.config).lingq_api_key)
        self.assertEqual(self.load("[lingq]\napi_key = abc123\n").lingq_api_key, "abc123")
        with self.assertRaises(errors.WorkflowError):
            self.load("[lingq]\napi_key =\n")
        with self.assertRaises(errors.WorkflowError):
            self.load("[lingq]\ntoken = abc\n")

    def test_uploading_is_off_unless_a_layout_setting_turns_it_on(self):
        defaults = config_ini.load_settings(self.config)
        self.assertEqual((defaults.upload_bulk, defaults.upload_episode), (False, False))

        loaded = self.load("[lingq]\nupload_bulk = yes\nupload_episode = no\n")
        self.assertEqual((loaded.upload_bulk, loaded.upload_episode), (True, False))

        loaded = self.load("[lingq]\nupload_episode = TRUE\n")
        self.assertEqual((loaded.upload_bulk, loaded.upload_episode), (False, True))

        with self.assertRaises(errors.WorkflowError):
            self.load("[lingq]\nupload_bulk = maybe\n")

    def test_the_example_config_does_not_turn_uploading_on(self):
        example = config_ini.load_settings(ROOT / "config.example.ini")

        self.assertEqual((example.upload_bulk, example.upload_episode), (False, False))
        self.assertIsNone(example.lingq_api_key)

    def test_source_sections_are_empty_by_default_and_the_example_sets_none(self):
        self.assertEqual(config_ini.load_settings(self.config).sources, {})
        self.assertEqual(config_ini.load_settings(ROOT / "config.example.ini").sources, {})

    def test_each_source_can_set_its_own_macwhisper_priority_and_episode_list(self):
        loaded = self.load(
            "[sources.youtube]\nmacwhisper = never\n"
            "[sources.podcast]\nMacWhisper = always\npriority = manual, macwhisper\n"
            "episode_list = RSS\n"
        )

        self.assertEqual(loaded.sources["youtube"], config_ini.SourceSettings("never", None, None))
        self.assertEqual(
            loaded.sources["podcast"],
            config_ini.SourceSettings("always", ("manual", "macwhisper"), "rss"),
        )
        self.assertEqual(loaded.macwhisper, "no_manual")  # the general settings are untouched

    def test_source_settings_are_checked(self):
        for bad in (
            "[sources.youtube]\nepisode_list = rss\n",  # only podcasts have episode lists
            "[sources.youtube]\nmacwhisper = sometimes\n",
            "[sources.podcast]\npriority = manual, manual\n",
            "[sources.podcast]\nepisode_list = both\n",
            "[sources.podcast]\nmacwhisper = missing_any\n",  # podcasts have no automatic captions
            "[sources.podcast]\nmacwhisper =\n",
            "[sources.podcast]\nlanguage = es\n",
            "[sources.spotify]\nmacwhisper = never\n",
        ):
            with self.subTest(bad), self.assertRaises(errors.WorkflowError):
                self.load(bad)

    def test_a_command_line_option_wins_over_the_source_which_wins_over_the_general_setting(self):
        loaded = self.load(
            "[transcription]\nmacwhisper = missing_any\n[import]\npriority = auto\n"
            "[sources.podcast]\nmacwhisper = always\n"
        )

        plain = run_options.source_choices(loaded, None, None)
        self.assertEqual(plain["youtube"], run_options.SourceChoices("missing_any", ("auto",)))
        self.assertEqual(plain["podcast"], run_options.SourceChoices("always", ("auto",)))
        flagged = run_options.source_choices(loaded, "never", ("macwhisper",))
        self.assertEqual(flagged["youtube"], run_options.SourceChoices("never", ("macwhisper",)))
        self.assertEqual(flagged["podcast"], run_options.SourceChoices("never", ("macwhisper",)))

    def test_youtube_may_use_missing_any_and_a_podcast_uses_no_manual_in_its_place(self):
        self.assertEqual(
            self.load("[sources.youtube]\nmacwhisper = missing_any\n")
            .sources["youtube"]
            .macwhisper,
            "missing_any",
        )
        loaded = self.load("[transcription]\nmacwhisper = missing_any\n")

        choices = run_options.source_choices(loaded, None, None)
        self.assertEqual(choices["youtube"].macwhisper, "missing_any")
        self.assertEqual(choices["podcast"].macwhisper, "no_manual")
        flagged = run_options.source_choices(
            config_ini.load_settings(self.config), "missing_any", None
        )
        self.assertEqual(flagged["podcast"].macwhisper, "no_manual")

    def test_options_use_the_choices_of_the_episodes_source(self):
        base = run_options.Options("es", [], False, None, "no_manual", ("manual",), "srt", "bulk")
        choices = {"podcast": run_options.SourceChoices("always", ("macwhisper", "manual"))}
        options = dataclasses.replace(base, source_choices=choices)

        self.assertEqual(options.for_source("podcast").macwhisper, "always")
        self.assertEqual(options.for_source("podcast").priority, ("macwhisper", "manual"))
        self.assertIs(options.for_source("youtube"), options)  # nothing set: as it was
        self.assertEqual(options.macwhisper, "no_manual")

    def test_the_upload_limit_setting(self):
        self.assertIsNone(config_ini.load_settings(self.config).upload_limit)
        self.assertEqual(self.load("[limits]\nupload = 3\n").upload_limit, 3)
        self.assertIsNone(self.load("[limits]\nupload = 0\n").upload_limit)
        self.assertIsNone(config_ini.load_settings(self.config).upload_request_mb)
        self.assertEqual(self.load("[limits]\nupload_request_mb = 150\n").upload_request_mb, 150)
        self.assertEqual(self.load("[limits]\nupload_request_mb = 0.5\n").upload_request_mb, 0.5)
        self.assertIsNone(self.load("[limits]\nupload_request_mb = 0\n").upload_request_mb)
        for bad in ("lots", "-5"):
            with self.assertRaises(errors.WorkflowError):
                self.load(f"[limits]\nupload_request_mb = {bad}\n")

    def test_limit_settings(self):
        defaults = config_ini.load_settings(self.config)
        self.assertEqual((defaults.playlist_limit, defaults.urls_limit), (None, None))

        loaded = self.load("[limits]\nplaylist = 10\nurls = 0\n")
        self.assertEqual((loaded.playlist_limit, loaded.urls_limit), (10, None))

        for value in ("-5", ""):
            with self.subTest(value=value):
                loaded = self.load(f"[limits]\nplaylist = {value}\n")
                self.assertIsNone(loaded.playlist_limit)

    def test_reverse_settings(self):
        defaults = config_ini.load_settings(self.config)
        self.assertEqual((defaults.playlist_reverse, defaults.urls_reverse), (False, False))

        loaded = self.load("[order]\nreverse_playlist = Yes\nreverse_urls = no\n")

        self.assertEqual((loaded.playlist_reverse, loaded.urls_reverse), (True, False))

    def test_layout_settings(self):
        defaults = config_ini.load_settings(self.config)
        self.assertEqual((defaults.playlist_layout, defaults.urls_layout), ("bulk", "episode"))

        loaded = self.load("[output]\nplaylist_layout = Episode\nurls_layout = bulk\n")

        self.assertEqual((loaded.playlist_layout, loaded.urls_layout), ("episode", "bulk"))

    def test_format_and_model_settings(self):
        loaded = self.load("[transcription]\nformat = JSON\n[models]\ndefault = a:b\nko = c:d\n")

        self.assertEqual(loaded.transcript_format, "json")
        self.assertEqual(loaded.models, {"default": "a:b", "ko": "c:d"})

    def test_output_directory(self):
        cases = {
            "~/Study/My Lessons": Path.home() / "Study/My Lessons",
            '"~/100% Korean"': Path.home() / "100% Korean",
            "lessons": self.config.parent / "lessons",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                loaded = self.load(f"[output]\ndirectory = {value}\n")
                self.assertEqual(loaded.output_dir, expected)

    def test_transcription_and_priority_settings(self):
        loaded = self.load(
            "[transcription]\nmacwhisper = Always\n[import]\npriority = macwhisper, manual\n"
        )

        self.assertEqual(loaded.macwhisper, "always")
        self.assertEqual(loaded.priority, ("macwhisper", "manual"))

    def test_mistakes_are_reported_instead_of_ignored(self):
        mistakes = (
            "directory = ~/x\n",
            "[output]\ndirectry = ~/x\n",
            "[output]\ndirectory =\n",
            "[outputs]\ndirectory = ~/x\n",
            "[transcription]\nmacwhisper = sometimes\n",
            "[import]\npriority = manual, whisper\n",
            "[import]\npriority = manual, manual\n",
            "[import]\npriority = ,\n",
            "[transcription]\nformat = docx\n",
            "[output]\nplaylist_layout = folders\n",
            "[limits]\nplaylist = ten\n",
            "[order]\nreverse_playlist = maybe\n",
            "[order]\nplaylist = yes\n",
            "[limits]\nurls = 2.5\n",
            "[models]\nnot a language = a:b\n",
        )
        for content in mistakes:
            with self.subTest(content=content), self.assertRaises(errors.WorkflowError):
                self.load(content)

    def test_example_file_works_without_macwhisper_pro(self):
        shutil.copyfile(ROOT / "config.example.ini", self.config)

        loaded = config_ini.load_settings(self.config)

        self.assertEqual(loaded.transcript_format, "srt")
        self.assertEqual(loaded.models, {"default": "whisperkit:openai_whisper-small"})


class OutputFolderTests(FakeToolsTestCase):
    def test_config_file_sets_the_folder_and_the_option_overrides_it(self):
        configured = self.root / "From Config"
        self.write_config(output={"directory": configured})
        urls = self.write_urls("both")

        self.run_script(urls, pass_output_dir=False)
        self.assertEqual(len(list(configured.glob("*__both"))), 1)
        self.assertFalse(self.out.exists())

        self.run_script(urls)
        self.assertEqual(len(list(self.out.glob("*__both"))), 1)


if __name__ == "__main__":
    unittest.main()
