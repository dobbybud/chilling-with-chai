"""Unit and HTTP integration tests for Imposter Word (Issue #29 rework)."""

import json
import tempfile
import unittest
from pathlib import Path

from server.app import handle_action, rooms, state_lock
from server.game_logic import (
    Phases,
    add_or_reconnect_player,
    create_room,
    enter_reveal,
    finalize_round_scores,
    imposter_advance_speaker,
    imposter_cast_vote,
    imposter_last_chance_guess,
    imposter_skip_guess,
    imposter_start_voting,
    imposter_submit_clue,
    imposter_update_settings,
    imposter_validate_start,
    reset_game,
    serialize_room_for_client,
    start_round,
)
from server.imposter_bank import (
    IMPOSTER_PACKS,
    get_all_imposter_words,
    get_imposter_packs,
    get_words_for_pack,
)
from server.store import ArcadeStore


class TestImposterBank(unittest.TestCase):
    def test_word_bank_has_at_least_250_unique_words_across_6_packs(self):
        self.assertGreaterEqual(len(IMPOSTER_PACKS), 6)
        all_words = get_all_imposter_words()
        self.assertGreaterEqual(len(all_words), 250)
        normalized = [w["word"].strip().lower() for w in all_words]
        self.assertEqual(len(normalized), len(set(normalized)), "Duplicate words found in IMPOSTER_PACKS")
        packs = get_imposter_packs()
        pack_ids = {p["id"] for p in packs}
        self.assertTrue({"mix", "everyday", "food", "movies", "animals", "holiday", "desi"}.issubset(pack_ids))
        for p in IMPOSTER_PACKS:
            pack_words = get_words_for_pack(p["id"])
            self.assertEqual(len(pack_words), len(p["words"]))
            self.assertGreaterEqual(len(pack_words), 40)


class TestImposterStoreRegistration(unittest.TestCase):
    def test_imposter_word_is_published_without_pass_and_play(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "arcade.json"
            store = ArcadeStore(p)
            game = store.get_game("imposter-word")
            self.assertIsNotNone(game)
            self.assertTrue(game["published"])
            self.assertEqual(game["live"]["template"], "imposter")
            self.assertEqual(game["live"]["minPlayers"], 3)
            self.assertEqual(game["live"]["maxPlayers"], 40)
            self.assertGreaterEqual(len(game["live"]["content"]["words"]), 250)
            settings = game["live"]["settings"]
            self.assertNotIn("passAndPlay", settings)
            self.assertGreaterEqual(settings["votingTimerSeconds"], 30)

            # Simulate legacy persisted arcade.json with passAndPlay and votingTimerSeconds < 30
            raw = json.loads(p.read_text(encoding="utf-8"))
            for g in raw["games"]:
                if g["id"] == "imposter-word":
                    g["live"]["settings"]["passAndPlay"] = True
                    g["live"]["settings"]["votingTimerSeconds"] = 10
                    g["draft"]["settings"]["passAndPlay"] = True
                    g["draft"]["settings"]["votingTimerSeconds"] = 10
            p.write_text(json.dumps(raw), encoding="utf-8")

            reloaded = ArcadeStore(p)
            rs = reloaded.get_game("imposter-word")["live"]["settings"]
            self.assertNotIn("passAndPlay", rs)
            self.assertGreaterEqual(rs["votingTimerSeconds"], 30)


class TestImposterGameLogicAndPrivacy(unittest.TestCase):
    def _make_room(self, player_count: int = 4, **setting_overrides):
        cfg = {
            "id": "imposter-word",
            "title": "Imposter Word",
            "icon": "🤫",
            "template": "imposter",
            "theme": "coral",
            "maxPlayers": 40,
            "settings": {
                "targetScore": 10,
                "timerSeconds": 120,
                "votingTimerSeconds": 45,
                "imposterPack": "food",
                "imposterCount": 1,
                "imposterHint": True,
                **setting_overrides,
            },
        }
        room = create_room("IMP1", "host-tv", cfg)
        for i in range(player_count):
            add_or_reconnect_player(room, f"p{i+1}", f"Player {i+1}")
        return room

    def test_requires_at_least_3_players_to_start(self):
        room = self._make_room(player_count=2)
        ok, err = imposter_validate_start(room)
        self.assertFalse(ok)
        self.assertIn("3 players", err)

        add_or_reconnect_player(room, "p3", "Player 3")
        ok2, _ = imposter_validate_start(room)
        self.assertTrue(ok2)

    def test_strict_viewer_scoped_privacy_for_tv_crew_and_imposter(self):
        room = self._make_room(player_count=5, imposterCount=2, imposterHint=True)
        start_round(room)
        imp = room["imposter"]
        self.assertEqual(len(imp["imposterIds"]), 2)
        secret = imp["secretWord"]
        self.assertTrue(secret)

        # TV / Non-playing Host NEVER sees secretWord, categoryName, or imposterIds
        tv_view = serialize_room_for_client(room, "host-tv")["imposter"]
        self.assertEqual(tv_view["viewerRole"], "spectator")
        self.assertEqual(tv_view["secretWord"], "")
        self.assertEqual(tv_view["categoryName"], "")
        self.assertEqual(tv_view["imposterIds"], [])
        self.assertNotIn("passAndPlay", tv_view)
        self.assertNotIn("passCard", tv_view)

        # Imposter NEVER sees secretWord or imposterIds, but DOES see category hint when enabled
        imp_id = imp["imposterIds"][0]
        imp_view = serialize_room_for_client(room, imp_id)["imposter"]
        self.assertEqual(imp_view["viewerRole"], "imposter")
        self.assertEqual(imp_view["secretWord"], "")
        self.assertEqual(imp_view["categoryName"], "Food & Treats")
        self.assertEqual(imp_view["imposterIds"], [])

        # Crewmate sees secretWord + category, NEVER imposterIds
        crew_id = next(p["id"] for p in room["players"] if p["id"] not in imp["imposterIds"])
        crew_view = serialize_room_for_client(room, crew_id)["imposter"]
        self.assertEqual(crew_view["viewerRole"], "crew")
        self.assertEqual(crew_view["secretWord"], secret)
        self.assertEqual(crew_view["categoryName"], "Food & Treats")
        self.assertEqual(crew_view["imposterIds"], [])

        # Category hint OFF hides categoryName from imposter
        room_no_hint = self._make_room(player_count=4, imposterCount=1, imposterHint=False)
        start_round(room_no_hint)
        imp_id2 = room_no_hint["imposter"]["imposterIds"][0]
        imp_view2 = serialize_room_for_client(room_no_hint, imp_id2)["imposter"]
        self.assertEqual(imp_view2["secretWord"], "")
        self.assertEqual(imp_view2["categoryName"], "")

    def test_clue_submission_automatically_advances_turn_and_skips_clued_players(self):
        room = self._make_room(player_count=4)
        start_round(room)
        order = room["imposter"]["speakingOrder"]
        self.assertEqual(room["imposter"]["speakerIndex"], 0)

        # Out-of-turn clue from player at index 1 records clue without jumping active speaker from 0
        self.assertTrue(imposter_submit_clue(room, order[1], "crunchy snack"))
        self.assertEqual(room["imposter"]["clues"][order[1]], "crunchy")
        self.assertEqual(room["imposter"]["speakerIndex"], 0)

        # Active speaker (index 0) posts clue -> automatically skips index 1 (already clued) and moves to index 2!
        self.assertTrue(imposter_submit_clue(room, order[0], "spicy hot"))
        self.assertEqual(room["imposter"]["clues"][order[0]], "spicy")
        self.assertEqual(room["imposter"]["speakerIndex"], 2)

        # Active speaker (index 2) posts clue -> moves to index 3
        self.assertTrue(imposter_submit_clue(room, order[2], "warm"))
        self.assertEqual(room["imposter"]["speakerIndex"], 3)

        # Active speaker (index 3) posts clue -> wraps cleanly to index 0
        self.assertTrue(imposter_submit_clue(room, order[3], "fresh"))
        self.assertEqual(room["imposter"]["speakerIndex"], 0)

    def test_voting_timer_configurable_min_30s_and_expiry_tallies_votes(self):
        room = self._make_room(player_count=4, timerSeconds=60, votingTimerSeconds=45)
        self.assertFalse(imposter_update_settings(room, voting_timer_seconds=29))
        self.assertFalse(imposter_update_settings(room, voting_timer_seconds=0))
        self.assertEqual(room["settings"]["votingTimerSeconds"], 45)
        self.assertTrue(imposter_update_settings(room, voting_timer_seconds=90))
        self.assertEqual(room["settings"]["votingTimerSeconds"], 90)

        start_round(room)
        self.assertEqual(room["phase"], Phases.WRITING)
        self.assertIsNotNone(room["roundEndsAt"])

        # Discussion timer expiry transitions to voting WITH the 90s voting timer!
        enter_reveal(room)
        self.assertEqual(room["phase"], Phases.VOTING)
        self.assertEqual(room["imposter"]["subPhase"], "voting")
        self.assertIsNotNone(room["roundEndsAt"])

        # Partial votes (2 of 4) before timer expiry
        imp_id = room["imposter"]["imposterIds"][0]
        crew_ids = [p["id"] for p in room["players"] if p["id"] != imp_id]
        self.assertTrue(imposter_cast_vote(room, crew_ids[0], imp_id))
        self.assertTrue(imposter_cast_vote(room, crew_ids[1], imp_id))
        # Votes remain private during voting
        tv_view = serialize_room_for_client(room, "host-tv")["imposter"]
        self.assertEqual(tv_view["votes"], {})
        self.assertEqual(tv_view["voteCounts"], {})
        self.assertEqual(tv_view["votedCount"], 2)

        # Simulate background_ticker firing finalize_round_scores on voting timer expiry
        self.assertTrue(finalize_round_scores(room))
        self.assertEqual(room["imposter"]["subPhase"], "last_chance")
        self.assertEqual(room["imposter"]["caughtImposterId"], imp_id)
        self.assertIsNone(room["roundEndsAt"])

        # Skip guess -> crew wins
        self.assertTrue(imposter_skip_guess(room, "host-tv"))
        self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertEqual(room["imposter"]["winnerSide"], "crew")

    def test_clues_voting_last_chance_steal_and_crew_win(self):
        room = self._make_room(player_count=4, imposterCount=1)
        start_round(room)
        imp = room["imposter"]
        imp_id = imp["imposterIds"][0]
        crew_ids = [p["id"] for p in room["players"] if p["id"] != imp_id]
        secret = imp["secretWord"]

        # Host-only advance speaker
        self.assertFalse(imposter_advance_speaker(room, crew_ids[0]))
        self.assertTrue(imposter_advance_speaker(room, "host-tv"))

        # Enter voting
        self.assertTrue(imposter_start_voting(room, "host-tv"))
        self.assertEqual(room["phase"], Phases.VOTING)
        self.assertIsNotNone(room["roundEndsAt"])

        # Self-vote rejected
        self.assertFalse(imposter_cast_vote(room, crew_ids[0], crew_ids[0]))

        # All crew vote for imposter; imposter votes for crew_ids[0]
        for cid in crew_ids:
            self.assertTrue(imposter_cast_vote(room, cid, imp_id))
        self.assertTrue(imposter_cast_vote(room, imp_id, crew_ids[0]))

        self.assertEqual(room["imposter"]["subPhase"], "last_chance")
        self.assertEqual(serialize_room_for_client(room, imp_id)["imposter"]["secretWord"], "")
        self.assertEqual(serialize_room_for_client(room, "host-tv")["imposter"]["secretWord"], "")

        # Crewmate and non-playing host cannot submit last-chance guess
        self.assertFalse(imposter_last_chance_guess(room, crew_ids[0], secret))
        self.assertFalse(imposter_last_chance_guess(room, "host-tv", secret))

        # Imposter guesses secret word correctly (case-insensitive) -> steals the win!
        self.assertTrue(imposter_last_chance_guess(room, imp_id, secret.upper()))
        self.assertEqual(room["phase"], Phases.REVEAL)
        self.assertEqual(room["imposter"]["winnerSide"], "imposter")
        self.assertEqual(room["imposter"]["winReason"], "imposter_stole_win")
        imp_player = next(p for p in room["players"] if p["id"] == imp_id)
        self.assertEqual(imp_player["score"], 4)

        tv_after = serialize_room_for_client(room, "host-tv")["imposter"]
        self.assertEqual(tv_after["secretWord"], secret)
        self.assertEqual(tv_after["imposterIds"], [imp_id])

        # Reset returns cleanly to lobby
        reset_game(room)
        self.assertEqual(room["phase"], Phases.LOBBY)
        self.assertIsNone(room["imposter"])

    def test_handle_action_rejects_pass_and_play_and_short_voting_timer(self):
        status, created = handle_action({"type": "create_room", "gameId": "imposter-word", "clientId": "host-1"})
        self.assertEqual(status, 200)
        code = created["room"]["code"]
        try:
            # Voting timer below 30s rejected
            st_short, _ = handle_action({"type": "imp_update_settings", "code": code, "clientId": "host-1", "votingTimerSeconds": 20})
            self.assertEqual(st_short, 400)

            # Valid voting timer accepted
            st_ok, updated = handle_action({"type": "imp_update_settings", "code": code, "clientId": "host-1", "pack": "desi", "votingTimerSeconds": 60})
            self.assertEqual(st_ok, 200)
            self.assertEqual(updated["room"]["settings"]["votingTimerSeconds"], 60)

            # Legacy 1-phone Pass-and-Play actions are not supported
            for legacy_action in ("imp_add_local_player", "imp_pass_peek", "imp_pass_next", "imp_pass_vote", "imp_group_accuse"):
                st_legacy, _ = handle_action({"type": legacy_action, "code": code, "clientId": "host-1", "name": "Local"})
                self.assertEqual(st_legacy, 400, f"{legacy_action} should not be supported")

            for idx in range(3):
                s, _ = handle_action({"type": "join_room", "code": code, "clientId": f"u{idx}", "name": f"Player {idx}"})
                self.assertEqual(s, 200)
            st_start, _ = handle_action({"type": "start_game", "code": code, "clientId": "host-1"})
            self.assertEqual(st_start, 200)
            with state_lock:
                room = rooms[code]
                tv = serialize_room_for_client(room, "host-1")["imposter"]
                self.assertEqual(tv["secretWord"], "")
                self.assertEqual(tv["imposterIds"], [])
        finally:
            with state_lock:
                rooms.pop(code, None)


if __name__ == "__main__":
    unittest.main()
