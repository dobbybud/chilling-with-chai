"""Rules for Two Thirds (template `two-thirds`).

Everyone picks a whole number from 0 to 100. The closest to two thirds of the room average wins
the round. In the second half of a match, a number that two or more players picked cannot win.

A guess is kept in the player's `answer`, so nobody else receives it while the round runs.
Distances are compared as whole numbers (scaled by 3 x the number of guesses), so ties are exact.
"""

import re
from typing import Dict, List, Optional

TEMPLATE = "two-thirds"
ROUND_CHOICES = (4, 6, 8, 10)
DEFAULT_ROUNDS = 6
POINTS_CLOSEST = 2
POINTS_EXACT = 3

_GUESS = re.compile(r"[0-9]{1,3}")


def is_two_thirds(room: Dict) -> bool:
    return room.get("template") == TEMPLATE


def new_state() -> Dict:
    return {"result": None, "stats": {}, "wildcard": None}


def total_rounds(room: Dict) -> int:
    return int((room.get("settings") or {}).get("roundCount") or DEFAULT_ROUNDS)


def is_last_round(room: Dict) -> bool:
    return int(room.get("round") or 0) >= total_rounds(room)


def duplicates_cancel(room: Dict) -> bool:
    """True in the second half of the match (rounds 4 to 6 of 6)."""
    return int(room.get("round") or 0) > total_rounds(room) // 2


def parse_guess(raw) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not _GUESS.fullmatch(text) or int(text) > 100:
        return None
    return int(text)


def submit_guess(player: Dict, raw) -> bool:
    """Lock in a number. A second one replaces the first."""
    guess = parse_guess(raw)
    if guess is None:
        return False
    player["answer"] = str(guess)
    player["locked"] = True
    return True


def score_round(room: Dict) -> None:
    """Work out the average and the target, and give the points."""
    state = room.get("twoThirds") or new_state()
    cancel = duplicates_cancel(room)
    guessed = []
    for p in room["players"]:
        p["lastDelta"] = 0
        guess = parse_guess(p.get("answer", ""))
        if guess is not None:
            guessed.append((p, guess))

    count, total = len(guessed), sum(g for _, g in guessed)
    picked = [g for _, g in guessed]
    canceled = {g for g in picked if cancel and picked.count(g) > 1}

    def off(guess: int) -> int:
        return abs(3 * count * guess - 2 * total)

    eligible = [(p, g) for p, g in guessed if g not in canceled]
    best = min((off(g) for _, g in eligible), default=None)
    # The target rounded to a whole number, halves up.
    exact = (4 * total + 3 * count) // (6 * count) if count else None

    entries = []
    for p, guess in guessed:
        won = guess not in canceled and off(guess) == best
        points = (POINTS_EXACT if guess == exact else POINTS_CLOSEST) if won else 0
        p["lastDelta"] = points
        p["score"] += points
        entries.append({
            "playerId": p["id"], "name": p["name"], "color": p["color"], "guess": guess,
            "points": points, "canceled": guess in canceled,
        })
        distance = off(guess) / (3 * count)
        stats = state["stats"].setdefault(p["id"], {"distance": 0.0, "rounds": 0})
        stats["distance"] += distance
        stats["rounds"] += 1
        if not state["wildcard"] or distance > state["wildcard"]["distance"]:
            state["wildcard"] = {"playerId": p["id"], "guess": guess, "distance": distance, "round": room.get("round")}

    entries.sort(key=lambda e: (off(e["guess"]), e["name"].lower()))
    state["result"] = {
        "average": round(total / count, 1) if count else None,
        "target": round(2 * total / (3 * count), 1) if count else None,
        "duplicatesCancel": cancel,
        "guesses": entries,
        "winnerIds": [e["playerId"] for e in entries if e["points"]],
    }
    room["twoThirds"] = state


def pick_winners(room: Dict) -> List[Dict]:
    highest = max((p["score"] for p in room["players"]), default=0)
    return [
        {"id": p["id"], "name": p["name"], "color": p["color"], "score": p["score"]}
        for p in room["players"]
        if highest and p["score"] == highest
    ]


def forget_player(room: Dict, player_id: str) -> None:
    """Someone left: no award goes to them. The last round's numbers stay as they were played."""
    state = room.get("twoThirds")
    if not state:
        return
    state["stats"].pop(player_id, None)
    if (state.get("wildcard") or {}).get("playerId") == player_id:
        state["wildcard"] = None


def rename_in_result(room: Dict, player: Dict) -> None:
    for entry in (((room.get("twoThirds") or {}).get("result") or {}).get("guesses")) or []:
        if entry["playerId"] == player["id"]:
            entry["name"] = player["name"]


def awards(room: Dict) -> List[Dict]:
    """Friendly titles for the final screen."""
    state = room.get("twoThirds") or new_state()
    players = {p["id"]: p for p in room["players"]}
    out: List[Dict] = []

    def award(title: str, pid: str, detail: str) -> None:
        p = players[pid]
        out.append({"title": title, "playerId": pid, "name": p["name"], "color": p["color"], "detail": detail})

    # Only people who played at least half of the rounds, so that one lucky number is not enough.
    enough = (int(room.get("round") or 0) + 1) // 2
    regulars = {
        pid: s["distance"] / s["rounds"]
        for pid, s in state["stats"].items()
        if pid in players and s["rounds"] >= max(1, enough)
    }
    if regulars:
        pid = min(regulars, key=lambda k: (regulars[k], players[k]["name"].lower()))
        award("Sharpest Mind", pid, f"{regulars[pid]:.1f} from the target on average")
    wildcard = state.get("wildcard")
    if wildcard and wildcard["playerId"] in players:
        award("Wildcard Pick", wildcard["playerId"], f"Picked {wildcard['guess']} in round {wildcard['round']}")
    return out


def serialize_for_client(room: Dict, writing: bool, finished: bool) -> Dict:
    state = room.get("twoThirds") or new_state()
    return {
        "totalRounds": total_rounds(room),
        "isLastRound": is_last_round(room),
        "duplicatesCancel": duplicates_cancel(room),
        "result": None if writing else state.get("result"),
        "awards": awards(room) if finished else [],
    }
