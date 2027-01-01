import json
import random
import unittest

from server import app, cube_count, game_logic
from server.store import _default_games


class CubeCountTests(unittest.TestCase):
    def test_gravity_camera_visibility_and_progression(self):
        for seed in range(100):
            rng = random.Random(seed)
            for number, size in enumerate((3, 3, 4, 4, 4, 5, 5, 5), 1):
                puzzle = cube_count.make_puzzle(number, rng)
                grid = puzzle["columnHeights"]
                self.assertEqual(len(grid), size)
                self.assertEqual(puzzle["exactTotal"], sum(map(sum, grid)))
                self.assertEqual(
                    sum(side == "top" for side, _ in puzzle["faces"]),
                    sum(height > 0 for row in grid for height in row),
                )
                for y, row in enumerate(grid):
                    for x, height in enumerate(row):
                        self.assertGreaterEqual(height, 0)
                        if x:
                            self.assertLessEqual(height, row[x - 1])
                        if y:
                            self.assertLessEqual(height, grid[y - 1][x])
                self.assertEqual(json.loads(json.dumps(puzzle)), puzzle)

    def test_earliest_exact_scores_once_and_other_guesses_are_private(self):
        config = next(entry["live"] for entry in _default_games() if entry["id"] == "cube-count")
        room = game_logic.create_room("COUNT", "host", game_config=config)
        for pid in ("later", "earlier", "near", "miss", "absent"):
            game_logic.add_or_reconnect_player(room, pid, pid)
        game_logic.start_round(room)
        total = room["currentPrompt"]["exactTotal"]
        for pid, guess in (("earlier", total), ("later", total), ("near", total - 1), ("miss", 1)):
            self.assertTrue(game_logic.submit_answer(room, pid, str(guess)))
        players = {p["id"]: p for p in room["players"]}
        self.assertLess(players["earlier"]["answeredAtMs"], players["later"]["answeredAtMs"])
        self.assertFalse(game_logic.submit_answer(room, "earlier", "1"))
        self.assertFalse(game_logic.unlock_answer(room, "earlier"))
        host = game_logic.serialize_room_for_client(room, "host")
        self.assertNotIn("exactTotal", host["currentPrompt"])
        self.assertNotIn("columnHeights", host["currentPrompt"])
        self.assertTrue(all(not p["answer"] for p in host["players"]))
        mine = game_logic.serialize_room_for_client(room, "earlier")
        self.assertEqual({p["id"]: p["answer"] for p in mine["players"] if p["answer"]}, {"earlier": str(total)})
        game_logic.enter_reveal(room)
        self.assertEqual({pid: p["score"] for pid, p in players.items()},
                         {"later": 3, "earlier": 4, "near": 1, "miss": 0, "absent": 0})
        self.assertTrue(players["earlier"]["lastSpeedBonus"])
        self.assertFalse(game_logic.finalize_round_scores(room))

    def test_room_host_guards_reset_and_leave(self):
        host = "qa-cube-host"
        player = "qa-cube-player"
        status, created = app.handle_action({
            "type": "create_room", "gameId": "cube-count", "clientId": host,
            "joinAsPlayer": True, "name": "Host", "testRoom": True,
        })
        self.assertEqual(status, 200)
        code = created["code"]

        def act(action, client, **extra):
            return app.handle_action({"type": action, "code": code, "clientId": client, **extra})

        self.addCleanup(act, "leave_room", host)
        self.addCleanup(act, "leave_room", player)
        self.assertEqual(act("join_room", player, name="Player")[0], 200)
        self.assertEqual(act("start_game", player)[0], 403)
        self.assertEqual(act("start_game", host)[0], 200)
        self.assertEqual(act("reveal_now", player)[0], 403)
        self.assertEqual(act("reset_game", player)[0], 403)
        self.assertEqual(act("submit_answer", player, answer=12, round=1)[0], 200)
        self.assertEqual(act("reset_game", host)[0], 200)
        _, response = act("rejoin", host)
        room = response["room"]
        self.assertEqual((room["phase"], room["round"], room["currentPrompt"]), ("lobby", 0, None))
        self.assertTrue(all(not p["locked"] and p["score"] == 0 for p in room["players"]))

        self.assertEqual(act("leave_room", player), (200, {"type": "left"}))
        self.assertEqual(act("rejoin", player)[1]["type"], "session_expired")
        self.assertEqual([p["id"] for p in act("rejoin", host)[1]["room"]["players"]], [host])
        self.assertEqual(act("leave_room", host), (200, {"type": "left"}))
        self.assertNotIn(code, app.rooms)

    def test_rejects_out_of_range_and_non_integer_guesses(self):
        for value in (0, 126, -1, True, None, 1.0, "１２", "", "+1", "1e2", "1234"):
            self.assertIsNone(cube_count.parse_guess(value))
        self.assertEqual(cube_count.parse_guess("125"), 125)
