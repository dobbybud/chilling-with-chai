import re
import unittest

from server.game_logic import (
    Phases,
    build_room_deck,
    create_room,
    serialize_room_for_client,
    melody_start_problem,
    set_melody_language,
)
from server.melody_bank import MELODY_QUESTIONS, MELODY_SONG_CATALOG


def _words(text):
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "


class TestMelodyBank(unittest.TestCase):
    def test_no_question_names_its_own_answer(self):
        for q in MELODY_QUESTIONS:
            with self.subTest(question=q["id"]):
                answer = q["options"][q["answerIndex"]]
                self.assertNotIn(_words(answer), _words(q["text"]))

    def test_host_language_filter_uses_only_selected_available_languages(self):
        config = {
            "id": "melody-movie-maestro",
            "template": "trivia",
            "content": {"questions": [
                {key: value for key, value in card.items() if key != "movieLanguage"}
                for card in MELODY_QUESTIONS
            ]},
        }
        room = create_room("TEST", "host", config)
        self.assertTrue(melody_start_problem(room))
        host = serialize_room_for_client(room, "host")
        self.assertEqual(host["melodyLanguages"], ["English", "Hindi", "Telugu"])
        self.assertEqual(serialize_room_for_client(room, "guest")["melodyLanguages"], [])

        self.assertTrue(set_melody_language(room, "Hindi", True))
        self.assertTrue(set_melody_language(room, "Telugu", True))
        self.assertFalse(set_melody_language(room, "Kannada", True))
        self.assertFalse(melody_start_problem(room))
        expected = {card["id"] for card in MELODY_QUESTIONS if card["movieLanguage"] in ("Hindi", "Telugu")}
        self.assertEqual({card["id"] for card in build_room_deck(room)}, expected)
        self.assertTrue(set_melody_language(room, "Telugu", False))
        room["phase"] = Phases.WRITING
        self.assertFalse(set_melody_language(room, "English", True))
        self.assertEqual(room["settings"]["melodySelectedLanguages"], ["Hindi"])

    def test_catalog_tracks_without_clips_are_kept_out_of_play(self):
        playable_ids = {song["id"] for song in MELODY_QUESTIONS}
        self.assertEqual(len({song["id"] for song in MELODY_SONG_CATALOG}), len(MELODY_SONG_CATALOG))
        pending = [song for song in MELODY_SONG_CATALOG if song["id"] not in playable_ids]
        self.assertEqual({song["movieLanguage"] for song in pending}, {"Tamil", "Kannada", "Malayalam"})
        self.assertTrue(all(song["songTitle"] and song["movieTitle"] and not song.get("audioUrl") for song in pending))


if __name__ == "__main__":
    unittest.main()
