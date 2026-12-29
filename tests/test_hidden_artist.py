"""Hidden Artist: privacy, live drawing, almost hints, rotation, scoring, persistence, and word bank."""

import copy
import json
import re
import unittest

from server import hidden_artist, store as store_mod
from server.game_logic import (
    Phases,
    add_or_reconnect_player,
    all_active_players_locked,
    create_room,
    enter_reveal,
    finalize_round_scores,
    remove_player,
    reset_game,
    serialize_room_for_client,
    skip_prompt,
    start_round,
    submit_answer,
    switch_room_game,
    unlock_answer,
)
from server.hidden_artist_bank import HIDDEN_ARTIST_PACKS, HIDDEN_ARTIST_WORDS
from server.room_persistence import RoomSnapshotStore
from server.security import check_kids_friendly
from server.theme_packs import theme_packs_for_game
from tests.frontend import CSS, JS, PUBLIC

GAMES = {g["id"]: g["live"] for g in store_mod._default_games()}


def new_room(players=4, rounds=0, turns=1, difficulty="all", timer=60):
    room = create_room("DRAW", "tv", game_config=copy.deepcopy(GAMES["hidden-artist"]))
    room["settings"]["roundCount"] = rounds
    room["settings"]["turnsPerPlayer"] = turns
    room["settings"]["difficulty"] = difficulty
    room["settings"]["timerSeconds"] = timer
    for i in range(players):
        add_or_reconnect_player(room, f"p{i}", f"Player {i:02d}")
    start_round(room)
    return room


def _string_values(obj):
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        out = []
        for v in obj.values():
            out.extend(_string_values(v))
        return out
    if isinstance(obj, list):
        out = []
        for item in obj:
            out.extend(_string_values(item))
        return out
    return []


class TestHiddenArtist(unittest.TestCase):
    def test_word_and_choices_stay_private_until_reveal(self):
        room = new_room(players=4)
        artist = room["hiddenArtist"]["artistId"]
        choices = list(room["hiddenArtist"]["wordChoices"])
        self.assertEqual(len(choices), 3)

        for viewer in ("p0", "p1", "p2", "p3", "tv"):
            view = serialize_room_for_client(room, viewer)
            self.assertIsNone(view["currentPrompt"])
            ha = view["hiddenArtist"]
            if viewer == artist:
                self.assertEqual(ha["wordChoices"], choices)
            else:
                self.assertEqual(ha["wordChoices"], [])
                self.assertEqual(ha["secretWord"], "")
                vals = _string_values(view)
                for ch in choices:
                    pat = re.compile(rf"\b{re.escape(ch['word'])}\b", re.IGNORECASE)
                    self.assertFalse(any(pat.search(s) for s in vals), ch["word"])

        secret = choices[0]["word"]
        self.assertFalse(hidden_artist.pick_word(room, "p1", 0))
        self.assertTrue(hidden_artist.pick_word(room, artist, 0))
        for viewer in ("p0", "p1", "p2", "p3", "tv"):
            view = serialize_room_for_client(room, viewer)
            ha = view["hiddenArtist"]
            if viewer == artist:
                self.assertEqual(ha["secretWord"], secret)
                self.assertEqual(ha["maskedWord"], "")
            else:
                self.assertEqual(ha["secretWord"], "")
                vals = _string_values(view)
                pat = re.compile(rf"\b{re.escape(secret)}\b", re.IGNORECASE)
                self.assertFalse(any(pat.search(s) for s in vals), secret)
                self.assertNotIn("_", "".join(c for c in ha["maskedWord"] if c.isalpha()))

        enter_reveal(room)
        tv_after = serialize_room_for_client(room, "tv")["hiddenArtist"]
        self.assertEqual(tv_after["result"]["word"], secret)

    def test_almost_hint_is_private_and_scoring_scales(self):
        room = new_room(players=3, timer=60)
        artist = room["hiddenArtist"]["artistId"]
        guessers = [p for p in room["players"] if p["id"] != artist]
        room["hiddenArtist"]["secretWord"] = "Elephant"
        room["hiddenArtist"]["wordChoices"] = []
        room["hiddenArtist"]["step"] = hidden_artist.STEP_DRAW
        room["roundEndsAt"] = hidden_artist._now_ms() + 45000

        ok, outcome, is_pub = hidden_artist.submit_guess(room, guessers[0], "Elephnt")
        self.assertTrue(ok)
        self.assertEqual(outcome, "almost")
        self.assertFalse(is_pub)
        self.assertEqual(serialize_room_for_client(room, guessers[0]["id"])["hiddenArtist"]["myFeedback"]["status"], "almost")
        self.assertIsNone(serialize_room_for_client(room, guessers[1]["id"])["hiddenArtist"]["myFeedback"])
        self.assertEqual(serialize_room_for_client(room, "tv")["hiddenArtist"]["guessFeed"], [])

        # Exact match awards speed bonus, updates artist bonus, never leaks word in feed or answer
        ok, outcome, is_pub = hidden_artist.submit_guess(room, guessers[0], "the elephant!")
        self.assertTrue(ok)
        self.assertEqual(outcome, "correct")
        self.assertTrue(is_pub)
        self.assertGreaterEqual(guessers[0]["lastDelta"], 4)
        self.assertLessEqual(guessers[0]["lastDelta"], 10)
        self.assertNotIn("elephant", json.dumps(serialize_room_for_client(room, guessers[1]["id"])).lower())
        self.assertFalse(all_active_players_locked(room))
        self.assertFalse(unlock_answer(room, guessers[0]["id"]))

        ok, outcome, _ = hidden_artist.submit_guess(room, guessers[1], "elephant")
        self.assertTrue(ok)
        self.assertEqual(outcome, "correct")
        self.assertTrue(all_active_players_locked(room))
        artist_player = next(p for p in room["players"] if p["id"] == artist)
        self.assertEqual(artist_player["lastDelta"], 10)

    def test_classify_guess_multi_word_and_edges(self):
        self.assertEqual(hidden_artist.classify_guess("Ice Cream", "ice cream"), "correct")
        self.assertEqual(hidden_artist.classify_guess("cream", "Ice Cream"), "almost")
        self.assertEqual(hidden_artist.classify_guess("a pizza", "Pizza"), "correct")
        self.assertEqual(hidden_artist.classify_guess("piza", "Pizza"), "almost")
        self.assertEqual(hidden_artist.classify_guess("x", "Pizza"), "wrong")
        self.assertEqual(hidden_artist.classify_guess("submarine", "Cat"), "wrong")

    def test_strokes_undo_clear_caps_and_reconnect_replay(self):
        room = new_room(players=3)
        artist = room["hiddenArtist"]["artistId"]
        other = next(p["id"] for p in room["players"] if p["id"] != artist)
        hidden_artist.pick_word(room, artist, 0)

        self.assertIsNone(hidden_artist.add_stroke(room, other, "s1", "#111827", 5, [10, 10, 50, 50]))
        delta = hidden_artist.add_stroke(room, artist, "s1", "#notacolor", 99, [-5, 10, 9999, 700])
        self.assertIsNotNone(delta)
        self.assertEqual(delta["stroke"]["color"], hidden_artist.BRUSH_COLORS[0])
        self.assertEqual(delta["stroke"]["size"], 14)
        self.assertEqual(delta["stroke"]["pts"], [0, 10, 800, 600])

        # Continuing the same stroke appends points in place.
        delta2 = hidden_artist.add_stroke(room, artist, "s1", "#111827", 14, [100, 200, 150, 250])
        self.assertIsNotNone(delta2)
        self.assertEqual(len(room["hiddenArtist"]["strokes"]), 1)
        self.assertEqual(len(room["hiddenArtist"]["strokes"][0]["pts"]), 8)

        # Mid-round snapshot persistence & reconnect replay preserves strokes.
        saved = RoomSnapshotStore.deserialize_room(json.loads(json.dumps(RoomSnapshotStore.serialize_room(room))))
        self.assertEqual(saved["hiddenArtist"]["strokes"], room["hiddenArtist"]["strokes"])

        self.assertIsNone(hidden_artist.undo_stroke(room, other))
        self.assertIsNotNone(hidden_artist.undo_stroke(room, artist))
        self.assertEqual(room["hiddenArtist"]["strokes"], [])

        hidden_artist.add_stroke(room, artist, "s2", "#2563eb", 5, [1, 2, 3, 4])
        self.assertIsNone(hidden_artist.clear_drawing(room, other))
        self.assertIsNotNone(hidden_artist.clear_drawing(room, "tv"))
        self.assertEqual(room["hiddenArtist"]["strokes"], [])

        # Enforces stroke cap
        for i in range(hidden_artist.MAX_STROKES + 5):
            hidden_artist.add_stroke(room, artist, f"cap-{i}", "#111827", 5, [10, 10])
        self.assertEqual(len(room["hiddenArtist"]["strokes"]), hidden_artist.MAX_STROKES)

    def test_rotation_skip_leave_forty_players_and_finish(self):
        room = new_room(players=3, turns=2)
        self.assertEqual(hidden_artist.total_rounds(room), 6)
        artists = []
        for r in range(6):
            artist = room["hiddenArtist"]["artistId"]
            artists.append(artist)
            hidden_artist.pick_word(room, artist, 0)
            if r == 0:
                skip_prompt(room)
                self.assertEqual(room["hiddenArtist"]["step"], hidden_artist.STEP_PICK)
                hidden_artist.pick_word(room, artist, 1)
            for p in room["players"]:
                if p["id"] != artist:
                    submit_answer(room, p["id"], room["hiddenArtist"]["secretWord"])
            enter_reveal(room)
            if r < 5:
                self.assertEqual(room["phase"], Phases.SCORED)
                start_round(room)
            else:
                self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertEqual(sorted(artists), ["p0", "p0", "p1", "p1", "p2", "p2"])
        self.assertTrue(finalize_round_scores(room))
        self.assertEqual(room["phase"], Phases.FINISHED)
        self.assertTrue(len(room["winners"]) >= 1)

        # Artist leaving during pick reassigns; leaving during draw finishes round.
        room2 = new_room(players=4)
        a0 = room2["hiddenArtist"]["artistId"]
        remove_player(room2, a0)
        self.assertNotEqual(room2["hiddenArtist"]["artistId"], a0)
        a1 = room2["hiddenArtist"]["artistId"]
        hidden_artist.pick_word(room2, a1, 0)
        remove_player(room2, a1)
        self.assertEqual(room2["phase"], Phases.SCORED)

        # 40-player room scales artist bonus fairly (capped at 10).
        big = new_room(players=40)
        big_artist = big["hiddenArtist"]["artistId"]
        hidden_artist.pick_word(big, big_artist, 0)
        word = big["hiddenArtist"]["secretWord"]
        for p in big["players"]:
            if p["id"] != big_artist:
                submit_answer(big, p["id"], word)
        artist_obj = next(p for p in big["players"] if p["id"] == big_artist)
        self.assertEqual(artist_obj["lastDelta"], 10)

        reset_game(room)
        self.assertIsNone(room["hiddenArtist"])
        start_round(room)
        switch_room_game(room, copy.deepcopy(GAMES["quick-bluff"]))
        self.assertIsNone(serialize_room_for_client(room, "p0")["hiddenArtist"])

    def test_mobile_touch_action_and_frontend_assets(self):
        self.assertIn("touch-action: none;", CSS)
        self.assertIn("handleHiddenArtistDrawEvent", JS)
        self.assertTrue((PUBLIC / "hidden-artist.js").is_file())
        self.assertTrue((PUBLIC / "hidden-artist.css").is_file())


class TestHiddenArtistBank(unittest.TestCase):
    ALL_WORDS = HIDDEN_ARTIST_WORDS + [w for pack in HIDDEN_ARTIST_PACKS.values() for w in pack]

    def test_at_least_500_words_split_and_themed(self):
        self.assertGreaterEqual(len(HIDDEN_ARTIST_WORDS), 500)
        easy = [w for w in HIDDEN_ARTIST_WORDS if w["difficulty"] == "easy"]
        hard = [w for w in HIDDEN_ARTIST_WORDS if w["difficulty"] == "hard"]
        self.assertGreaterEqual(len(easy), 200)
        self.assertGreaterEqual(len(hard), 200)
        self.assertEqual(
            [p["id"] for p in theme_packs_for_game("hidden-artist")],
            ["classic", "holiday", "kids", "desi", "pop", "sankranti"],
        )

    def test_unique_short_and_kid_safe(self):
        ids = [w["id"].lower() for w in self.ALL_WORDS]
        texts = [w["word"].lower() for w in self.ALL_WORDS]
        self.assertEqual(sorted({i for i in ids if ids.count(i) > 1}), [])
        self.assertEqual(sorted({t for t in texts if texts.count(t) > 1}), [])
        for entry in self.ALL_WORDS:
            self.assertTrue(check_kids_friendly(entry["word"])[0], entry["word"])
            self.assertLessEqual(len(entry["word"]), 24, entry["word"])


if __name__ == "__main__":
    unittest.main()
