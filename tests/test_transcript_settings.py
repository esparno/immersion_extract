"""End-to-end tests: which transcript is used, the model and format, and the language."""

import json
import tempfile
from pathlib import Path


from single_video_case import STEM, VTT, SingleVideoTestCase


class TranscriptSettingTests(SingleVideoTestCase):
    def test_macwhisper_setting_controls_when_it_runs(self):
        # Videos, by their captions, that each setting should transcribe.
        expected = {
            "always": {"both", "manual", "auto", "missing"},
            "no_manual": {"auto", "missing"},
            "missing_any": {"manual", "auto", "missing"},
            "never": set(),
        }
        urls = self.write_urls("both", "manual", "auto", "missing")
        for mode, transcribed in expected.items():
            with self.subTest(mode=mode):
                self.out = self.root / mode
                # With "never", the video without captions ends up with no SRT.
                self.run_script(urls, "--macwhisper", mode, expect=int(mode == "never"))

                for video_id in ("both", "manual", "auto", "missing"):
                    saved = self.video_folder(video_id) / "Extras" / "macwhisper.srt"
                    self.assertEqual(saved.is_file(), video_id in transcribed, video_id)

    def test_failed_caption_download_counts_as_missing(self):
        self.env["FAKE_MANUAL_FAIL"] = "1"

        self.run_script(self.write_urls("manual"), expect=1)

        self.assertEqual(len(self.calls("mw")), 1)
        self.assertEqual(self.report("manual")["import_source"], "macwhisper")
        self.assertEqual(self.report("manual")["status"], "partial")

    def test_priority_change_swaps_the_srt_without_new_transcription(self):
        urls = self.write_urls("both")
        self.write_config(transcription={"macwhisper": "always"})
        self.run_script(urls)
        self.assertIn("MANUAL:", self.srt("both"))

        self.write_config(
            transcription={"macwhisper": "never"}, **{"import": {"priority": "macwhisper, manual"}}
        )
        self.run_script(urls, "--rebuild")

        self.assertEqual(self.report("both")["import_source"], "macwhisper")
        self.assertIn("I think so", self.srt("both"))
        self.assertEqual(len(self.calls("mw")), 1)

    def test_auto_captions_are_the_last_resort(self):
        self.run_script(self.write_urls("auto"), "--macwhisper", "never")

        self.assertEqual(self.report("auto")["import_source"], "auto")
        self.assertIn("AUTOMATIC:", self.srt("auto"))

    def test_source_left_out_of_priority_is_never_imported(self):
        self.write_config(**{"import": {"priority": "manual, macwhisper"}})

        self.run_script(self.write_urls("auto"), "--macwhisper", "never", expect=1)

        folder = self.video_folder("auto")
        self.assertTrue((folder / "Extras" / "auto.srt").is_file())
        self.assertFalse((folder / f"{STEM}.srt").exists())
        self.assertTrue((folder / f"{STEM}.mp3").is_file())
        self.assertEqual(self.report("auto")["status"], "failed")

    def test_failed_macwhisper_falls_back_to_the_next_source(self):
        self.env["FAKE_MW_FAIL_IF_PATH_CONTAINS"] = "__both"
        self.write_config(
            transcription={"macwhisper": "always"}, **{"import": {"priority": "macwhisper, manual"}}
        )

        self.run_script(self.write_urls("both"), expect=1)

        report = self.report("both")
        self.assertEqual(report["import_source"], "manual")
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["sources"]["macwhisper"]["status"], "failed")


class ModelAndFormatTests(SingleVideoTestCase):
    def mw_call(self, *args):
        """Transcribe a fresh copy of one video and return the mw arguments."""
        self.log.unlink(missing_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=self.root))
        self.run_script(self.write_urls("missing"), *args)
        (call,) = self.calls("mw")
        return call

    def model_of(self, call):
        return call[call.index("--model") + 1] if "--model" in call else None

    def test_language_with_its_own_model_uses_it(self):
        self.write_config(models={"default": "any:model", "ko": "ko:model", "es": "es:model"})

        for language in ("ko", "es"):
            with self.subTest(language=language):
                call = self.mw_call("--language", language)
                self.assertEqual(self.model_of(call), f"{language}:model")

    def test_language_without_its_own_model_uses_the_default(self):
        for language, other in (("ko", "es"), ("es", "ko")):
            with self.subTest(language=language):
                self.write_config(models={"default": "any:model", other: "other:model"})
                call = self.mw_call("--language", language)
                self.assertEqual(self.model_of(call), "any:model")

    def test_model_option_overrides_the_config(self):
        self.write_config(models={"default": "any:model", "es": "es:model"})

        call = self.mw_call("--language", "es", "--model", "one:off")

        self.assertEqual(self.model_of(call), "one:off")

    def test_without_any_model_setting_macwhisper_chooses(self):
        self.assertIsNone(self.model_of(self.mw_call()))

    def test_srt_format_skips_speaker_detection(self):
        call = self.mw_call()

        self.assertEqual(call[call.index("--format") + 1], "srt")
        self.assertIn("--no-speakers", call)
        self.assertNotIn("--speakers", call)
        self.assertIn("I think so", self.srt("missing"))

    def test_json_format_requests_speakers(self):
        self.write_config(transcription={"format": "json"})

        call = self.mw_call()

        self.assertEqual(call[call.index("--format") + 1], "json")
        self.assertIn("--speakers", call)
        self.assertTrue((self.video_folder("missing") / "Extras" / "macwhisper.json").is_file())

    def test_json_without_pro_stops_with_advice_and_does_not_switch(self):
        self.env["FAKE_MW_NO_PRO"] = "1"
        self.write_config(transcription={"format": "json"})

        result = self.run_script(self.write_urls("missing", "auto"), expect=2)

        self.assertIn("not available in the free version", result.stderr)
        self.assertIn("format = srt", result.stderr)
        self.assertEqual(len(self.calls("mw")), 1)  # no retry, and no further videos

    def test_saved_transcript_is_reused_after_changing_format(self):
        urls = self.write_urls("missing")
        self.write_config(transcription={"format": "json"})
        self.run_script(urls)

        self.write_config(transcription={"format": "srt"})
        self.run_script(urls)
        self.assertEqual(len(self.calls("mw")), 1)

        self.run_script(urls, "--force")
        extras = self.video_folder("missing") / "Extras"
        self.assertEqual([f.name for f in extras.glob("macwhisper.*")], ["macwhisper.srt"])


class LanguageRunTests(SingleVideoTestCase):
    def extras(self, video_id="both", suffix=""):
        return next(self.out.glob(f"*__{video_id}{suffix}")) / "Extras"

    def with_info(self, **details):
        self.env["FAKE_INFO"] = json.dumps(details)

    def test_a_video_in_another_language_is_left_out_and_is_not_a_failure(self):
        self.with_info(language="en")

        result = self.run_script(self.write_urls("both"))  # the exit status is 0

        self.assertIn('SKIPPED: it seems to be in en, not "ko"', result.stdout)
        self.assertIn("1 left out", result.stdout)
        self.assertEqual(self.calls("yt-dlp", "--extract-audio"), [])  # no audio was fetched
        self.assertEqual(self.report("both")["status"], "skipped")

    def test_any_language_processes_the_video_with_a_note(self):
        self.with_info(language="en")

        result = self.run_script(self.write_urls("both"), "--any-language")

        self.assertIn("seems to be in en", result.stdout)
        self.assertNotIn("SKIPPED", result.stdout)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_a_missing_language_is_an_error_that_says_how_to_set_it(self):
        (self.script_dir / "config.ini").write_text("[limits]\nurls = 0\n", encoding="utf-8")

        result = self.run_script(self.write_urls("both"), expect=2)

        self.assertIn("language = es", result.stderr)
        self.assertIn("--language", result.stderr)
        self.assertEqual(self.calls("yt-dlp"), [])  # nothing was fetched

    def test_the_language_comes_from_the_config_and_the_option_overrides_it(self):
        self.write_config(output={"language": "es"})

        result = self.run_script(self.write_urls("missing"))
        self.assertIn("language=es", result.stdout)
        self.assertEqual(self.calls("mw")[0][self.calls("mw")[0].index("--language") + 1], "es")

        self.log.unlink()
        self.out = self.root / "other"
        result = self.run_script(self.write_urls("missing"), "--language", "ko")
        self.assertIn("language=ko", result.stdout)

    def test_a_wrong_code_is_explained(self):
        result = self.run_script(self.write_urls("both"), "--language", "jp", expect=2)

        self.assertIn('did you mean "ja"', result.stderr)

    def test_codes_are_tidied(self):
        result = self.run_script(self.write_urls("both"), "--language", "KO")

        self.assertIn("language=ko", result.stdout)

    def test_only_korean_and_spanish_are_called_tested(self):
        for language, experimental in (("ko", False), ("es", False), ("fr", True), ("pt-BR", True)):
            with self.subTest(language=language):
                self.out = Path(tempfile.mkdtemp(dir=self.root))
                result = self.run_script(self.write_urls("missing"), "--language", language)
                self.assertEqual("experimental" in result.stdout, experimental)

    def test_macwhisper_is_told_the_base_language_unless_the_config_says_otherwise(self):
        self.run_script(self.write_urls("missing"), "--language", "pt-BR")
        call = self.calls("mw")[0]
        self.assertEqual(call[call.index("--language") + 1], "pt")

        self.log.unlink()
        self.out = self.root / "other"
        (self.script_dir / "config.ini").write_text(
            "[output]\nlanguage = ko\n[languages.pt-br]\nmacwhisper_code = por\n", encoding="utf-8"
        )
        self.run_script(self.write_urls("missing"), "--language", "pt-BR")
        call = self.calls("mw")[0]
        self.assertEqual(call[call.index("--language") + 1], "por")

    def test_a_mismatched_language_is_left_out_and_with_any_language_runs_with_a_warning(self):
        self.with_info(language="ko")

        left = self.run_script(self.write_urls("both"), "--language", "es")
        self.assertIn('seems to be in ko, not "es"', left.stdout)
        self.assertEqual(self.report("both")["status"], "skipped")

        result = self.run_script(self.write_urls("both"), "--language", "es", "--any-language")
        self.assertIn('seems to be in ko, not "es"', result.stdout)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_a_regional_code_is_not_a_mismatch(self):
        self.with_info(language="es")

        result = self.run_script(self.write_urls("both"), "--language", "es-MX")

        self.assertNotIn("seems to be in", result.stdout)

    def test_no_matching_captions_prints_what_the_video_has(self):
        result = self.run_script(
            self.write_urls("both"), "--language", "fr", "--macwhisper", "never", expect=1
        )

        self.assertIn('No captions in "fr"', result.stdout)
        self.assertIn("This video has: es-419, ko", result.stdout)

    def test_the_caption_track_that_was_used_is_printed_and_recorded(self):
        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertIn("Captions [manual]: es-419", result.stdout)
        self.assertIn("Captions [auto]: es", result.stdout)
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-419")

    def test_the_preferred_variant_wins_and_the_original_is_kept_with_save_both(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx\n    es-es",
                "save_both": "yes",
                "prefer_original": "no",
            }
        )
        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "manual.track").read_text(), "es-mx")
        self.assertTrue((extras / "manual.es-es.srt").is_file())

    def test_prefer_original_swaps_which_one_goes_with_the_mp3(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx",
                "prefer_original": "yes",
                "save_both": "yes",
            }
        )
        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "manual.track").read_text(), "es-es")
        self.assertTrue((extras / "manual.es-mx.srt").is_file())

    def test_changing_the_preferred_variant_fetches_the_new_one_on_a_rerun(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT})
        self.write_config(languages__es={"caption_variants": "\n    es-mx"})
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "es")
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-mx")

        self.write_config(languages__es={"caption_variants": "\n    es-es"})
        self.run_script(urls, "--language", "es", "--rebuild")

        self.assertEqual((self.extras() / "manual.track").read_text(), "es-es")
        downloads = [c for c in self.calls("yt-dlp", "--write-subs") if "es-es" in c]
        self.assertEqual(len(downloads), 1)

    def test_the_same_language_with_a_different_regional_code_reuses_the_folder(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "es")

        self.run_script(urls, "--language", "es-MX")

        self.assertEqual(len(list(self.out.glob("*__both"))), 1)

    def test_a_different_language_is_refused_unless_forced(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")

        refused = self.run_script(urls, "--language", "es", expect=1)

        self.assertIn("--force", refused.stdout + refused.stderr)
        self.assertEqual((self.extras() / "manual.track").read_text(), "ko")

    def test_forcing_a_language_switch_redoes_the_saved_captions(self):
        urls = self.write_urls("both")
        self.run_script(urls, "--language", "ko")

        result = self.run_script(urls, "--language", "es", "--force")

        self.assertIn("Saved captions were for ko", result.stdout)
        self.assertEqual((self.extras() / "manual.track").read_text(), "es-419")
        self.assertEqual((self.extras() / "auto.track").read_text(), "es")
        self.assertEqual(self.report("both")["language"], "es")

    def test_variants_marked_separate_each_get_their_own_folder(self):
        self.with_info(subtitles={"zh-Hans": VTT, "zh-Hant": VTT})
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both")

        self.run_script(urls, "--language", "zh-hans")
        self.run_script(urls, "--language", "zh-hant")
        self.run_script(urls, "--language", "zh-hans")  # finds its own folder again

        self.assertEqual(
            sorted(f.name.split("__", 1)[1] for f in self.out.iterdir()),
            ["both__zh-hans", "both__zh-hant"],
        )
        self.assertEqual((self.extras("both", "__zh-hant") / "manual.track").read_text(), "zh-Hant")

    def test_a_playlist_in_separate_variants_gets_its_own_folder_too(self):
        self.write_config(languages={"separate_variants": "zh"})

        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "zh-hans")
        self.run_script("--pl", playlist, "--language", "zh-hant")

        self.assertEqual(
            sorted(f.name.rsplit("__", 2)[-2:][1] for f in self.out.iterdir()),
            ["zh-hans", "zh-hant"],
        )

    def test_cleanup_lists_from_the_config_are_used(self):
        self.with_info(subtitles={"es": VTT})

        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertNotIn("no remove_markers", result.stdout)

    def test_a_missing_cleanup_list_is_mentioned(self):
        (self.script_dir / "config.ini").write_text("[output]\nlanguage = es\n", encoding="utf-8")

        result = self.run_script(self.write_urls("both"))

        self.assertIn("no remove_markers set in config.ini", result.stdout)

    def mw_language_and_model(self, *args):
        """Transcribe a fresh copy of one video; return the language and model mw was given."""
        self.log.unlink(missing_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=self.root))
        self.run_script(self.write_urls("missing"), *args)
        (call,) = self.calls("mw")
        model = call[call.index("--model") + 1] if "--model" in call else None
        return call[call.index("--language") + 1], model

    def test_the_model_is_the_languages_own_then_its_base_languages_then_the_default(self):
        for models, language, expected in (
            ({"default": "d:m"}, "pt-br", "d:m"),
            ({"default": "d:m", "pt": "pt:m"}, "pt-br", "pt:m"),  # a region uses its language
            ({"default": "d:m", "pt": "pt:m", "pt-br": "br:m"}, "pt-br", "br:m"),
            ({"default": "d:m", "pt": "pt:m", "pt-br": "br:m"}, "pt-pt", "pt:m"),
            ({"default": "d:m", "pt": "pt:m"}, "ko", "d:m"),
            ({"default": "d:m", "ko": "ko:m"}, "KO", "ko:m"),
            ({"pt": "pt:m"}, "fr", None),  # nothing for this language: the app's choice
        ):
            with self.subTest(models=models, language=language):
                self.write_config(models=models)
                _, model = self.mw_language_and_model("--language", language)
                self.assertEqual(model, expected)

    def test_the_model_option_beats_every_model_setting(self):
        self.write_config(models={"default": "d:m", "pt": "pt:m", "pt-br": "br:m"})

        _, model = self.mw_language_and_model("--language", "pt-br", "--model", "one:off")

        self.assertEqual(model, "one:off")

    def test_macwhisper_codes_for_several_languages(self):
        for given, expected in (("ko", "ko"), ("es-MX", "es"), ("zh-Hans", "zh"), ("yue", "yue")):
            with self.subTest(language=given):
                language, _ = self.mw_language_and_model("--language", given)
                self.assertEqual(language, expected)

    def test_a_language_set_in_a_regional_section_reaches_macwhisper(self):
        (self.script_dir / "config.ini").write_text(
            "[output]\nlanguage = ko\n[languages.pt]\nmacwhisper_code = por\n"
            "[languages.pt-br]\nmacwhisper_code = pt-br\n",
            encoding="utf-8",
        )

        self.assertEqual(self.mw_language_and_model("--language", "pt")[0], "por")
        self.assertEqual(self.mw_language_and_model("--language", "pt-pt")[0], "por")
        self.assertEqual(self.mw_language_and_model("--language", "pt-br")[0], "pt-br")

    def test_a_folder_keeps_the_code_it_was_made_with_for_the_same_language(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "es")
        self.run_script("--pl", playlist, "--language", "es-MX")

        folder = next(self.out.glob("*__PLTEST123"))
        self.assertEqual(self.read_json(folder / "Extras" / "folder.json"), {"language": "es"})

    def test_a_forced_switch_records_the_new_language_in_the_folder(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "ko")
        self.run_script("--pl", playlist, "--language", "es", "--force")

        folder = next(self.out.glob("*__PLTEST123"))
        self.assertEqual(self.read_json(folder / "Extras" / "folder.json"), {"language": "es"})

    def test_a_playlist_in_another_language_is_refused_too(self):
        playlist = "https://www.youtube.com/playlist?list=PLTEST123"
        self.run_script("--pl", playlist, "--language", "ko")

        result = self.run_script("--pl", playlist, "--language", "es", expect=2)

        self.assertIn("--force", result.stderr)

    def test_a_forced_switch_does_not_reuse_a_transcript_saved_in_the_other_language(self):
        urls = self.write_urls("missing")
        self.run_script(urls, "--language", "ko", "--macwhisper", "always")

        self.run_script(urls, "--language", "es", "--macwhisper", "never", "--force", expect=1)

        self.assertEqual(self.report("missing")["sources"]["macwhisper"]["status"], "skipped")

    def test_the_same_language_under_another_code_does_reuse_a_saved_transcript(self):
        urls = self.write_urls("missing")
        self.run_script(urls, "--language", "es", "--macwhisper", "always")

        self.run_script(urls, "--language", "es-mx", "--macwhisper", "never")

        self.assertEqual(self.report("missing")["sources"]["macwhisper"]["status"], "complete")
        self.assertEqual(len(self.calls("mw")), 1)

    def test_a_limit_skips_what_a_separate_variants_own_folder_already_has(self):
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both", "missing")

        self.run_script(urls, "--language", "zh-hans", "--limit", "1")
        self.run_script(urls, "--language", "zh-hans", "--limit", "1")

        self.assertEqual(len(self.calls("yt-dlp", "--extract-audio")), 2)  # each one only once
        self.assertEqual(
            sorted(f.name.split("__", 1)[1] for f in self.out.iterdir()),
            ["both__zh-hans", "missing__zh-hans"],
        )

    def test_a_bulk_batch_in_a_separate_variant_gets_its_own_folder(self):
        self.write_config(languages={"separate_variants": "zh"})
        urls = self.write_urls("both")

        self.run_script(urls, "--layout", "bulk", "--language", "zh-hans", "--batch-name", "Mix")
        self.run_script(urls, "--layout", "bulk", "--language", "zh-hant", "--batch-name", "Mix")
        self.run_script(urls, "--layout", "bulk", "--language", "es", "--batch-name", "Mix")

        self.assertEqual(
            sorted(f.name for f in self.out.iterdir()), ["Mix", "Mix__zh-hans", "Mix__zh-hant"]
        )

    def test_both_works_for_automatic_captions_too(self):
        self.with_info(subtitles={}, automatic_captions={"es": VTT, "es-orig": VTT})
        self.write_config(languages__es={"save_both": "yes", "prefer_original": "no"})

        self.run_script(self.write_urls("both"), "--language", "es")

        extras = self.extras()
        self.assertEqual((extras / "auto.track").read_text(), "es")
        self.assertTrue((extras / "auto.es-orig.srt").is_file())

    def test_a_kept_extra_track_that_fails_to_download_does_not_fail_the_episode(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT}, language="es-es")
        self.env["FAKE_CAPTION_FAIL"] = "es-es"
        self.write_config(
            languages__es={
                "caption_variants": "\n    es-mx",
                "prefer_original": "no",
                "save_both": "yes",
            }
        )

        result = self.run_script(self.write_urls("both"), "--language", "es")

        self.assertIn("Could not save the es-es captions", result.stderr)
        self.assertEqual(self.report("both")["status"], "complete")

    def test_without_the_original_known_both_still_saves_only_the_chosen_track(self):
        self.with_info(subtitles={"es-mx": VTT, "es-es": VTT})
        self.write_config(languages__es={"save_both": "yes"})

        self.run_script(self.write_urls("both"), "--language", "es")

        saved = sorted(p.name for p in self.extras().glob("manual*"))
        self.assertEqual(saved, ["manual.srt", "manual.track"])
