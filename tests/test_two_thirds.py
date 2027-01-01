"""Two Thirds: exact scoring, duplicate picks, secret numbers, awards and the host's controls."""

import copy
import json
import unittest

from server import app as app_mod, store as store_mod, two_thirds
from server.game_logic import (
    Phases,
    add_or_reconnect_player,
    all_active_players_locked,
    create_room,
    enter_reveal,
    finalize_round_scores,
    remove_player,
    rename_player,
    reset_game,
    serialize_room_for_client,
    start_round,
    submit_answer,
    switch_room_game,
)

GAMES = {g["id"]: g["live"] for g in store_mod._default_games()}


class TestTwoThirds(unittest.TestCase):
    def _room(self, players=3, rounds=6):
        room = create_room("TWOT", "p0", game_config=copy.deepcopy(GAMES["two-thirds"]))
        room["settings"]["roundCount"] = rounds
        for i in range(players):
            add_or_reconnect_player(room, f"p{i}", f"Player {i:02d}")
        start_round(room)
        return room

    def _play(self, room, *guesses):
        for i, guess in enumerate(guesses):
            if guess is not None:
                self.assertTrue(submit_answer(room, f"p{i}", guess))
        enter_reveal(room)
        return room["twoThirds"]["result"]

    def _points(self, room):
        return {p["id"]: p["lastDelta"] for p in room["players"]}

    def test_closest_to_two_thirds_of_the_average_scores(self):
        room = self._room(3)
        result = self._play(room, "60", "30", "24")
        self.assertEqual((result["average"], result["target"]), (38.0, 25.3))
        self.assertEqual(self._points(room), {"p0": 0, "p1": 0, "p2": 2})
        self.assertEqual(room["phase"], Phases.SCORED)
        self.assertEqual([e["guess"] for e in result["guesses"]], [24, 30, 60])

    def test_hitting_the_rounded_target_scores_three(self):
        room = self._room(3)
        result = self._play(room, "60", "36", "24")
        self.assertEqual(result["target"], 26.7)
        self.assertEqual(self._points(room)["p2"], 2)
        room = self._room(3)
        result = self._play(room, "60", "33", 27)
        self.assertEqual(result["target"], 26.7)
        self.assertEqual(self._points(room)["p2"], 3)

    def test_equally_close_picks_tie_exactly(self):
        # Average 30, target 20: 10 and 30 are both 10 away.
        room = self._room(3)
        self._play(room, "10", "30", "50")
        self.assertEqual(self._points(room), {"p0": 2, "p1": 2, "p2": 0})

    def test_duplicates_count_in_the_first_half_and_cancel_in_the_second(self):
        room = self._room(3)
        for round_number in range(1, 7):
            if round_number > 1:
                start_round(room)
            cancel = round_number >= 4
            self.assertEqual(two_thirds.duplicates_cancel(room), cancel)
            result = self._play(room, "20", "20", "50")
            self.assertEqual(result["average"], 30.0)
            if cancel:
                self.assertEqual(self._points(room), {"p0": 0, "p1": 0, "p2": 2})
                self.assertEqual([e["canceled"] for e in result["guesses"]], [True, True, False])
            else:
                self.assertEqual(self._points(room), {"p0": 3, "p1": 3, "p2": 0})
        self.assertEqual(room["phase"], Phases.REVEAL)

    def test_everyone_on_duplicates_gets_no_points(self):
        room = self._room(4, rounds=4)
        room["round"] = 3
        result = self._play(room, "10", "10", "40", "40")
        self.assertEqual(result["winnerIds"], [])
        self.assertEqual([p["score"] for p in room["players"]], [0, 0, 0, 0])

    def test_no_numbers_and_missing_numbers(self):
        room = self._room(3)
        result = self._play(room)
        self.assertEqual((result["average"], result["target"], result["guesses"]), (None, None, []))
        start_round(room)
        result = self._play(room, "30", None, None)
        self.assertEqual((result["average"], result["winnerIds"]), (30.0, ["p0"]))

    def test_only_whole_numbers_from_0_to_100_are_accepted(self):
        room = self._room(3)
        for bad in ("-1", "101", "3.5", "abc", "", True, None, "١٢", "1000"):
            self.assertFalse(submit_answer(room, "p0", bad), bad)
        for good in (0, "100", " 7 "):
            self.assertTrue(submit_answer(room, "p0", good), good)
        self.assertEqual(room["players"][0]["answer"], "7")

    def test_a_number_reaches_only_its_owner_before_the_reveal(self):
        room = self._room(3)
        submit_answer(room, "p0", "41")
        submit_answer(room, "p1", "17")
        for viewer in ("p0", "p1", "p2", "tv"):
            out = serialize_room_for_client(room, viewer)
            self.assertIsNone(out["twoThirds"]["result"])
            for p in out["players"]:
                if p["id"] != viewer:
                    self.assertEqual(p["answer"], "")
        self.assertFalse(all_active_players_locked(room))
        submit_answer(room, "p2", "9")
        self.assertTrue(all_active_players_locked(room))
        enter_reveal(room)
        shown = serialize_room_for_client(room, "tv")["twoThirds"]["result"]["guesses"]
        self.assertEqual(sorted(e["guess"] for e in shown), [9, 17, 41])

    def test_finish_awards_and_reset(self):
        room = self._room(3, rounds=4)
        for round_number in range(1, 5):
            if round_number > 1:
                start_round(room)
            self.assertEqual(serialize_room_for_client(room, "tv")["twoThirds"]["awards"], [])
            self._play(room, "20", "40", "100" if round_number == 1 else "30")
        self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertTrue(finalize_round_scores(room))
        self.assertEqual(room["phase"], Phases.FINISHED)
        top = max(p["score"] for p in room["players"])
        self.assertEqual([w["score"] for w in room["winners"]], [top] * len(room["winners"]))
        awards = serialize_room_for_client(room, "tv")["twoThirds"]["awards"]
        self.assertEqual([(a["title"], a["playerId"]) for a in awards], [("Sharpest Mind", "p0"), ("Wildcard Pick", "p2")])
        json.dumps(room["twoThirds"])
        reset_game(room)
        self.assertIsNone(room["twoThirds"])
        self.assertEqual([p["score"] for p in room["players"]], [0, 0, 0])

    def test_leaving_renaming_and_switching_games(self):
        room = self._room(4)
        self._play(room, "20", "40", "60", "100")
        rename_player(room, "p1", "New Name")
        self.assertIn("New Name", [e["name"] for e in room["twoThirds"]["result"]["guesses"]])
        remove_player(room, "p3")
        self.assertNotIn("p3", room["twoThirds"]["stats"])
        self.assertIsNone(room["twoThirds"]["wildcard"])
        switch_room_game(room, copy.deepcopy(GAMES["most-likely-to"]))
        self.assertIsNone(room["twoThirds"])
        switch_room_game(room, copy.deepcopy(GAMES["two-thirds"]))
        self.assertEqual(room["settings"]["roundCount"], 6)
        start_round(room)
        self.assertEqual(room["phase"], Phases.WRITING)


class TestTwoThirdsActions(unittest.TestCase):
    def _act(self, client, action, **extra):
        return app_mod.handle_action({"type": action, "clientId": client, "code": self.code, **extra})

    def setUp(self):
        _, made = app_mod.handle_action(
            {"type": "create_room", "clientId": "tt-host", "gameId": "two-thirds", "testRoom": True}
        )
        self.code = made["room"]["code"]
        for cid in ("tt-host", "tt-a", "tt-b"):
            self._act(cid, "join_as_player", name=cid)

    def test_only_the_host_runs_the_match(self):
        for action in ("start_game", "update_settings"):
            self.assertEqual(self._act("tt-a", action, roundCount=4)[0], 403)
        self.assertEqual(self._act("tt-host", "update_settings", roundCount=4)[0], 200)
        self.assertEqual(app_mod.rooms[self.code]["settings"]["roundCount"], 4)
        self.assertEqual(self._act("tt-host", "start_game")[0], 200)
        for action in ("reveal_now", "next_round", "lock_scores", "reset_game"):
            self.assertEqual(self._act("tt-a", action)[0], 403, action)
        # Changing a number holds the round open, and the old number stays until a new one is sent.
        self.assertEqual(self._act("tt-host", "submit_answer", answer="40")[0], 200)
        self.assertEqual(self._act("tt-host", "unlock_answer")[0], 200)
        self.assertEqual(self._act("tt-b", "submit_answer", answer="50")[0], 200)
        # Zero is a number like any other.
        self.assertEqual(self._act("tt-a", "submit_answer", answer=0)[0], 200)
        self.assertEqual(next(p for p in app_mod.rooms[self.code]["players"] if p["id"] == "tt-a")["answer"], "0")
        self.assertEqual(app_mod.rooms[self.code]["phase"], Phases.WRITING)
        self.assertEqual(self._act("tt-host", "submit_answer", answer="30")[0], 200)
        self.assertEqual(app_mod.rooms[self.code]["phase"], Phases.SCORED)


if __name__ == "__main__":
    unittest.main()
