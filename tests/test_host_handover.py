"""A host who leaves can say who hosts next, and everyone can tell who it is (#266)."""

import queue
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import app as app_mod
from server.identity import public_id
from server.store import ArcadeStore

HOST, ASHA, BEN = ("host-000000000000", "asha-000000000000", "ben-0000000000000")


class HostHandoverTests(unittest.TestCase):
    def setUp(self):
        _, created = app_mod.handle_action({"type": "create_room", "gameId": "great-minds", "clientId": HOST, "testRoom": True})
        self.code = created["code"]
        self.addCleanup(app_mod.rooms.pop, self.code, None)
        self.addCleanup(app_mod.subscribers.pop, self.code, None)
        self.addCleanup(app_mod.host_seen.pop, self.code, None)
        self.addCleanup(app_mod.host_page_closed.pop, self.code, None)
        for client, name in ((ASHA, "Asha"), (BEN, "Ben")):
            self._act("join_room", client, name=name)
        app_mod.subscribers[self.code] = [(c, queue.Queue()) for c in (HOST, ASHA, BEN)]
        self.room = app_mod.rooms[self.code]

    def _act(self, action, client, **extra):
        return app_mod.handle_action({"type": action, "code": self.code, "clientId": client, **extra})

    def _change(self, viewer):
        return app_mod.room_view(self.room, viewer)["hostChange"]

    def test_the_chosen_player_takes_over(self):
        self._act("leave_room", HOST, playerId=public_id(BEN))
        self.assertEqual(self.room["hostId"], BEN)
        view = app_mod.room_view(self.room, ASHA)
        self.assertEqual(view["hostRef"], public_id(BEN))
        self.assertIn(view["hostRef"], [p["id"] for p in view["players"]])
        self.assertNotIn(BEN, str(view))

    def test_a_choice_who_is_not_there_is_ignored(self):
        self._act("leave_room", HOST, playerId="nobody-0000000000")
        self.assertIn(self.room["hostId"], (ASHA, BEN))

    def test_only_the_host_can_choose(self):
        self._act("leave_room", ASHA, playerId=public_id(BEN))
        self.assertEqual(self.room["hostId"], HOST)

    def test_a_silent_host_is_replaced_though_the_stream_is_open(self):
        with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
            self._act("host_alive", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1059.0):
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1062.4):
            app_mod.drop_silent_host(self.room)
        self.assertIn(self.room["hostId"], (ASHA, BEN))
        self.assertEqual(self._change(BEN), {"name": "", "reason": "silent", "seconds": 62, "wasYou": False})
        self.assertTrue(self._change(HOST)["wasYou"])
        # The screen that hosted can still come back.
        self.assertEqual(self._act("rejoin", HOST)[1]["type"], "state")

    def test_the_host_page_closes_while_its_stream_is_still_open(self):
        self._act("join_as_player", HOST, name="Hema")
        with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
            self._act("host_alive", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1010.0):
            self._act("host_page_closed", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1014.9):
            self._act("host_page_closed", HOST)  # a duplicate does not extend the grace period
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1015.0):
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], ASHA)
        self.assertEqual(self._change(BEN), {"name": "Hema", "reason": "disconnected", "seconds": 0, "wasYou": False})
        former = next(p for p in self.room["players"] if p["id"] == HOST)
        self.assertFalse(former["connected"])
        self.assertNotIn(HOST, [client for client, _ in app_mod.subscribers[self.code]])
        self._act("leave_room", ASHA)
        self.assertEqual(self.room["hostId"], BEN)

    def test_a_quick_reload_or_return_keeps_the_host(self):
        for action in ("rejoin", "host_alive"):
            with self.subTest(action=action):
                with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
                    self._act("host_alive", HOST)
                    self._act("host_page_closed", HOST)
                with mock.patch.object(app_mod.time, "monotonic", return_value=1002.0):
                    self._act(action, HOST)
                with mock.patch.object(app_mod.time, "monotonic", return_value=1010.0):
                    app_mod.drop_silent_host(self.room)
                self.assertEqual(self.room["hostId"], HOST)
                self.assertIsNone(self._change(BEN))

    def test_another_open_host_tab_answers_the_presence_check(self):
        streams = app_mod.subscribers[self.code]
        other_tab = queue.Queue()
        streams.append((HOST, other_tab))
        closing_tab = streams[0][1]
        guest_tab = streams[1][1]

        with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
            self._act("host_page_closed", HOST)
        self.assertEqual(closing_tab.get_nowait(), {"type": "host_presence_check"})
        self.assertEqual(other_tab.get_nowait(), {"type": "host_presence_check"})
        self.assertTrue(guest_tab.empty())
        with mock.patch.object(app_mod.time, "monotonic", return_value=1001.0):
            self._act("host_alive", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1006.0):
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], HOST)
        self.assertIsNone(self._change(BEN))

        # A retained stream from the first tab cannot answer when the last tab closes.
        with mock.patch.object(app_mod.time, "monotonic", return_value=1007.0):
            self._act("host_page_closed", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1013.0):
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], ASHA)
        self.assertEqual(self._change(BEN)["reason"], "disconnected")

    def test_a_guest_cannot_report_that_the_host_page_closed(self):
        with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
            self._act("host_alive", HOST)
            self._act("host_page_closed", ASHA)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1010.0):
            app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], HOST)

    def test_admin_sets_how_long_a_host_may_be_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arcade.json"
            saved = ArcadeStore(path)
            self.assertEqual(saved.host_silent_seconds(), 60)
            for wrong in (29, 601, 90.5, "90", True, None):
                self.assertFalse(saved.set_host_silent_seconds(wrong))
            self.assertTrue(saved.set_host_silent_seconds(90))
            with mock.patch.object(app_mod, "store", ArcadeStore(path)):  # as after a restart
                with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
                    self._act("host_alive", HOST)
                with mock.patch.object(app_mod.time, "monotonic", return_value=1089.0):
                    app_mod.drop_silent_host(self.room)
                self.assertEqual(self.room["hostId"], HOST)
                with mock.patch.object(app_mod.time, "monotonic", return_value=1090.0):
                    app_mod.drop_silent_host(self.room)
                self.assertNotEqual(self.room["hostId"], HOST)

    def test_a_former_host_who_is_heard_again_is_connected(self):
        self._act("join_as_player", HOST, name="Hema")
        with mock.patch.object(app_mod.time, "monotonic", return_value=1000.0):
            self._act("host_alive", HOST)
        with mock.patch.object(app_mod.time, "monotonic", return_value=1062.0):
            app_mod.drop_silent_host(self.room)
        former = next(p for p in self.room["players"] if p["id"] == HOST)
        self.assertFalse(former["connected"])
        self._act("host_alive", HOST)
        self.assertTrue(former["connected"])
        # The page only sends it while it hosts or is shown as away.
        script = (Path(app_mod.__file__).parent.parent / "public" / "connection.js").read_text(encoding="utf-8")
        self.assertIn("state.room?.isHost || getMe()?.connected === false", script)

    def test_players_learn_that_the_host_left_or_lost_connection(self):
        self.assertIsNone(self._change(ASHA))
        self._act("leave_room", HOST, playerId=public_id(ASHA))
        self.assertEqual(self._change(BEN)["reason"], "left")
        app_mod.subscribers[self.code] = [(BEN, queue.Queue())]
        app_mod.ensure_room_host(self.room)
        self.assertEqual(self._change(BEN), {"name": "Asha", "reason": "disconnected", "seconds": 0, "wasYou": False})
        self._act("leave_room", BEN)
        self.assertNotIn(ASHA, str(app_mod.room_view(self.room, BEN)))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_message_names_the_reason(self):
        harness = r"""
            const assert = require("node:assert/strict");
            const vm = require("node:vm");
            const toasts = [];
            const context = vm.createContext({
              state: {}, window: {}, render() {}, showToast: (text) => toasts.push(text),
              document: { addEventListener() {} }, fetch: async () => ({}),
            });
            vm.runInContext(require("node:fs").readFileSync(process.argv[1], "utf8"), context);
            const say = (hostChange, isHost = false) => {
              const room = { code: "ABCD", players: [{ id: "p-ben", name: "Ben" }] };
              context.state.room = { ...room, hostRef: "p-asha" };
              context.applyRoomState({ ...room, hostRef: "p-ben", isHost, hostChange }, null);
              return toasts.pop();
            };
            const silent = { name: "Asha", reason: "silent", seconds: 62, wasYou: false };
            assert.equal(say(silent), "Ben is the host now. Asha was inactive for 62 seconds.");
            assert.equal(say(silent, true), "You're the host now. Asha was inactive for 62 seconds.");
            assert.equal(say({ ...silent, wasYou: true }), "Ben is the host now. You were inactive for 62 seconds.");
            assert.equal(say({ ...silent, name: "" }), "Ben is the host now. The host screen was inactive for 62 seconds.");
            assert.equal(say({ ...silent, reason: "left" }), "Ben is the host now. Asha left.");
            assert.equal(say({ ...silent, reason: "disconnected" }), "Ben is the host now. Asha lost connection.");
            assert.equal(say(null), "Ben is the host now.");
        """
        script = Path(app_mod.__file__).parent.parent / "public" / "connection.js"
        out = subprocess.run(["node", "-e", harness, str(script)], capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_room_whose_host_never_reported_is_left_alone(self):
        app_mod.drop_silent_host(self.room)
        self.assertEqual(self.room["hostId"], HOST)


if __name__ == "__main__":
    unittest.main()
