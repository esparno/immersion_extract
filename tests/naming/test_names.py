"""Tests for the file names given to episodes, which must fit LingQ's 60-byte limit."""

import random
import unicodedata
import unittest

import helpers  # noqa: F401  (puts the project root on sys.path)

from immersion_extract import limits
from immersion_extract.naming import names

LIMIT = limits.MAX_TITLE_BYTES


def series(head, *episodes):
    """Titles of the form "Series. Episode", keyed by a made-up video ID."""
    return {f"id{i}": f"{head}. {episode}" for i, episode in enumerate(episodes)}


class SizeTests(unittest.TestCase):
    def test_the_limit_counts_bytes_not_characters(self):
        # Your real example: 59 characters, but 60 bytes because of the "é".
        cut_by_lingq = "Archivo General de los Feminismos en México documentos hist"

        self.assertEqual(len(cut_by_lingq), 59)
        self.assertEqual(names.byte_size(cut_by_lingq), 60)
        self.assertEqual(names.byte_size(unicodedata.normalize("NFD", cut_by_lingq)), 60)

    def test_accented_and_korean_titles_hit_the_limit_sooner(self):
        accented = "é" * 31  # 31 characters, 62 bytes
        korean = "가" * 21  # 21 characters, 63 bytes

        self.assertLessEqual(names.byte_size(names.shorten_title(accented)), LIMIT)
        self.assertLessEqual(names.byte_size(names.shorten_title(korean)), LIMIT)
        self.assertEqual(names.shorten_title("가" * 20), "가" * 20)  # exactly 60 bytes: kept

    def test_a_single_huge_word_is_cut_without_breaking_a_character(self):
        result = names.shorten_title("é" * 100)

        self.assertLessEqual(names.byte_size(result), LIMIT)
        self.assertEqual(result, "é" * (LIMIT // 2))  # whole characters only


class SingleTitleTests(unittest.TestCase):
    def test_titles_that_fit_are_left_alone(self):
        self.assertEqual(
            names.shorten_title("Conversaciones sobre Norteamérica"),
            "Conversaciones sobre Norteamérica",
        )
        self.assertEqual(names.shorten_title(""), "Untitled")

    def test_unsafe_characters_become_spaces(self):
        self.assertEqual(
            names.shorten_title("Pasado/Presente: Historia"), "Pasado Presente Historia"
        )

    def test_the_uploaders_dots_are_removed_and_so_is_a_word_they_cut_in_half(self):
        self.assertEqual(names.tidy_title("Una historia por Gregori..."), "Una historia por")
        self.assertEqual(names.tidy_title("Con coma, ..."), "Con coma")
        self.assertEqual(names.tidy_title("Termina en puntos suspensivos…"), "Termina en puntos")

    def test_a_long_title_loses_its_end_at_a_word_boundary(self):
        title = (
            "Mitos y riesgos de la rivalidad entre China y Estados Unidos "
            "para América Latina y el Caribe"
        )

        result = names.shorten_title(title)

        self.assertEqual(result, "Mitos y riesgos de la rivalidad entre China y Estados Unidos")
        self.assertTrue(title.startswith(result))

    def test_a_long_series_name_is_shortened_and_the_episode_is_kept(self):
        title = (
            "Archivo General de los Feminismos en México: documentos históricos. "
            "Diplomacia y derechos humanos"
        )

        result = names.shorten_title(title)

        self.assertEqual(result, "Archivo General de los Feminismos. Diplomacia y derechos")
        self.assertLessEqual(names.byte_size(result), LIMIT)

    def test_a_short_name_before_the_colon_is_not_shortened(self):
        result = names.shorten_title(
            "La política exterior del Brasil: balance y perspectivas de un gobierno"
        )

        self.assertTrue(result.startswith("La política exterior del Brasil"))

    def test_a_smaller_limit_is_respected(self):
        self.assertLessEqual(names.byte_size(names.shorten_title("palabra " * 20, 30)), 30)


class PlanTests(unittest.TestCase):
    def test_a_series_shares_a_shortened_name_and_keeps_each_ending(self):
        titles = series(
            "Archivo General de los Feminismos en México: documentos históricos",
            "Diplomacia y derechos humanos en la historia reciente",
            "El sufragio femenino en el Congreso",
            "La fallida reforma Cardenista",
        )

        planned = names.plan_names(titles)

        self.assertEqual(
            list(planned.values()),
            [
                "Archivo General de los Feminismos. Diplomacia y derechos",
                "Archivo General de los Feminismos. El sufragio femenino",
                "Archivo General de los Feminismos. La fallida reforma",
            ],
        )

    def test_a_phrase_every_episode_repeats_is_shortened_first(self):
        titles = series(
            "Todas las voces",
            "Homenaje a las mujeres de El Colegio de México por Alejandra Karina Pérez Hernández",
            "Homenaje a las mujeres de El Colegio de México por Rocío Ramírez Gil",
            "Homenaje a las mujeres de El Colegio de México por Flora Botton Beja",
        )

        planned = list(names.plan_names(titles).values())

        # What differs between the episodes is the person, and that is what is kept.
        self.assertTrue(planned[0].endswith("Alejandra Karina Pérez Hernández"))
        self.assertTrue(planned[1].endswith("Rocío Ramírez Gil"))
        self.assertTrue(planned[2].endswith("Flora Botton Beja"))
        self.assertTrue(all(name.startswith("Todas las voces. ") for name in planned))

    def test_an_ending_every_episode_shares_is_dropped_before_what_differs(self):
        titles = series(
            "La Historia Necesaria: La vida cotidiana en el pasado de Hispanoamérica",
            "Esclavas en el universo urbano por Pilar Gonzalbo Aizpuru",
            "Los hijos en el pasado de la Nueva España por Pilar Gonzalbo Aizpuru",
            "Vidas en venta por Pilar Gonzalbo Aizpuru",
        )

        planned = list(names.plan_names(titles).values())

        self.assertTrue(planned[0].startswith("La Historia Necesaria La vida. Esclavas en el"))
        self.assertTrue(planned[2].endswith("Vidas en venta"))
        self.assertFalse(any("Gonzalbo" in name for name in planned))

    def test_different_series_keep_names_that_tell_them_apart(self):
        episodes = ("Un episodio largo con título", "Otro episodio con título distinto largo")
        titles = {
            f"north{key}": title
            for key, title in series("Conversaciones sobre Norteamérica", *episodes).items()
        } | {
            f"security{key}": title
            for key, title in series("Conversaciones sobre seguridad nacional", *episodes).items()
        }

        planned = names.plan_names(titles)

        heads = {key.rstrip("0123456789id")[:8]: set() for key in planned}
        for key, name in planned.items():
            heads[key.rstrip("0123456789id")[:8]].add(name.split(". ")[0])
        self.assertEqual(heads["north"], {"Conversaciones sobre Norteamérica"})
        self.assertEqual(heads["security"], {"Conversaciones sobre seguridad"})

    def test_standalone_titles_lose_their_end_and_stay_different(self):
        titles = {
            "a": "Un título muy largo que no pertenece a ninguna serie y sigue y sigue y sigue",
            "b": "Otro título distinto que tampoco pertenece a una serie y también sigue y sigue",
        }

        planned = names.plan_names(titles)

        self.assertEqual(planned["a"], "Un título muy largo que no pertenece a ninguna serie")
        self.assertNotEqual(planned["a"], planned["b"])

    def test_titles_that_collide_once_cut_are_numbered(self):
        # One huge word each, so there is nothing to group them by and the cut makes them equal.
        planned = names.plan_names({"a": "x" * 70 + "a", "b": "x" * 70 + "b"})

        self.assertEqual(len({n.casefold() for n in planned.values()}), 2)
        self.assertTrue(all(n.endswith(("(1)", "(2)")) for n in planned.values()))
        self.assertTrue(all(names.byte_size(n) <= LIMIT for n in planned.values()))

    def test_titles_that_differ_only_at_the_end_keep_the_end_not_the_start(self):
        first = "Una serie " + "palabra " * 6 + "uno"
        second = "Una serie " + "palabra " * 6 + "dos"

        planned = names.plan_names({"a": first, "b": second})

        self.assertTrue(planned["a"].endswith("uno"))
        self.assertTrue(planned["b"].endswith("dos"))

    def test_titles_without_a_separator_that_open_alike_lose_the_shared_start(self):
        titles = {
            "a": "Homenaje a las mujeres de El Colegio de México por Alejandra Karina Pérez",
            "b": "Homenaje a las mujeres de El Colegio de México por Rocío Ramírez Gil",
            "c": "Homenaje a las mujeres de El Colegio de México por Flora Botton Beja",
        }

        planned = names.plan_names(titles)

        self.assertTrue(planned["a"].endswith("Alejandra Karina Pérez"))
        self.assertTrue(planned["b"].endswith("Rocío Ramírez Gil"))
        self.assertTrue(planned["c"].endswith("Flora Botton Beja"))
        self.assertTrue(all(names.byte_size(n) <= LIMIT for n in planned.values()))

    def test_a_playlist_mixing_several_series_names_each_in_its_own_way(self):
        titles = {
            "a1": "Archivo General de los Feminismos en México: documentos históricos. "
            "Diplomacia y derechos humanos",
            "a2": "Archivo General de los Feminismos en México: documentos históricos. "
            "El sufragio femenino en el Congreso",
            "b1": "Podcast de Historia y Cultura de México | La conquista de Tenochtitlan",
            "b2": "Podcast de Historia y Cultura de México | El virreinato de la Nueva España",
            "c1": "Homenaje a las mujeres de El Colegio de México por Rocío Ramírez",
            "c2": "Homenaje a las mujeres de El Colegio de México por Flora Botton",
            "d": "Una entrevista suelta con un título larguísimo que no se parece a otro",
            "e": "Corto",
        }

        planned = names.plan_names(titles)

        self.assertTrue(all(names.byte_size(n) <= LIMIT for n in planned.values()))
        self.assertEqual(len({n.casefold() for n in planned.values()}), len(planned))
        self.assertTrue(planned["a1"].startswith("Archivo General"))
        self.assertTrue(planned["a2"].startswith("Archivo General"))
        self.assertTrue(planned["b1"].startswith("Podcast de Historia"))
        self.assertIn("conquista", planned["b1"])
        self.assertIn("virreinato", planned["b2"])
        self.assertTrue(planned["c1"].endswith("Rocío Ramírez"))
        self.assertTrue(planned["c2"].endswith("Flora Botton"))
        self.assertTrue(planned["d"].startswith("Una entrevista suelta"))
        self.assertEqual(planned["e"], "Corto")

    def test_the_same_title_twice_is_left_for_the_video_id_to_tell_apart(self):
        planned = names.plan_names({"a": "Un título", "b": "Un título"})

        self.assertEqual(planned, {"a": "Un título", "b": "Un título"})

    def test_every_name_fits_is_unique_and_not_empty(self):
        rng = random.Random(1)
        words = [
            "historia",
            "México",
            "seguridad",
            "migración",
            "Estados",
            "Unidos",
            "de",
            "la",
            "el",
            "y",
            "en",
            "por",
            "América",
            "Latina",
            "podcast",
        ]
        titles = {}
        for number in range(300):
            series_name = " ".join(rng.choices(words, k=rng.randint(1, 8)))
            episode = " ".join(rng.choices(words, k=rng.randint(1, 14))) + f" {number}"
            separator = rng.choice([". ", ": ", " "])
            titles[f"id{number}"] = series_name + separator + episode

        planned = names.plan_names(titles)

        self.assertEqual(set(planned), set(titles))
        self.assertTrue(all(name and names.byte_size(name) <= LIMIT for name in planned.values()))
        self.assertEqual(len({n.casefold() for n in planned.values()}), len(planned))


class TaggedNameTests(unittest.TestCase):
    def test_the_first_tag_that_makes_the_name_unique_is_used(self):
        taken = {"charla"}

        self.assertEqual(
            names.tagged_name("Charla", ["2024-01-05", "abc123"], taken), "Charla [2024-01-05]"
        )

    def test_the_next_tag_is_tried_when_the_first_is_taken_too(self):
        taken = {"charla", "charla [2024-01-05]"}

        self.assertEqual(
            names.tagged_name("Charla", ["2024-01-05", "abc123"], taken), "Charla [abc123]"
        )

    def test_missing_tags_are_skipped_so_an_id_alone_still_works(self):
        self.assertEqual(
            names.tagged_name("Charla", [None, "abc123"], {"charla"}), "Charla [abc123]"
        )

    def test_when_nothing_is_enough_the_last_tags_name_is_returned(self):
        taken = {"charla [2024-01-05]", "charla [abc123]"}

        self.assertEqual(
            names.tagged_name("Charla", ["2024-01-05", "abc123"], taken), "Charla [abc123]"
        )

    def test_a_long_title_is_cut_to_leave_room_for_the_tag(self):
        name = names.tagged_name("Una " * 40, ["2024-01-05"], {"x"})

        self.assertTrue(name.endswith(" [2024-01-05]"))
        self.assertLessEqual(names.byte_size(name), limits.MAX_TITLE_BYTES)


if __name__ == "__main__":
    unittest.main()
