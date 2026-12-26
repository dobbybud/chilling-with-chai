"""Unit & HTTP+SSE integration tests for Issue #27: Host Switch Game flow."""

import json
import threading
import unittest
from http.client import HTTPConnection

from server import app as server_app
from server.game_logic import (
    Phases,
    add_or_reconnect_player,
    create_room,
    start_round,
    submit_answer,
    switch_room_game,
)
from server.room_persistence import RoomSnapshotStore


class TestSwitchRoomGameUnit(unittest.TestCase):
    def test_switch_room_game_resets_state_and_preserves_players(self):
        room = create_room("CHAI", "host-1")
        p1 = add_or_reconnect_player(room, "p1", "Asha")
        p2 = add_or_reconnect_player(room, "p2", "Vikram")
        p3 = add_or_reconnect_player(room, "p3", "Meera")
        p4 = add_or_reconnect_player(room, "p4", "Rohan")
        saved_colors = {p["id"]: p["color"] for p in room["players"]}

        start_round(room)
        submit_answer(room, "p1", "Tea")
        submit_answer(room, "p2", "Tea")
        p1["score"] = 12
        p2["score"] = 9
        p1["streak"] = 3
        room["history"] = [{"round": 1, "prompt": "Morning drink"}]
        room["winners"] = [p1["id"]]
        room["phase"] = Phases.FINISHED
        room["starshotResults"] = [{"playerId": "p1", "tier": "supernova"}]
        room["voteEntries"] = [{"id": "v1", "playerId": "p1", "text": "x", "votes": ["p2"]}]

        # Switch from great-minds (blank-slate) -> english-codenames
        cn_cfg = server_app.store.get_game("english-codenames")["live"]
        switch_room_game(room, cn_cfg)

        self.assertEqual(room["code"], "CHAI")
        self.assertEqual(room["hostId"], "host-1")
        self.assertEqual(room["gameId"], "english-codenames")
        self.assertEqual(room["template"], "codenames")
        self.assertEqual(room["phase"], Phases.LOBBY)
        self.assertEqual(room["round"], 0)
        self.assertEqual(room["history"], [])
        self.assertEqual(room["winners"], [])
        self.assertEqual(room["groups"], [])
        self.assertEqual(room["starshotResults"], [])
        self.assertEqual(room["voteEntries"], [])
        self.assertIsNone(room["codenames"])
        self.assertIsNone(room["currentPrompt"])

        self.assertEqual([p["id"] for p in room["players"]], ["p1", "p2", "p3", "p4"])
        for p in room["players"]:
            self.assertEqual(p["color"], saved_colors[p["id"]])
            self.assertEqual(p["score"], 0)
            self.assertEqual(p["answer"], "")
            self.assertEqual(p["vote"], "")
            self.assertFalse(p["locked"])
            self.assertEqual(p["streak"], 0)
            self.assertEqual(p["cnRole"], "operative")
            self.assertIn(p["team"], ("red", "blue"))
        red_count = sum(1 for p in room["players"] if p["team"] == "red")
        blue_count = sum(1 for p in room["players"] if p["team"] == "blue")
        self.assertEqual(red_count, 2)
        self.assertEqual(blue_count, 2)

        # Verify RoomSnapshotStore JSON serialization compatibility
        snap = RoomSnapshotStore.serialize_room(room)
        raw = json.dumps(snap)
        restored = RoomSnapshotStore.deserialize_room(json.loads(raw))
        self.assertIsNotNone(restored)
        self.assertEqual(restored["gameId"], "english-codenames")
        self.assertEqual(len(restored["players"]), 4)
        self.assertIsInstance(restored["starshotInFlight"], set)

        # Switch back to a non-team game (flag-quest / trivia) and verify cleanup
        fq_cfg = server_app.store.get_game("flag-quest")["live"]
        switch_room_game(room, fq_cfg)
        self.assertEqual(room["gameId"], "flag-quest")
        self.assertEqual(room["template"], "trivia")
        self.assertEqual(room["phase"], Phases.LOBBY)
        self.assertEqual(len(room["players"]), 4)
        for p in room["players"]:
            self.assertEqual(p["score"], 0)
            self.assertEqual(p["cnRole"], "operative")
            self.assertEqual(p["team"], "")


class TestSwitchGameEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server_app.ArcadeHTTPServer(("127.0.0.1", 0), server_app.GreatMindsHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _post_json(self, path, payload):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                path,
                body=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body
        finally:
            conn.close()

    def _read_sse_event(self, code, client_id, target_event, trigger_fn, timeout=3.0):
        received = {"event": None, "data": None}
        ready = threading.Event()

        def _reader():
            conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout + 2)
            try:
                conn.request("GET", f"/api/events?room={code}&clientId={client_id}")
                resp = conn.getresponse()
                while True:
                    line = resp.fp.readline().decode("utf-8", errors="ignore")
                    if not line:
                        break
                    line = line.rstrip("\r\n")
                    if line.startswith("data:"):
                        msg = json.loads(line.split(":", 1)[1].strip())
                        if not ready.is_set():
                            ready.set()
                        if msg.get("event") == target_event:
                            received["event"] = msg.get("event")
                            received["data"] = msg
                            break
            finally:
                conn.close()

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        ready.wait(timeout=2.0)
        trigger_fn()
        t.join(timeout=timeout)
        return received

    def test_switch_game_rest_endpoint_guards_and_sse(self):
        # Create room as host with 2 players
        st, created = self._post_json(
            "/api/action",
            {"type": "create_room", "gameId": "great-minds", "clientId": "host-sw1", "joinAsPlayer": True, "name": "Host"},
        )
        self.assertEqual(st, 200)
        code = created["code"]
        try:
            st, joined = self._post_json(
                "/api/action",
                {"type": "join_room", "code": code, "clientId": "player-sw1", "name": "Neha"},
            )
            self.assertEqual(st, 200)

            # Non-host must get 403
            st, err = self._post_json(
                f"/api/rooms/{code}/switch-game",
                {"clientId": "player-sw1", "gameId": "trivia-showdown"},
            )
            self.assertEqual(st, 403)
            self.assertIn("host", err.get("message", "").lower())

            # Missing gameId must get 400
            st, err = self._post_json(
                f"/api/rooms/{code}/switch-game",
                {"clientId": "host-sw1", "gameId": ""},
            )
            self.assertEqual(st, 400)

            # Unknown / unpublished gameId must get 404
            st, err = self._post_json(
                f"/api/rooms/{code}/switch-game",
                {"clientId": "host-sw1", "gameId": "does-not-exist"},
            )
            self.assertEqual(st, 404)

            st, err = self._post_json(
                f"/api/rooms/{code}/switch-game",
                {"clientId": "host-sw1", "gameId": "bubble-hop"},
            )
            self.assertEqual(st, 404)

            # Unknown room code must get 404
            st, err = self._post_json(
                "/api/rooms/ZZZZZZ/switch-game",
                {"clientId": "host-sw1", "gameId": "trivia-showdown"},
            )
            self.assertEqual(st, 404)

            # Host switch triggers SSE game_switched for connected player phone
            def _do_switch():
                status, body = self._post_json(
                    f"/api/rooms/{code}/switch-game",
                    {"clientId": "host-sw1", "gameId": "trivia-showdown"},
                )
                self.assertEqual(status, 200)
                self.assertTrue(body.get("ok"))
                self.assertEqual(body["gameId"], "trivia-showdown")
                self.assertEqual(body["room"]["phase"], Phases.LOBBY)
                self.assertEqual(body["room"]["gameId"], "trivia-showdown")
                self.assertEqual(
                    sorted(p["id"] for p in body["room"]["players"]),
                    ["host-sw1", "player-sw1"],
                )

            sse_ev = self._read_sse_event(code, "player-sw1", "game_switched", _do_switch)
            self.assertEqual(sse_ev["event"], "game_switched")
            self.assertIsNotNone(sse_ev["data"])
            self.assertEqual(sse_ev["data"]["room"]["gameId"], "trivia-showdown")
            self.assertEqual(sse_ev["data"]["room"]["phase"], Phases.LOBBY)
            self.assertEqual(len(sse_ev["data"]["room"]["players"]), 2)
        finally:
            self._post_json("/api/action", {"type": "leave_room", "code": code, "clientId": "player-sw1"})
            self._post_json("/api/action", {"type": "leave_room", "code": code, "clientId": "host-sw1"})


if __name__ == "__main__":
    unittest.main()
