"""Unit, privacy, timing, persistence, and UI contract tests for Hold the Clock (#393)."""

import copy
import json
import time
import unittest

from server import app as app_mod, hold_the_clock, store as store_mod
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
    update_waiting,
)
from server.room_persistence import RoomSnapshotStore
from tests.frontend import PUBLIC

GAMES = {g["id"]: g["live"] for g in store_mod._default_games()}


def new_room(players=3, rounds=7, bank_seconds=120, timer_seconds=45):
    room = create_room("CLCK", "tv", game_config=copy.deepcopy(GAMES["hold-the-clock"]))
    room["settings"]["roundCount"] = rounds
    room["settings"]["timeBankSeconds"] = bank_seconds
    room["settings"]["timerSeconds"] = timer_seconds
    for i in range(players):
        add_or_reconnect_player(room, f"p{i}", f"Player {i:02d}")
    start_round(room)
    return room


class TestHoldTheClockRules(unittest.TestCase):
    def test_privacy_during_holding_and_reveal_and_full_breakdown_at_finish(self):
        room = new_room(players=3, rounds=2, bank_seconds=60)
        t0 = int(time.time() * 1000) - 4000
        hold_the_clock.begin_round(room, now_ms=t0)

        ok, err = hold_the_clock.start_hold(room, "p0", now_ms=t0 + 1000)
        self.assertTrue(ok, err)
        ok, err = hold_the_clock.start_hold(room, "p1", now_ms=t0 + 1200)
        self.assertTrue(ok, err)
        hold_the_clock.end_hold(room, "p1", now_ms=t0 + 3200)

        # During holding: every viewer sees only their own remainingMs, isHolding, currentBidMs.
        for viewer in ("p0", "p1", "p2", "tv"):
            view = serialize_room_for_client(room, viewer)
            htc = view["holdTheClock"]
            self.assertEqual(htc["phase"], "holding")
            self.assertEqual(htc["roundHistory"], [])
            self.assertIsNone(htc["finalBreakdown"])
            self.assertIsNone(htc["result"])
            for p in htc["players"]:
                if p["id"] != viewer:
                    self.assertIsNone(p["remainingMs"], (viewer, p))
                    self.assertFalse(p["isHolding"], (viewer, p))
                    self.assertEqual(p["currentBidMs"], 0, (viewer, p))
            for p in view["players"]:
                self.assertFalse(p["locked"])
                self.assertEqual(p["answer"], "")
        self.assertTrue(serialize_room_for_client(room, "p0")["holdTheClock"]["myState"]["isHolding"])
        self.assertEqual(serialize_room_for_client(room, "p1")["holdTheClock"]["myState"]["currentBidMs"], 2000)
        self.assertIsNone(serialize_room_for_client(room, "tv")["holdTheClock"]["myState"]["remainingMs"])

        # Resolve round 1: p0 was holding for >2000ms (stopped at reveal now_ms).
        hold_the_clock.score_round(room, now_ms=t0 + 6000)
        room["phase"] = Phases.SCORED
        for viewer in ("p0", "p1", "p2", "tv"):
            view = serialize_room_for_client(room, viewer)
            htc = view["holdTheClock"]
            self.assertEqual(htc["phase"], "reveal")
            self.assertEqual(htc["result"]["winnerIds"], ["p0"])
            self.assertNotIn("topBidMs", htc["result"])
            self.assertNotIn("bids", htc["result"])
            self.assertEqual(htc["roundHistory"], [])
            self.assertIsNone(htc["finalBreakdown"])
            for p in htc["players"]:
                if p["id"] != viewer:
                    self.assertIsNone(p["remainingMs"], (viewer, p))
                    self.assertFalse(p["isHolding"], (viewer, p))
                    self.assertEqual(p["currentBidMs"], 0, (viewer, p))

        # Round 2 -> finished reveals full time breakdown and bid history.
        room["round"] = 2
        room["phase"] = Phases.WRITING
        hold_the_clock.begin_round(room, now_ms=t0 + 10000)
        hold_the_clock.start_hold(room, "p2", now_ms=t0 + 11000)
        hold_the_clock.end_hold(room, "p2", now_ms=t0 + 12500)
        hold_the_clock.score_round(room, now_ms=t0 + 16000)
        room["phase"] = Phases.REVEAL
        self.assertTrue(finalize_round_scores(room))
        fin = serialize_room_for_client(room, "tv")["holdTheClock"]
        self.assertEqual(fin["phase"], "finished")
        self.assertEqual(len(fin["roundHistory"]), 2)
        breakdown = {row["id"]: row for row in fin["finalBreakdown"]}
        self.assertEqual(breakdown["p0"]["usedMs"], 5000)
        self.assertEqual(breakdown["p0"]["remainingMs"], 55000)
        self.assertEqual(breakdown["p1"]["usedMs"], 2000)
        self.assertEqual(breakdown["p1"]["remainingMs"], 58000)
        self.assertEqual(breakdown["p2"]["usedMs"], 1500)
        self.assertEqual(breakdown["p2"]["remainingMs"], 58500)

    def test_holding_past_zero_caps_at_remaining_bank_and_disables_further_bids(self):
        room = new_room(players=3, rounds=3, bank_seconds=60)
        t0 = int(time.time() * 1000) - 4000
        hold_the_clock.begin_round(room, now_ms=t0)
        room["holdTheClock"]["banks"]["p0"] = 3000
        hold_the_clock.begin_round(room, now_ms=t0)
        # Re-set after begin_round initialized banks on round 1.
        room["holdTheClock"]["banks"]["p0"] = 3000
        room["holdTheClock"]["holds"]["p0"]["startRemainingMs"] = 3000

        ok, _ = hold_the_clock.start_hold(room, "p0", now_ms=t0 + 1000)
        self.assertTrue(ok)
        # Cap after 10s elapsed when bank only had 3s.
        capped = hold_the_clock.cap_expired_holds(room, now_ms=t0 + 11000)
        self.assertEqual(capped, ["p0"])
        self.assertEqual(room["holdTheClock"]["banks"]["p0"], 0)
        self.assertEqual(room["holdTheClock"]["holds"]["p0"]["bidMs"], 3000)

        hold_the_clock.score_round(room, now_ms=t0 + 11000)
        room["round"] = 2
        hold_the_clock.begin_round(room, now_ms=t0 + 12000)
        ok, err = hold_the_clock.start_hold(room, "p0", now_ms=t0 + 12500)
        self.assertFalse(ok)
        self.assertIn("Time bank empty", err)
        my_state = serialize_room_for_client(room, "p0")["holdTheClock"]["myState"]
        self.assertTrue(my_state["outOfTime"])
        self.assertEqual(my_state["remainingMs"], 0)

    def test_exact_tie_within_100ms_and_outside_100ms_and_sit_out(self):
        room = new_room(players=4, rounds=3, bank_seconds=60)
        t0 = 1_700_000_000_000
        # Near tie: p0 holds 5000ms, p1 holds 4900ms (100ms diff -> share win), p2 holds 4899ms (101ms diff -> no point), p3 sits out.
        hold_the_clock.begin_round(room, now_ms=t0)
        for pid, dur in (("p0", 5000), ("p1", 4900), ("p2", 4899)):
            hold_the_clock.start_hold(room, pid, now_ms=t0)
            hold_the_clock.end_hold(room, pid, now_ms=t0 + dur)
        result = hold_the_clock.score_round(room, now_ms=t0 + 6000)
        self.assertEqual(result["winnerIds"], ["p0", "p1"])
        scores = {p["id"]: p["score"] for p in room["players"]}
        self.assertEqual(scores, {"p0": 1, "p1": 1, "p2": 0, "p3": 0})

        # Sitting out does not share a win even if max bid <= 100ms.
        room["round"] = 2
        hold_the_clock.begin_round(room, now_ms=t0 + 10000)
        hold_the_clock.start_hold(room, "p3", now_ms=t0 + 10000)
        hold_the_clock.end_hold(room, "p3", now_ms=t0 + 10050)
        result2 = hold_the_clock.score_round(room, now_ms=t0 + 11000)
        self.assertEqual(result2["winnerIds"], ["p3"])

        # Nobody bids -> 0 points awarded.
        room["round"] = 3
        hold_the_clock.begin_round(room, now_ms=t0 + 20000)
        result3 = hold_the_clock.score_round(room, now_ms=t0 + 21000)
        self.assertTrue(result3["noBids"])
        self.assertEqual(result3["winnerIds"], [])
        self.assertEqual({p["id"]: p["score"] for p in room["players"]}, {"p0": 1, "p1": 1, "p2": 0, "p3": 1})

    def test_entry_window_auto_resolve_and_disconnect_stop(self):
        room = new_room(players=3, rounds=3, bank_seconds=60)
        t0 = int(time.time() * 1000) - 4000
        hold_the_clock.begin_round(room, now_ms=t0)

        # Release before 5s entry window does NOT resolve yet.
        hold_the_clock.start_hold(room, "p0", now_ms=t0 + 500)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 2000)
        self.assertFalse(hold_the_clock.should_auto_resolve(room, now_ms=t0 + 4999))
        # After 5s entry window, with someone having bid and nobody active, auto-resolve triggers.
        self.assertTrue(hold_the_clock.should_auto_resolve(room, now_ms=t0 + 5000))

        # Disconnect while holding stops active hold cleanly at server time.
        hold_the_clock.start_hold(room, "p1", now_ms=t0 + 1000)
        self.assertFalse(hold_the_clock.should_auto_resolve(room, now_ms=t0 + 5500))
        self.assertTrue(hold_the_clock.stop_active_hold(room, "p1", now_ms=t0 + 3500))
        self.assertEqual(room["holdTheClock"]["banks"]["p1"], 57500)
        self.assertTrue(hold_the_clock.should_auto_resolve(room, now_ms=t0 + 5500))

        # Paused room waiting for players must never auto-resolve.
        room["waitingForPlayers"] = True
        self.assertFalse(hold_the_clock.should_auto_resolve(room, now_ms=t0 + 5500))
        room.pop("waitingForPlayers", None)

    def test_remove_player_below_min_players_does_not_score_before_update_waiting(self):
        room = new_room(players=3, rounds=3, bank_seconds=60)
        t0 = int(time.time() * 1000) - 6000
        hold_the_clock.begin_round(room, now_ms=t0)
        hold_the_clock.start_hold(room, "p0", now_ms=t0 + 500)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 2000)
        hold_the_clock.start_hold(room, "p1", now_ms=t0 + 1000)

        # Removing the last active holder drops below minPlayers (3): must NOT score before update_waiting.
        remove_player(room, "p1")
        self.assertEqual(room["phase"], Phases.WRITING)
        self.assertEqual(room["holdTheClock"]["roundHistory"], [])
        self.assertEqual(next(p for p in room["players"] if p["id"] == "p0")["score"], 0)

        update_waiting(room)
        self.assertTrue(room["waitingForPlayers"])
        add_or_reconnect_player(room, "p3", "Newcomer")
        update_waiting(room)
        self.assertNotIn("waitingForPlayers", room)
        self.assertEqual((room["phase"], room["round"]), (Phases.WRITING, 1))
        self.assertEqual(room["holdTheClock"]["roundHistory"], [])
        self.assertEqual({p["id"]: p["score"] for p in room["players"]}, {"p0": 0, "p2": 0, "p3": 0})

    def test_standard_guards_reset_switch_leave_snapshot_and_40_players(self):
        room = new_room(players=40, rounds=2, bank_seconds=60)
        self.assertFalse(skip_prompt(room))
        self.assertFalse(submit_answer(room, "p0", "123"))
        self.assertFalse(unlock_answer(room, "p0"))
        self.assertFalse(all_active_players_locked(room))

        t0 = int(time.time() * 1000) - 4000
        hold_the_clock.begin_round(room, now_ms=t0)
        for i in range(40):
            hold_the_clock.start_hold(room, f"p{i}", now_ms=t0)
            hold_the_clock.end_hold(room, f"p{i}", now_ms=t0 + (i + 1) * 150)
        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.SCORED)
        self.assertEqual(room["holdTheClock"]["lastResult"]["winnerIds"], ["p39"])

        # Snapshot roundtrip preserves all Hold the Clock data cleanly.
        saved = RoomSnapshotStore.deserialize_room(json.loads(json.dumps(RoomSnapshotStore.serialize_room(room))))
        self.assertEqual(saved["holdTheClock"], room["holdTheClock"])

        # Leave room removes player cleanly.
        remove_player(room, "p39")
        self.assertEqual(len(room["players"]), 39)
        self.assertNotIn("p39", room["holdTheClock"]["lastResult"]["winnerIds"])

        # Reset and switch game clear state cleanly.
        reset_game(room)
        self.assertIsNone(serialize_room_for_client(room, "tv")["holdTheClock"])
        start_round(room)
        switch_room_game(room, copy.deepcopy(GAMES["quick-bluff"]))
        self.assertIsNone(serialize_room_for_client(room, "p0")["holdTheClock"])

    def test_http_host_guards_and_reconnect_stops_active_hold(self):
        host = "host-htc-0123456789"
        p1 = "play-htc-1123456789"
        p2 = "play-htc-2123456789"
        p3 = "play-htc-3123456789"
        st, created = app_mod.handle_action(
            {"type": "create_room", "clientId": host, "gameId": "hold-the-clock", "testRoom": True}
        )
        self.assertEqual(st, 200)
        code = created["code"]
        self.addCleanup(lambda: app_mod.rooms.pop(code, None))
        for cid, name in ((p1, "Maya"), (p2, "Ravi"), (p3, "Asha")):
            self.assertEqual(
                app_mod.handle_action({"type": "join_room", "code": code, "clientId": cid, "name": name})[0],
                200,
            )

        for action in ("start_game", "update_settings", "reveal_now", "next_round", "lock_scores", "reset_game"):
            st, _ = app_mod.handle_action({"type": action, "code": code, "clientId": p1})
            self.assertEqual(st, 403, action)

        # update_settings validates timerSeconds against TIMER_CHOICES (30, 45, 60) for Hold the Clock.
        for bad_timer in (0, 15, 20, 25, 90, True):
            app_mod.handle_action({"type": "update_settings", "code": code, "clientId": host, "timerSeconds": bad_timer})
            self.assertEqual(app_mod.rooms[code]["settings"]["timerSeconds"], 45, bad_timer)
        app_mod.handle_action({"type": "update_settings", "code": code, "clientId": host, "timerSeconds": 60})
        self.assertEqual(app_mod.rooms[code]["settings"]["timerSeconds"], 60)
        app_mod.handle_action({"type": "update_settings", "code": code, "clientId": host, "timerSeconds": 45})

        self.assertEqual(app_mod.handle_action({"type": "start_game", "code": code, "clientId": host})[0], 200)
        st, started = app_mod.handle_action({"type": "htc_hold_start", "code": code, "clientId": p1})
        self.assertEqual(st, 200)
        self.assertTrue(started["myState"]["isHolding"])

        # Reconnecting mid-round safely stops the active hold and preserves remaining bank.
        st, rejoined = app_mod.handle_action({"type": "rejoin", "code": code, "clientId": p1})
        self.assertEqual(st, 200)
        self.assertFalse(rejoined["room"]["holdTheClock"]["myState"]["isHolding"])
        self.assertTrue(rejoined["room"]["holdTheClock"]["myState"]["hasBid"])
        self.assertGreater(rejoined["room"]["holdTheClock"]["myState"]["remainingMs"], 0)

    def test_late_joiner_gets_immediate_proportional_bank_independent_of_secrets(self):
        t0 = 1_700_000_000_000
        expected_r3_writing = (120_000 * 5) // 7
        expected_r3_scored = (120_000 * 4) // 7

        def build_r3_room(banks_override, phase=Phases.WRITING):
            r = new_room(players=3, rounds=7, bank_seconds=120)
            hold_the_clock.begin_round(r, now_ms=t0)
            r["holdTheClock"]["roundHistory"] = [
                {"round": 1, "winnerIds": ["p0"], "bids": {"p0": 1000, "p1": 0, "p2": 0}},
                {"round": 2, "winnerIds": ["p1"], "bids": {"p0": 0, "p1": 1000, "p2": 0}},
            ]
            r["round"] = 3
            r["phase"] = phase
            r["holdTheClock"]["banks"].update(banks_override)
            r["holdTheClock"]["roundStartBanks"] = dict(r["holdTheClock"]["banks"])
            return r

        # Room A has a player at 0ms and another at 15s; Room B has everyone near full bank.
        room_a = build_r3_room({"p0": 0, "p1": 15_000, "p2": 30_000})
        room_b = build_r3_room({"p0": 115_000, "p1": 110_000, "p2": 119_000})

        add_or_reconnect_player(room_a, "late", "Newcomer")
        add_or_reconnect_player(room_b, "late", "Newcomer")

        # Immediately serialized before pressing Hold — matches exact stored bank and never leaks secrets.
        view_a = serialize_room_for_client(room_a, "late")["holdTheClock"]["myState"]
        view_b = serialize_room_for_client(room_b, "late")["holdTheClock"]["myState"]
        self.assertEqual(view_a["remainingMs"], expected_r3_writing)
        self.assertEqual(view_b["remainingMs"], expected_r3_writing)
        self.assertFalse(view_a["outOfTime"])
        self.assertEqual(room_a["holdTheClock"]["banks"]["late"], expected_r3_writing)

        # Pressing hold starts from the exact same clock shown before holding.
        ok, err = hold_the_clock.start_hold(room_a, "late", now_ms=t0 + 1000)
        self.assertTrue(ok, err)
        self.assertEqual(room_a["holdTheClock"]["holds"]["late"]["startRemainingMs"], expected_r3_writing)

        # Joining during SCORED after round 3 gets share for remaining 4 rounds (4..7).
        room_scored = build_r3_room({"p0": 5_000, "p1": 12_000, "p2": 1_000}, phase=Phases.SCORED)
        add_or_reconnect_player(room_scored, "late2", "LateAfterScore")
        view_scored = serialize_room_for_client(room_scored, "late2")["holdTheClock"]["myState"]
        self.assertEqual(view_scored["remainingMs"], expected_r3_scored)

    def test_waiting_in_round_2_refunds_all_bids_and_active_holds(self):
        room = new_room(players=3, rounds=3, bank_seconds=60)
        t0 = 1_700_000_000_000
        hold_the_clock.begin_round(room, now_ms=t0)
        # Round 1: p0 bids 4s, p1 bids 2s, p2 sits out.
        hold_the_clock.start_hold(room, "p0", now_ms=t0)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 4000)
        hold_the_clock.start_hold(room, "p1", now_ms=t0)
        hold_the_clock.end_hold(room, "p1", now_ms=t0 + 2000)
        hold_the_clock.score_round(room, now_ms=t0 + 5000)
        room["phase"] = Phases.SCORED

        # Round 2: p0 finishes a 3s bid, p1 is actively holding 2s, then p2 leaves -> pause!
        start_round(room)
        hold_the_clock.begin_round(room, now_ms=t0 + 10_000)
        hold_the_clock.start_hold(room, "p0", now_ms=t0 + 10_000)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 13_000)
        hold_the_clock.start_hold(room, "p1", now_ms=t0 + 10_500)
        self.assertEqual(room["holdTheClock"]["banks"]["p0"], 53_000)

        remove_player(room, "p2")
        update_waiting(room)
        self.assertTrue(room["waitingForPlayers"])
        # Both finished bid (p0) and active hold (p1) are fully refunded to round-2 start banks.
        self.assertEqual(room["holdTheClock"]["banks"]["p0"], 56_000)
        self.assertEqual(room["holdTheClock"]["banks"]["p1"], 58_000)
        self.assertEqual(room["holdTheClock"]["holds"], {})

        # Newcomer p3 joins to resume round 2 (gets 2/3 of 60s = 40s).
        add_or_reconnect_player(room, "p3", "Newcomer")
        update_waiting(room)
        self.assertNotIn("waitingForPlayers", room)
        self.assertEqual((room["phase"], room["round"]), (Phases.WRITING, 2))
        self.assertEqual(room["holdTheClock"]["banks"]["p0"], 56_000)
        self.assertEqual(room["holdTheClock"]["banks"]["p1"], 58_000)
        self.assertEqual(room["holdTheClock"]["banks"]["p3"], 40_000)

        # Complete re-dealt round 2 and round 3, then check final accounting.
        hold_the_clock.begin_round(room, now_ms=t0 + 20_000)
        hold_the_clock.start_hold(room, "p0", now_ms=t0 + 20_000)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 21_500)
        hold_the_clock.start_hold(room, "p3", now_ms=t0 + 20_000)
        hold_the_clock.end_hold(room, "p3", now_ms=t0 + 22_000)
        hold_the_clock.score_round(room, now_ms=t0 + 25_000)
        room["phase"] = Phases.SCORED

        start_round(room)
        hold_the_clock.begin_round(room, now_ms=t0 + 30_000)
        hold_the_clock.start_hold(room, "p1", now_ms=t0 + 30_000)
        hold_the_clock.end_hold(room, "p1", now_ms=t0 + 33_000)
        hold_the_clock.score_round(room, now_ms=t0 + 35_000)
        room["phase"] = Phases.REVEAL
        finalize_round_scores(room)

        breakdown = {row["id"]: row for row in serialize_room_for_client(room, "tv")["holdTheClock"]["finalBreakdown"]}
        self.assertEqual([e["round"] for e in room["holdTheClock"]["roundHistory"]], [1, 2, 3])
        self.assertEqual(breakdown["p0"]["remainingMs"] + breakdown["p0"]["usedMs"], 60_000)
        self.assertEqual(breakdown["p1"]["remainingMs"] + breakdown["p1"]["usedMs"], 60_000)
        self.assertEqual(breakdown["p3"]["remainingMs"] + breakdown["p3"]["usedMs"], 40_000)

    def test_waiting_during_scored_or_reveal_does_not_replay_or_duplicate_round(self):
        room = new_room(players=3, rounds=2, bank_seconds=60)
        t0 = 1_700_000_000_000
        hold_the_clock.begin_round(room, now_ms=t0)
        hold_the_clock.start_hold(room, "p0", now_ms=t0)
        hold_the_clock.end_hold(room, "p0", now_ms=t0 + 3000)
        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.SCORED)
        self.assertEqual(len(room["holdTheClock"]["roundHistory"]), 1)

        # Drop below min players during SCORED after round 1 was scored.
        remove_player(room, "p2")
        update_waiting(room)
        self.assertTrue(room["waitingForPlayers"])
        add_or_reconnect_player(room, "p3", "Newcomer")
        update_waiting(room)
        self.assertNotIn("waitingForPlayers", room)
        # Round 1 stays scored (NOT replayed or refunded).
        self.assertEqual((room["phase"], room["round"]), (Phases.SCORED, 1))
        self.assertEqual(room["holdTheClock"]["banks"]["p0"], 57_000)
        self.assertEqual([e["round"] for e in room["holdTheClock"]["roundHistory"]], [1])

        # Play round 2 -> REVEAL (final round scored).
        start_round(room)
        hold_the_clock.begin_round(room, now_ms=t0 + 10_000)
        hold_the_clock.start_hold(room, "p1", now_ms=t0 + 10_000)
        hold_the_clock.end_hold(room, "p1", now_ms=t0 + 12_000)
        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertEqual([e["round"] for e in room["holdTheClock"]["roundHistory"]], [1, 2])

        # Drop below min players during REVEAL after final round was scored.
        remove_player(room, "p3")
        update_waiting(room)
        self.assertTrue(room["waitingForPlayers"])
        add_or_reconnect_player(room, "p4", "LateFinal")
        update_waiting(room)
        self.assertNotIn("waitingForPlayers", room)
        self.assertEqual((room["phase"], room["round"]), (Phases.REVEAL, 2))
        self.assertEqual([e["round"] for e in room["holdTheClock"]["roundHistory"]], [1, 2])
        self.assertEqual(room["holdTheClock"]["banks"]["p1"], 58_000)
        self.assertEqual(room["holdTheClock"]["banks"]["p4"], 0)
        self.assertTrue(finalize_round_scores(room))
        self.assertEqual(room["phase"], Phases.FINISHED)


class TestHoldTheClockFrontendContract(unittest.TestCase):
    def test_dark_theme_reduced_motion_and_no_tv_clock_leaks(self):
        css = (PUBLIC / "hold-the-clock.css").read_text(encoding="utf-8")
        js = (PUBLIC / "hold-the-clock.js").read_text(encoding="utf-8")
        app_js = (PUBLIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('html[data-theme="dark"]', css)
        self.assertIn("prefers-reduced-motion: reduce", css)
        self.assertIn("touch-action: none", css)
        self.assertIn(".htc-secondary-actions .btn", css)
        self.assertIn(".htc-host-host-player .btn", css)
        self.assertIn("min-height: 44px", css)
        self.assertGreaterEqual(app_js.count("resetHoldTheClockLocalState()"), 3)
        self.assertIn("Hold to Bid", js)
        self.assertIn("Release to Stop", js)
        self.assertIn("End Round", js)
        self.assertIn("Next Round", js)
        self.assertIn("Final Time Breakdown", js)
        self.assertIn("Time bank empty — cheering from the sidelines", js)
        self.assertIn("Saving your clock this round", js)
        self.assertIn("Waiting for host…", js)
        self.assertIn("${timerSec}s window", js)

    def test_quick_tap_release_during_in_flight_start_does_not_resurrect_hold(self):
        import shutil
        import subprocess

        if not shutil.which("node"):
            self.skipTest("node is not installed")
        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const sent = [];
let resolveStart;
const btn = {
  disabled: false,
  textContent: "Hold to Bid",
  classList: { add() {}, remove() {}, toggle() {} },
  setAttribute() {},
};
const ctx = {
  state: {
    room: {
      code: "CLCK", template: "hold-the-clock", phase: "writing", round: 1,
      holdTheClock: { myState: { remainingMs: 60000, isHolding: false, currentBidMs: 0, hasBid: false, outOfTime: false } },
    },
  },
  document: {
    getElementById: (id) => (id === "btn-htc-hold" ? btn : null),
    querySelectorAll: () => [],
  },
  render: () => {},
  sendAction: (payload) => {
    sent.push(payload.type);
    if (payload.type === "htc_hold_start") {
      return new Promise((r) => { resolveStart = r; });
    }
    return Promise.resolve({
      ok: true,
      resolved: false,
      myState: { remainingMs: 59900, isHolding: false, currentBidMs: 100, hasBid: true, outOfTime: false },
    });
  },
  setInterval: () => 1,
  clearInterval: () => {},
  Date, Math, Number, Boolean, String, Array, Object, Promise,
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
(async () => {
  const startPromise = ctx.htcStartHold();
  assert.deepEqual(sent, ["htc_hold_start"]);
  await ctx.htcReleaseHold();
  // End must NOT fire ahead of in-flight start.
  assert.deepEqual(sent, ["htc_hold_start"]);
  assert.equal(btn.disabled, true);
  // Now start settles with isHolding: true — must NOT resurrect hold; must send htc_hold_end.
  resolveStart({
    ok: true,
    myState: { remainingMs: 59950, isHolding: true, currentBidMs: 50, hasBid: true, outOfTime: false },
  });
  await startPromise;
  assert.deepEqual(sent, ["htc_hold_start", "htc_hold_end"]);
  assert.equal(vm.runInContext("htcLocalHolding", ctx), false);
  assert.equal(vm.runInContext("htcStartInFlight", ctx), false);
  assert.equal(vm.runInContext("htcPendingRelease", ctx), false);
  assert.equal(ctx.state.room.holdTheClock.myState.isHolding, false);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            ["node", "-e", harness, str(PUBLIC / "hold-the-clock.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_reconnect_clears_local_hold_and_sitout_space_enter_keeps_button_dom(self):
        import shutil
        import subprocess

        if not shutil.which("node"):
            self.skipTest("node is not installed")
        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class FakeEl {
  constructor(id) {
    this.id = id;
    this.textContent = "";
    this.disabled = false;
    this.listeners = {};
    this.attrs = {};
    this.classes = new Set();
    this.classList = {
      add: (...cs) => cs.forEach((c) => this.classes.add(c)),
      remove: (...cs) => cs.forEach((c) => this.classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (this.classes.has(c)) this.classes.delete(c);
          else this.classes.add(c);
        } else if (force) this.classes.add(c);
        else this.classes.delete(c);
      },
      contains: (c) => this.classes.has(c),
    };
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, evt = {}) {
    const e = { preventDefault() {}, ...evt };
    for (const fn of this.listeners[type] || []) fn(e);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
}

const sent = [];
const elements = {};
let innerHtmlWrites = 0;
let windowKeyup = null;

function buildDom(html = "") {
  for (const id of ["btn-htc-hold", "btn-htc-mode", "btn-htc-sitout", "htc-hold-hint", "htc-bank-readout", "htc-bid-live"]) {
    elements[id] = new FakeEl(id);
  }
  const btnMatch = html.match(/id="btn-htc-hold"([\s\S]*?)>([^<]*)<\/button>/);
  elements["btn-htc-hold"].textContent = btnMatch ? btnMatch[2].trim() : "Hold to Bid";
  elements["btn-htc-hold"].disabled = Boolean(btnMatch && /\bdisabled\b/.test(btnMatch[1]));
  const sitMatch = html.match(/id="btn-htc-sitout"[^>]*>([^<]*)<\/button>/);
  elements["btn-htc-sitout"].textContent = sitMatch ? sitMatch[1].trim() : "Save my clock";
  const modeMatch = html.match(/id="btn-htc-mode"[^>]*>([^<]*)<\/button>/);
  elements["btn-htc-mode"].textContent = modeMatch ? modeMatch[1].trim() : "Use tap-to-hold";
  const hintMatch = html.match(/id="htc-hold-hint"[^>]*>([^<]*)<\/p>/);
  elements["htc-hold-hint"].textContent = hintMatch ? hintMatch[1].trim() : "";
  const bankMatch = html.match(/id="htc-bank-readout"[^>]*>([^<]*)<\/div>/);
  elements["htc-bank-readout"].textContent = bankMatch ? bankMatch[1].trim() : "1:00 left";
}

const flush = () => new Promise((r) => setTimeout(r, 0));

const root = {
  _html: "",
  set innerHTML(val) {
    this._html = val;
    innerHtmlWrites += 1;
    buildDom(val);
  },
  get innerHTML() { return this._html; },
  querySelector: (sel) => (sel === ".htc-stage" && innerHtmlWrites > 0 ? {} : null),
};

let resolveStart = null;
const ctx = {
  state: {
    room: {
      code: "CLCK", template: "hold-the-clock", phase: "writing", round: 2, isHost: false, players: [{ id: "p0", name: "Maya", score: 0 }],
      holdTheClock: {
        totalRounds: 7, timeBankSeconds: 60, roundStartedAt: 1000,
        myState: { remainingMs: 60000, isHolding: false, currentBidMs: 0, hasBid: false, outOfTime: false },
      },
    },
  },
  getMe: () => ({ id: "p0", name: "Maya", score: 0 }),
  esc: (s) => String(s),
  initials: (s) => String(s).slice(0, 2),
  renderTimerMarkup: () => "",
  renderLeaderboard: () => "",
  render: () => ctx.mountHoldTheClock(root, ctx.state.room),
  window: {
    addEventListener: (type, fn) => { if (type === "keyup") windowKeyup = fn; },
  },
  document: {
    getElementById: (id) => elements[id] || null,
    querySelectorAll: () => [],
  },
  sendAction: (payload) => {
    sent.push(payload.type);
    if (payload.type === "htc_hold_start") {
      return new Promise((r) => { resolveStart = r; });
    }
    return Promise.resolve({
      ok: true,
      resolved: false,
      myState: { remainingMs: 58000, isHolding: false, currentBidMs: 2000, hasBid: true, outOfTime: false },
    });
  },
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout,
  Date, Math, Number, Boolean, String, Array, Object, Promise, Set,
};

vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);

(async () => {
  // 1. Mount and tap "Save my clock" — button DOM node stays intact.
  ctx.mountHoldTheClock(root, ctx.state.room);
  assert.equal(innerHtmlWrites, 1);
  const btnBefore = elements["btn-htc-hold"];
  elements["btn-htc-sitout"].dispatch("click");
  assert.equal(elements["htc-hold-hint"].textContent, "Saving your clock this round");
  assert.equal(elements["btn-htc-sitout"].textContent, "I might bid");
  assert.equal(elements["btn-htc-hold"], btnBefore);
  assert.equal(innerHtmlWrites, 1);

  // 2. Press & hold Space after "Save my clock": clears sit-out, SSE update keeps exact same <button>.
  btnBefore.dispatch("keydown", { key: " " });
  assert.equal(vm.runInContext("htcLocalHolding", ctx), true);
  assert.equal(elements["btn-htc-sitout"].textContent, "Save my clock");
  // Unrelated SSE while start is still in flight must NOT clear htcLocalHolding.
  ctx.mountHoldTheClock(root, ctx.state.room);
  assert.equal(vm.runInContext("htcLocalHolding", ctx), true);
  assert.equal(elements["btn-htc-hold"], btnBefore);

  resolveStart({
    ok: true,
    myState: { remainingMs: 59900, isHolding: true, currentBidMs: 100, hasBid: true, outOfTime: false },
  });
  await flush();
  ctx.mountHoldTheClock(root, ctx.state.room);
  assert.equal(elements["btn-htc-hold"], btnBefore);
  assert.equal(innerHtmlWrites, 1);

  // 3. Release Space on the preserved button -> sends htc_hold_end and locks in.
  btnBefore.dispatch("keyup", { key: " " });
  await flush();
  assert.deepEqual(sent, ["htc_hold_start", "htc_hold_end"]);
  assert.equal(vm.runInContext("htcLocalHolding", ctx), false);
  assert.equal(elements["btn-htc-hold"].textContent, "Bid locked in");
  assert.equal(elements["btn-htc-hold"].disabled, true);

  // 4. Reconnect after server stopped an active hold: clears local holding immediately.
  sent.length = 0;
  ctx.state.room.round = 3;
  ctx.state.room.holdTheClock.roundStartedAt = 2000;
  ctx.state.room.holdTheClock.myState = { remainingMs: 50000, isHolding: false, currentBidMs: 0, hasBid: false, outOfTime: false };
  ctx.mountHoldTheClock(root, ctx.state.room);
  const btnR3 = elements["btn-htc-hold"];
  btnR3.dispatch("keydown", { key: "Enter" });
  resolveStart({
    ok: true,
    myState: { remainingMs: 49900, isHolding: true, currentBidMs: 100, hasBid: true, outOfTime: false },
  });
  await flush();
  assert.equal(vm.runInContext("htcLocalHolding", ctx), true);
  // Server ended hold during disconnect -> sends isHolding: false, hasBid: true.
  ctx.state.room.holdTheClock.myState = { remainingMs: 46500, isHolding: false, currentBidMs: 3500, hasBid: true, outOfTime: false };
  ctx.mountHoldTheClock(root, ctx.state.room);
  assert.equal(vm.runInContext("htcLocalHolding", ctx), false);
  assert.equal(elements["btn-htc-hold"].textContent, "Bid locked in");
  assert.equal(elements["btn-htc-hold"].disabled, true);
  assert.equal(elements["htc-bank-readout"].textContent, "0:47 left");

  // 5. Window keyup fallback releases Enter even if button missed keyup.
  sent.length = 0;
  ctx.state.room.round = 4;
  ctx.state.room.holdTheClock.roundStartedAt = 3000;
  ctx.state.room.holdTheClock.myState = { remainingMs: 46500, isHolding: false, currentBidMs: 0, hasBid: false, outOfTime: false };
  ctx.mountHoldTheClock(root, ctx.state.room);
  elements["btn-htc-hold"].dispatch("keydown", { key: "Enter" });
  resolveStart({
    ok: true,
    myState: { remainingMs: 46400, isHolding: true, currentBidMs: 100, hasBid: true, outOfTime: false },
  });
  await flush();
  assert.equal(typeof windowKeyup, "function");
  windowKeyup({ key: "Enter", preventDefault() {} });
  await flush();
  assert.deepEqual(sent, ["htc_hold_start", "htc_hold_end"]);

  // 6. Re-dealt same round (roundStartedAt changes) clears local holding and sit-out.
  ctx.state.room.round = 5;
  ctx.state.room.holdTheClock.roundStartedAt = 4000;
  ctx.state.room.holdTheClock.myState = { remainingMs: 44000, isHolding: false, currentBidMs: 0, hasBid: false, outOfTime: false };
  ctx.mountHoldTheClock(root, ctx.state.room);
  elements["btn-htc-sitout"].dispatch("click");
  assert.equal(elements["btn-htc-sitout"].textContent, "I might bid");
  ctx.state.room.holdTheClock.roundStartedAt = 5000;
  ctx.mountHoldTheClock(root, ctx.state.room);
  assert.equal(elements["btn-htc-sitout"].textContent, "Save my clock");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            ["node", "-e", harness, str(PUBLIC / "hold-the-clock.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
