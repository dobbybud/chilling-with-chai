import os
import unittest
from unittest import mock

from server import app as app_mod


class TestMinimumPlayers(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"APP_ENV": "production", "K_SERVICE": ""})
        env.start()
        self.addCleanup(env.stop)

    def _room(self, game_id, players=1):
        _, created = app_mod.handle_action({"type": "create_room", "gameId": game_id, "clientId": "mp-0"})
        self.code = created["code"]
        self.addCleanup(app_mod.rooms.pop, self.code, None)
        for i in range(players):
            self._act("join_room", f"mp-{i}", name=f"P{i}")
        return app_mod.rooms[self.code]

    def _act(self, action, client="mp-0", **extra):
        return app_mod.handle_action({"type": action, "code": self.code, "clientId": client, **extra})

    def test_one_player_plays_a_whole_round_without_bots(self):
        for game_id in ("melody-movie-maestro", "flag-quest"):
            with self.subTest(game_id):
                room = self._room(game_id)
                self.assertEqual(self._act("rejoin")[1]["room"]["minPlayers"], 1)
                self.assertEqual(self._act("start_game")[0], 200)
                self.assertEqual([p["name"] for p in room["players"]], ["P0"])
                self._act("submit_answer", answer=str(room["currentPrompt"]["answerIndex"]))
                self.assertNotEqual(room["phase"], "writing")
                self._act("lock_scores")
                self.assertGreater(room["players"][0]["score"], 0)

    def test_production_never_fills_up_with_bots(self):
        for game_id, players, needed in (("great-minds", 1, 2), ("starshot", 1, 2), ("quick-bluff", 2, 3), ("flag-quest", 0, 1)):
            with self.subTest(game_id):
                room = self._room(game_id, players)
                status, reply = self._act("start_game")
                self.assertEqual(status, 400)
                self.assertIn(f"at least {needed} player", reply["message"])
                self.assertEqual((room["phase"], len(room["players"])), ("lobby", players))

    def test_staging_still_fills_up_with_bots(self):
        room = self._room("quick-bluff")
        with mock.patch.dict(os.environ, {"APP_ENV": "staging"}):
            self.assertEqual(self._act("start_game")[0], 200)
        self.assertEqual(len(room["players"]), 3)

    def test_team_play_needs_two(self):
        self._room("trivia-showdown")
        self._act("update_settings", playMode="team")
        self.assertEqual(self._act("rejoin")[1]["room"]["minPlayers"], 2)

    def test_a_running_game_goes_on_when_a_player_leaves(self):
        room = self._room("great-minds", 2)
        self.assertEqual(self._act("start_game")[0], 200)
        self._act("leave_room", "mp-1")
        self._act("submit_answer", answer="PIE")
        self.assertEqual(room["phase"], "writing")
        self.assertEqual(self._act("next_round")[0], 200)
        self.assertEqual(len(room["players"]), 1)


if __name__ == "__main__":
    unittest.main()
