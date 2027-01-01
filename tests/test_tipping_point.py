"""Unit and integration tests for Tipping Point (Issue #397)."""

import copy
import math
import tempfile
import unittest
from pathlib import Path

from server import app as app_mod, room_persistence, store as store_mod, tipping_point
from server.game_logic import (
    Phases,
    add_or_reconnect_player,
    create_room,
    enter_reveal,
    finalize_round_scores,
    remove_player,
    reset_game,
    serialize_room_for_client,
    start_round,
    submit_answer,
    switch_room_game,
    unlock_answer,
)
from server.store import ArcadeStore

with tempfile.TemporaryDirectory() as _td:
    GAMES = {g["id"]: g["live"] for g in store_mod.ArcadeStore(Path(_td) / "arcade.json").data["games"]}


def make_room(player_count=4, round_count=6):
    room = create_room("TIPP", "p0", game_config=copy.deepcopy(GAMES["tipping-point"]))
    room["settings"]["roundCount"] = round_count
    for i in range(player_count):
        add_or_reconnect_player(room, f"p{i}", f"Player {i}")
    return room


class TestTippingPointLogic(unittest.TestCase):
    def test_limit_auto_scaling_across_room_sizes(self):
        for n in (0, 1, 2, 3, 4, 5, 6, 7):
            self.assertEqual(tipping_point.limit_for_players(n), 13, f"count={n}")
        self.assertEqual(tipping_point.limit_for_players(8), math.ceil(8 * 1.9))  # 16
        self.assertEqual(tipping_point.limit_for_players(10), 19)
        self.assertEqual(tipping_point.limit_for_players(20), 38)
        self.assertEqual(tipping_point.limit_for_players(40), 76)

    def test_parse_load_validation(self):
        self.assertEqual(tipping_point.parse_load({"platform": "a", "weight": 3}), ("A", 3))
        self.assertEqual(tipping_point.parse_load({"platform": "B", "weight": "5"}), ("B", 5))
        self.assertEqual(tipping_point.parse_load('{"platform":"c","weight":1}'), ("C", 1))
        self.assertEqual(tipping_point.parse_load("B:4"), ("B", 4))
        for bad in (
            None,
            "",
            "A",
            "D:3",
            "A:0",
            "A:6",
            {"platform": "D", "weight": 3},
            {"platform": "A", "weight": 0},
            {"platform": "A", "weight": 6},
            {"platform": "A", "weight": True},
            {"platform": "A", "weight": False},
            {"platform": "A", "weight": 2.5},
            {"platform": "A", "weight": "3.0"},
        ):
            self.assertIsNone(tipping_point.parse_load(bad), f"Should reject {bad!r}")

    def test_privacy_during_writing_and_public_after_reveal(self):
        room = make_room(4)
        start_round(room)
        self.assertTrue(submit_answer(room, "p0", {"platform": "B", "weight": 4}))
        self.assertTrue(submit_answer(room, "p1", {"platform": "C", "weight": 5}))

        for viewer, expected in (("p0", {"platform": "B", "weight": 4}), ("p1", {"platform": "C", "weight": 5}), ("p2", None), ("tv", None)):
            view = serialize_room_for_client(room, viewer)
            tp = view["tippingPoint"]
            self.assertIsNone(tp["result"])
            self.assertEqual(tp["myLoad"], expected)
            for p in view["players"]:
                self.assertEqual(p["answer"], "")
            by_id = {s["playerId"]: s for s in tp["submissions"]}
            self.assertTrue(by_id["p0"]["submitted"])
            self.assertTrue(by_id["p1"]["submitted"])
            self.assertFalse(by_id["p2"]["submitted"])
            for pid, sub in by_id.items():
                if pid == viewer and expected is not None:
                    self.assertEqual((sub["platform"], sub["weight"]), (expected["platform"], expected["weight"]))
                else:
                    self.assertIsNone(sub["platform"], f"{viewer} leaked {pid}'s platform")
                    self.assertIsNone(sub["weight"], f"{viewer} leaked {pid}'s weight")

        enter_reveal(room)
        tv_after = serialize_room_for_client(room, "tv")["tippingPoint"]
        self.assertIsNotNone(tv_after["result"])
        by_id = {s["playerId"]: s for s in tv_after["submissions"]}
        self.assertEqual((by_id["p0"]["platform"], by_id["p0"]["weight"]), ("B", 4))
        self.assertEqual((by_id["p1"]["platform"], by_id["p1"]["weight"]), ("C", 5))

    def test_exact_safe_and_tipped_boundary_and_score_floor(self):
        room = make_room(4, round_count=3)
        start_round(room)
        # Platform A total = 5 + 5 + 3 = 13 == limit -> SAFE
        submit_answer(room, "p0", {"platform": "A", "weight": 5})
        submit_answer(room, "p1", {"platform": "A", "weight": 5})
        submit_answer(room, "p2", {"platform": "A", "weight": 3})
        submit_answer(room, "p3", {"platform": "B", "weight": 2})
        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.SCORED)
        plat_a = next(pl for pl in room["tippingPoint"]["result"]["platforms"] if pl["id"] == "A")
        self.assertEqual((plat_a["total"], plat_a["tipped"], plat_a["status"]), (13, False, "safe"))
        self.assertEqual({p["id"]: p["score"] for p in room["players"]}, {"p0": 5, "p1": 5, "p2": 3, "p3": 2})

        # Round 2: Platform A total = 5 + 5 + 4 = 14 == limit + 1 -> TIPPED; p2 floored at 0
        start_round(room)
        submit_answer(room, "p0", {"platform": "A", "weight": 5})
        submit_answer(room, "p1", {"platform": "A", "weight": 5})
        submit_answer(room, "p2", {"platform": "A", "weight": 4})
        # p3 sits out -> 0 delta
        enter_reveal(room)
        plat_a2 = next(pl for pl in room["tippingPoint"]["result"]["platforms"] if pl["id"] == "A")
        self.assertEqual((plat_a2["total"], plat_a2["tipped"], plat_a2["status"]), (14, True, "tipped"))
        self.assertEqual({p["id"]: p["score"] for p in room["players"]}, {"p0": 0, "p1": 0, "p2": 0, "p3": 2})
        self.assertEqual({p["id"]: p["lastDelta"] for p in room["players"]}, {"p0": -5, "p1": -5, "p2": -4, "p3": 0})
        p2_contrib = next(c for c in plat_a2["contributors"] if c["playerId"] == "p2")
        self.assertTrue(p2_contrib["floored"])

    def test_large_40_player_room_persistence_reset_and_switch(self):
        room = make_room(40, round_count=1)
        start_round(room)
        self.assertEqual(room["tippingPoint"]["limit"], 76)
        for i in range(40):
            submit_answer(room, f"p{i}", {"platform": ("A", "B", "C")[i % 3], "weight": (i % 5) + 1})

        # Leave during writing removes player's secret load
        remove_player(room, "p39")
        self.assertNotIn("p39", room["tippingPoint"]["loads"])

        # Snapshot roundtrip stays JSON-serializable
        snap = room_persistence.RoomSnapshotStore.serialize_room(room)
        restored = room_persistence.RoomSnapshotStore.deserialize_room(snap)
        self.assertEqual(restored["tippingPoint"], room["tippingPoint"])

        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertEqual(room["tippingPoint"]["result"]["submittedCount"], 39)
        self.assertTrue(finalize_round_scores(room))
        self.assertEqual(room["phase"], Phases.FINISHED)

        reset_game(room)
        self.assertIsNone(room["tippingPoint"])
        self.assertEqual(room["round"], 0)
        self.assertEqual(serialize_room_for_client(room, "p0")["tippingPoint"]["limit"], 75)  # 39 players -> ceil(39*1.9) = 75

        switch_room_game(room, copy.deepcopy(GAMES["great-minds"]))
        self.assertIsNone(serialize_room_for_client(room, "p0")["tippingPoint"])

    def test_unlock_answer_clears_secret_load_during_writing(self):
        room = make_room(3)
        start_round(room)
        self.assertTrue(submit_answer(room, "p0", {"platform": "B", "weight": 4}))
        self.assertIn("p0", room["tippingPoint"]["loads"])
        self.assertTrue(unlock_answer(room, "p0"))
        self.assertNotIn("p0", room["tippingPoint"]["loads"])
        p0 = next(p for p in room["players"] if p["id"] == "p0")
        self.assertFalse(p0["locked"])
        view = serialize_room_for_client(room, "p0")["tippingPoint"]
        self.assertIsNone(view["myLoad"])
        sub = next(s for s in view["submissions"] if s["playerId"] == "p0")
        self.assertFalse(sub["submitted"])
        self.assertIsNone(sub["platform"])
        self.assertIsNone(sub["weight"])
        # Unlocking outside writing fails
        enter_reveal(room)
        self.assertFalse(unlock_answer(room, "p1"))

    def test_handle_action_host_only_403_guards_for_player_and_tv(self):
        h_id, p2_id, p3_id, tv_id = "tp-guard-h", "tp-guard-p2", "tp-guard-p3", "tp-guard-tv"
        st, created = app_mod.handle_action({
            "type": "create_room",
            "clientId": h_id,
            "gameId": "tipping-point",
            "joinAsPlayer": True,
            "name": "Host",
            "testRoom": True,
        })
        self.assertEqual(st, 200)
        code = created["code"]
        try:
            for cid, name in ((p2_id, "Player2"), (p3_id, "Player3")):
                st_j, _ = app_mod.handle_action({"type": "join_room", "code": code, "clientId": cid, "name": name})
                self.assertEqual(st_j, 200)
            st_tv, res_tv = app_mod.handle_action({"type": "join_room", "code": code, "clientId": tv_id, "asDisplay": True})
            self.assertEqual((st_tv, res_tv.get("role")), (200, "display"))

            # Lobby host-only guards
            for action, extra in (
                ("update_settings", {"roundCount": 4, "timerSeconds": 0}),
                ("start_game", {}),
                ("reset_game", {}),
            ):
                for cid in (p2_id, tv_id):
                    st_g, _ = app_mod.handle_action({"type": action, "code": code, "clientId": cid, **extra})
                    self.assertEqual(st_g, 403, f"Expected 403 for {cid} on {action} in lobby")

            # Host configures 1-round game with no timer and starts
            st_u, _ = app_mod.handle_action({
                "type": "update_settings", "code": code, "clientId": h_id, "roundCount": 4, "timerSeconds": 0,
            })
            self.assertEqual(st_u, 200)
            st_s, _ = app_mod.handle_action({"type": "start_game", "code": code, "clientId": h_id})
            self.assertEqual(st_s, 200)

            # Writing host-only guards
            for action in ("skip_prompt", "reveal_now", "reset_game"):
                for cid in (p2_id, tv_id):
                    st_g, _ = app_mod.handle_action({"type": action, "code": code, "clientId": cid})
                    self.assertEqual(st_g, 403, f"Expected 403 for {cid} on {action} in writing")

            # Scored phase guard on next_round
            st_r, _ = app_mod.handle_action({"type": "reveal_now", "code": code, "clientId": h_id})
            self.assertEqual(st_r, 200)
            self.assertEqual(app_mod.rooms[code]["phase"], Phases.SCORED)
            for cid in (p2_id, tv_id):
                st_g, _ = app_mod.handle_action({"type": "next_round", "code": code, "clientId": cid})
                self.assertEqual(st_g, 403, f"Expected 403 for {cid} on next_round in scored")

            # Advance to final round reveal phase and verify lock_scores guard
            app_mod.rooms[code]["round"] = 4
            app_mod.rooms[code]["phase"] = Phases.REVEAL
            for cid in (p2_id, tv_id):
                st_g, _ = app_mod.handle_action({"type": "lock_scores", "code": code, "clientId": cid})
                self.assertEqual(st_g, 403, f"Expected 403 for {cid} on lock_scores in reveal")
        finally:
            for cid in (p2_id, p3_id, tv_id, h_id):
                app_mod.handle_action({"type": "leave_room", "code": code, "clientId": cid})


class TestTippingPointCatalogAndUI(unittest.TestCase):
    def test_catalog_entry_and_frontend_contracts(self):
        with tempfile.TemporaryDirectory() as td:
            st = ArcadeStore(Path(td) / "arcade.json")
            game = st.get_game("tipping-point")
            self.assertIsNotNone(game)
            self.assertTrue(game["published"])
            self.assertEqual(game["live"]["maxPlayers"], 40)
            self.assertEqual(game["live"]["minPlayers"], 3)
            self.assertEqual(game["live"]["settings"]["roundCount"], 6)
            self.assertEqual(game["live"]["settings"]["timerSeconds"], 25)

        root = Path(__file__).resolve().parent.parent
        js = (root / "public" / "tipping-point.js").read_text(encoding="utf-8")
        css = (root / "public" / "tipping-point.css").read_text(encoding="utf-8")
        self.assertIn("SAFE ✓", js)
        self.assertIn("TIPPED ✕", js)
        self.assertIn("Drop Weight", js)
        self.assertIn("Reveal Platforms", js)
        self.assertIn("Next Round", js)
        self.assertIn("renderTimerMarkup(", js)
        self.assertIn("resetTippingPointState(", js)
        self.assertIn("prefers-reduced-motion: reduce", css)
        self.assertIn('html[data-theme="dark"]', css)


if __name__ == "__main__":
    unittest.main()
