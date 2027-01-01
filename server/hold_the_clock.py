"""Rules and viewer-scoped privacy for Hold the Clock (template `hold-the-clock`).

Every player starts the match with the same secret time bank (default 2:00 / 120 seconds).
Each round opens a blind bidding window (default 45 seconds) during WRITING. Players press
and hold to bid from their personal bank, or sit out to save time.

Privacy contract:
- During `holding` (WRITING) and `reveal` (SCORED/REVEAL), a player's `remainingMs`,
  `isHolding`, and `currentBidMs` are sent ONLY to that player (`viewer_id == player.id`).
  All other players and the TV receive `remainingMs: None`, `isHolding: False`, `currentBidMs: 0`.
- Neither round-bid history nor the winning bid duration leaves the server before FINISHED.
- Full time-bank and round-bid history is revealed only in FINISHED.
"""

import time
from typing import Dict, List, Optional, Tuple

TEMPLATE = "hold-the-clock"
DEFAULT_ROUNDS = 7
ROUND_CHOICES = (5, 7, 9)
DEFAULT_TIME_BANK_SECONDS = 120
TIME_BANK_CHOICES = (60, 90, 120, 180)
DEFAULT_TIMER_SECONDS = 45
TIMER_CHOICES = (30, 45, 60)
ENTRY_WINDOW_MS = 5000
TIE_TOLERANCE_MS = 100


def _now_ms() -> int:
    return int(time.time() * 1000)


def is_hold_the_clock(room: Dict) -> bool:
    return room.get("template") == TEMPLATE


def total_rounds(room: Dict) -> int:
    raw = (room.get("settings") or {}).get("roundCount")
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_ROUNDS
    except (TypeError, ValueError):
        return DEFAULT_ROUNDS


def time_bank_seconds(room: Dict) -> int:
    raw = (room.get("settings") or {}).get("timeBankSeconds")
    try:
        val = int(raw)
        return val if val > 0 else DEFAULT_TIME_BANK_SECONDS
    except (TypeError, ValueError):
        return DEFAULT_TIME_BANK_SECONDS


def time_bank_ms(room: Dict) -> int:
    return time_bank_seconds(room) * 1000


def is_last_round(room: Dict) -> bool:
    return int(room.get("round") or 0) >= total_rounds(room)


def newcomer_bank_ms(room: Dict) -> int:
    """Compute a newcomer's starting bank solely from public round/settings parameters."""
    starting_ms = time_bank_ms(room)
    phase = room.get("phase")
    if phase == "lobby":
        return starting_ms
    if phase == "finished":
        return 0
    total = total_rounds(room)
    round_num = max(0, int(room.get("round") or 0))
    if round_num <= 1 and phase == "writing":
        return starting_ms
    # During writing the current round is still playable; after scoring it has already passed.
    if phase == "writing":
        remaining_rounds = max(1, min(total, total - round_num + 1))
    else:
        remaining_rounds = max(0, min(total, total - round_num))
    return (starting_ms * remaining_rounds) // total


def new_state(room: Dict) -> Dict:
    starting_ms = time_bank_ms(room)
    banks = {p["id"]: starting_ms for p in room.get("players", [])}
    return {
        "roundStartedAt": None,
        "entryWindowEndsAt": None,
        "totalRounds": total_rounds(room),
        "timeBankSeconds": time_bank_seconds(room),
        "banks": banks,
        "roundStartBanks": dict(banks),
        "holds": {},
        "lastResult": None,
        "roundHistory": [],
    }


def _ensure_state(room: Dict) -> Dict:
    state = room.get("holdTheClock")
    if not isinstance(state, dict):
        state = new_state(room)
        room["holdTheClock"] = state
    state.setdefault("banks", {})
    state.setdefault("roundStartBanks", {})
    state.setdefault("holds", {})
    state.setdefault("roundHistory", [])
    return state


def ensure_player_bank(room: Dict, player_id: str) -> int:
    """Return a player's bank, initializing newcomers from public round parameters only."""
    state = _ensure_state(room)
    banks = state["banks"]
    if player_id in banks:
        return max(0, int(banks[player_id]))
    initial = newcomer_bank_ms(room)
    banks[player_id] = initial
    if room.get("phase") == "writing" and player_id not in state["roundStartBanks"]:
        state["roundStartBanks"][player_id] = initial
    return initial


def is_round_scored(room: Dict) -> bool:
    """Return True if the current round already has a scored entry in roundHistory."""
    state = room.get("holdTheClock")
    if not isinstance(state, dict):
        return False
    round_num = int(room.get("round") or 0)
    return any(int(entry.get("round") or 0) == round_num for entry in (state.get("roundHistory") or []))


def begin_round(room: Dict, now_ms: Optional[int] = None) -> None:
    now = _now_ms() if now_ms is None else int(now_ms)
    state = _ensure_state(room)
    if int(room.get("round") or 0) <= 1 and not state["roundHistory"]:
        starting_ms = time_bank_ms(room)
        state["banks"] = {p["id"]: starting_ms for p in room.get("players", [])}
        state["timeBankSeconds"] = time_bank_seconds(room)
        state["totalRounds"] = total_rounds(room)
    else:
        for p in room.get("players", []):
            ensure_player_bank(room, p["id"])
    state["roundStartBanks"] = {pid: max(0, int(val)) for pid, val in state["banks"].items()}
    state["roundStartedAt"] = now
    state["entryWindowEndsAt"] = now + ENTRY_WINDOW_MS
    state["holds"] = {}
    state["lastResult"] = None
    for p in room.get("players", []):
        p["answer"] = ""
        p["vote"] = ""
        p["locked"] = False
        p["lastDelta"] = 0
        p["answeredAtMs"] = 0
        pid = p["id"]
        bank = max(0, int(state["banks"].get(pid, time_bank_ms(room))))
        state["banks"][pid] = bank
        state["holds"][pid] = {
            "startedAt": None,
            "endedAt": None,
            "bidMs": 0,
            "active": False,
            "hasBid": False,
            "startRemainingMs": bank,
        }


def _finalize_hold_record(state: Dict, pid: str, hold: Dict, now: int) -> int:
    """Stop an active hold record at `now`, capping bid at the player's bank."""
    start_remaining = max(0, int(hold.get("startRemainingMs", state["banks"].get(pid, 0))))
    started_at = hold.get("startedAt")
    if started_at is None:
        hold["active"] = False
        return max(0, int(hold.get("bidMs", 0)))
    raw_elapsed = max(0, now - int(started_at))
    bid_ms = min(start_remaining, raw_elapsed)
    hold["active"] = False
    hold["bidMs"] = bid_ms
    hold["endedAt"] = int(started_at) + bid_ms
    state["banks"][pid] = max(0, start_remaining - bid_ms)
    return bid_ms


def cap_expired_holds(room: Dict, now_ms: Optional[int] = None) -> List[str]:
    """Stop any active hold whose elapsed time has reached or passed the player's bank."""
    if not is_hold_the_clock(room) or room.get("phase") != "writing":
        return []
    now = _now_ms() if now_ms is None else int(now_ms)
    state = _ensure_state(room)
    capped: List[str] = []
    for pid, hold in list(state["holds"].items()):
        if not hold.get("active") or hold.get("startedAt") is None:
            continue
        start_remaining = max(0, int(hold.get("startRemainingMs", state["banks"].get(pid, 0))))
        if now - int(hold["startedAt"]) >= start_remaining:
            _finalize_hold_record(state, pid, hold, now)
            capped.append(pid)
    return capped


def start_hold(room: Dict, player_id: str, now_ms: Optional[int] = None) -> Tuple[bool, str]:
    """Begin a player's secret hold for this round. Returns (ok, error_or_reason)."""
    if not is_hold_the_clock(room) or room.get("phase") != "writing":
        return False, "Bidding is not open right now."
    player = next((p for p in room.get("players", []) if p["id"] == player_id), None)
    if not player:
        return False, "Join the game to bid."
    now = _now_ms() if now_ms is None else int(now_ms)
    ends_at = room.get("roundEndsAt")
    if ends_at and now >= int(ends_at):
        return False, "round_expired"
    state = _ensure_state(room)
    bank = ensure_player_bank(room, player_id)
    hold = state["holds"].setdefault(
        player_id,
        {
            "startedAt": None,
            "endedAt": None,
            "bidMs": 0,
            "active": False,
            "hasBid": False,
            "startRemainingMs": bank,
        },
    )
    if hold.get("active"):
        return True, ""
    if hold.get("hasBid"):
        return False, "You already placed your bid this round."
    if bank <= 0:
        return False, "Time bank empty — cheering from the sidelines."
    hold["startedAt"] = now
    hold["endedAt"] = None
    hold["bidMs"] = 0
    hold["active"] = True
    hold["hasBid"] = True
    hold["startRemainingMs"] = bank
    room["updatedAt"] = now
    return True, ""


def end_hold(room: Dict, player_id: str, now_ms: Optional[int] = None) -> Tuple[bool, int]:
    """Stop a player's active hold at server time. Returns (stopped_active_hold, bid_ms)."""
    if not is_hold_the_clock(room) or room.get("phase") != "writing":
        return False, 0
    state = _ensure_state(room)
    hold = state["holds"].get(player_id)
    if not hold:
        return False, 0
    now = _now_ms() if now_ms is None else int(now_ms)
    if not hold.get("active"):
        return False, max(0, int(hold.get("bidMs", 0)))
    bid_ms = _finalize_hold_record(state, player_id, hold, now)
    room["updatedAt"] = now
    return True, bid_ms


def stop_active_hold(room: Dict, player_id: str, now_ms: Optional[int] = None) -> bool:
    """Safely stop an active hold on disconnect/reconnect, preserving remaining bank."""
    stopped, _ = end_hold(room, player_id, now_ms=now_ms)
    return stopped


def abort_round(room: Dict) -> bool:
    """Refund all bids and active holds in an interrupted writing round before it is dealt again."""
    if not is_hold_the_clock(room) or room.get("phase") != "writing":
        return False
    state = _ensure_state(room)
    changed = False
    start_banks = state.get("roundStartBanks") or {}
    for pid, val in start_banks.items():
        restored = max(0, int(val))
        if state["banks"].get(pid) != restored:
            state["banks"][pid] = restored
            changed = True
    for pid, hold in list(state["holds"].items()):
        if pid not in start_banks and "startRemainingMs" in hold:
            restored = max(0, int(hold["startRemainingMs"]))
            if state["banks"].get(pid) != restored:
                state["banks"][pid] = restored
                changed = True
    if state["holds"]:
        state["holds"] = {}
        changed = True
    if changed:
        room["updatedAt"] = _now_ms()
    return changed


def should_auto_resolve(room: Dict, now_ms: Optional[int] = None) -> bool:
    """Resolve once the 5s entry window passed, someone bid, and all holders released."""
    if not is_hold_the_clock(room) or room.get("phase") != "writing" or room.get("waitingForPlayers"):
        return False
    now = _now_ms() if now_ms is None else int(now_ms)
    state = _ensure_state(room)
    entry_ends = state.get("entryWindowEndsAt")
    if entry_ends is not None and now < int(entry_ends):
        return False
    present_ids = {p["id"] for p in room.get("players", [])}
    holds = [h for pid, h in state["holds"].items() if pid in present_ids]
    if not holds:
        return False
    has_any_bid = any(h.get("hasBid") for h in holds)
    any_active = any(h.get("active") for h in holds)
    return has_any_bid and not any_active


def score_round(room: Dict, now_ms: Optional[int] = None) -> Dict:
    """Finalize every player's hold, deduct exact bid time, and award +1 to longest (>0ms)."""
    now = _now_ms() if now_ms is None else int(now_ms)
    state = _ensure_state(room)
    bids: Dict[str, int] = {}
    for p in room.get("players", []):
        pid = p["id"]
        bank = ensure_player_bank(room, pid)
        hold = state["holds"].get(pid)
        if hold and hold.get("active"):
            bid_ms = _finalize_hold_record(state, pid, hold, now)
        elif hold:
            bid_ms = min(max(0, int(hold.get("startRemainingMs", bank))), max(0, int(hold.get("bidMs", 0))))
        else:
            bid_ms = 0
        bids[pid] = max(0, int(bid_ms))
        p["lastDelta"] = 0
        p["locked"] = False
        p["answer"] = ""

    max_bid = max(bids.values(), default=0)
    if max_bid <= 0:
        winner_ids: List[str] = []
    else:
        winner_ids = [
            p["id"]
            for p in room.get("players", [])
            if bids.get(p["id"], 0) > 0 and max_bid - bids.get(p["id"], 0) <= TIE_TOLERANCE_MS
        ]

    for p in room.get("players", []):
        if p["id"] in winner_ids:
            p["score"] += 1
            p["lastDelta"] = 1

    round_num = int(room.get("round") or 0)
    state["roundHistory"].append(
        {
            "round": round_num,
            "winnerIds": list(winner_ids),
            "bids": dict(bids),
        }
    )
    winners_out = [
        {"id": p["id"], "name": p["name"], "color": p["color"]}
        for p in room.get("players", [])
        if p["id"] in winner_ids
    ]
    result = {
        "round": round_num,
        "winnerIds": list(winner_ids),
        "winners": winners_out,
        "noBids": len(winner_ids) == 0,
    }
    state["lastResult"] = result
    return result


def forget_player(room: Dict, player_id: str) -> None:
    state = room.get("holdTheClock")
    if not isinstance(state, dict):
        return
    holds = state.get("holds")
    if isinstance(holds, dict):
        holds.pop(player_id, None)
    last = state.get("lastResult")
    if isinstance(last, dict):
        last["winnerIds"] = [pid for pid in last.get("winnerIds", []) if pid != player_id]
        last["winners"] = [w for w in last.get("winners", []) if w.get("id") != player_id]


def pick_winners(room: Dict) -> List[Dict]:
    highest = max((p["score"] for p in room.get("players", [])), default=0)
    if highest <= 0:
        return []
    return [
        {"id": p["id"], "name": p["name"], "color": p["color"], "score": p["score"]}
        for p in room.get("players", [])
        if p["score"] == highest
    ]


def _live_player_values(room: Dict, state: Dict, pid: str, writing: bool, now: int) -> Tuple[int, bool, int, bool]:
    """Return (remaining_ms, is_holding, current_bid_ms, has_bid) for one player."""
    if pid in state["banks"]:
        bank = max(0, int(state["banks"][pid]))
    else:
        bank = newcomer_bank_ms(room)
    hold = state["holds"].get(pid) or {}
    if writing and hold.get("active") and hold.get("startedAt") is not None:
        start_remaining = max(0, int(hold.get("startRemainingMs", bank)))
        elapsed = max(0, now - int(hold["startedAt"]))
        bid_ms = min(start_remaining, elapsed)
        rem_ms = max(0, start_remaining - bid_ms)
        still_holding = rem_ms > 0
        return rem_ms, still_holding, bid_ms, True
    if hold.get("hasBid"):
        return bank, False, max(0, int(hold.get("bidMs", 0))), True
    return bank, False, 0, False


def serialize_my_state(room: Dict, viewer_id: str, now_ms: Optional[int] = None) -> Dict:
    now = _now_ms() if now_ms is None else int(now_ms)
    state = room.get("holdTheClock") if isinstance(room.get("holdTheClock"), dict) else new_state(room)
    writing = room.get("phase") == "writing"
    is_player = any(p["id"] == viewer_id for p in room.get("players", []))
    if not is_player:
        return {
            "remainingMs": None,
            "isHolding": False,
            "currentBidMs": 0,
            "hasBid": False,
            "outOfTime": False,
            "wonLastRound": False,
        }
    rem_ms, is_holding, bid_ms, has_bid = _live_player_values(room, state, viewer_id, writing, now)
    last = state.get("lastResult")
    won_last = bool(not writing and isinstance(last, dict) and viewer_id in (last.get("winnerIds") or []))
    return {
        "remainingMs": rem_ms,
        "isHolding": is_holding,
        "currentBidMs": bid_ms,
        "hasBid": has_bid,
        "outOfTime": rem_ms <= 0 and not is_holding,
        "wonLastRound": won_last,
    }


def _build_final_breakdown(room: Dict, state: Dict) -> List[Dict]:
    starting_ms = time_bank_ms(room)
    history = state.get("roundHistory") or []
    rows: List[Dict] = []
    for p in room.get("players", []):
        pid = p["id"]
        rem_ms = max(0, int(state["banks"].get(pid, newcomer_bank_ms(room))))
        rounds = [
            {
                "round": int(entry["round"]),
                "bidMs": max(0, int((entry.get("bids") or {}).get(pid, 0))),
                "won": pid in (entry.get("winnerIds") or []),
            }
            for entry in history
        ]
        used_ms = sum(r["bidMs"] for r in rounds)
        rows.append(
            {
                "id": pid,
                "name": p["name"],
                "color": p["color"],
                "score": int(p.get("score") or 0),
                "startingMs": starting_ms,
                "usedMs": used_ms,
                "remainingMs": rem_ms,
                "rounds": rounds,
            }
        )
    rows.sort(key=lambda r: (-r["score"], -r["remainingMs"], r["name"].lower()))
    return rows


def serialize_for_client(room: Dict, viewer_id: str, writing: bool, finished: bool, now_ms: Optional[int] = None) -> Dict:
    now = _now_ms() if now_ms is None else int(now_ms)
    state = room.get("holdTheClock") if isinstance(room.get("holdTheClock"), dict) else new_state(room)
    player_names = {p["id"]: p for p in room.get("players", [])}

    players_out: List[Dict] = []
    for p in room.get("players", []):
        pid = p["id"]
        if finished or pid == viewer_id:
            rem_ms, is_holding, bid_ms, _has_bid = _live_player_values(room, state, pid, writing, now)
            players_out.append(
                {
                    "id": pid,
                    "remainingMs": rem_ms,
                    "isHolding": False if finished else is_holding,
                    "currentBidMs": bid_ms,
                }
            )
        else:
            # Strictly hide remainingMs, isHolding, and currentBidMs from every other viewer and TV.
            players_out.append(
                {
                    "id": pid,
                    "remainingMs": None,
                    "isHolding": False,
                    "currentBidMs": 0,
                }
            )

    result_out = None
    last = state.get("lastResult")
    if not writing and isinstance(last, dict):
        winner_ids = [pid for pid in (last.get("winnerIds") or []) if pid in player_names]
        result_out = {
            "round": int(last.get("round") or room.get("round") or 0),
            "winnerIds": winner_ids,
            "winners": [
                {"id": pid, "name": player_names[pid]["name"], "color": player_names[pid]["color"]}
                for pid in winner_ids
            ],
            "noBids": bool(last.get("noBids")) if not winner_ids else False,
        }

    phase_label = "holding" if writing else ("finished" if finished else "reveal")
    return {
        "phase": phase_label,
        "totalRounds": total_rounds(room),
        "isLastRound": is_last_round(room),
        "timeBankSeconds": time_bank_seconds(room),
        "roundStartedAt": state.get("roundStartedAt") if writing else None,
        "entryWindowEndsAt": state.get("entryWindowEndsAt") if writing else None,
        "players": players_out,
        "myState": serialize_my_state(room, viewer_id, now_ms=now),
        # No winning bid duration, per-round bids, or banks leave the server before FINISHED.
        "result": result_out,
        "roundHistory": list(state.get("roundHistory") or []) if finished else [],
        "finalBreakdown": _build_final_breakdown(room, state) if finished else None,
    }
