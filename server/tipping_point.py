"""Rules for Tipping Point (template `tipping-point`).

Players secretly drop one weight (1-5) onto one of three shared platforms (A, B, C).
Safe platforms (total <= limit) reward every contributor with +weight points; tipped
platforms (total > limit) collapse and penalize every contributor by -weight points
(total score floored at 0).

Secret picks live only in `room["tippingPoint"]["loads"]` (never in `player["answer"]`)
and are stripped per viewer during `writing`.
"""

import json
import math
from typing import Dict, List, Optional, Tuple

TEMPLATE = "tipping-point"
ROUND_CHOICES = (4, 6, 8, 10)
DEFAULT_ROUNDS = 6
DEFAULT_TIMER_SECONDS = 25
PLATFORMS = (
    ("A", "Platform A", "▲"),
    ("B", "Platform B", "●"),
    ("C", "Platform C", "■"),
)
PLATFORM_IDS = ("A", "B", "C")
WEIGHTS = (1, 2, 3, 4, 5)
BASE_LIMIT = 13
SCALING_THRESHOLD = 7
SCALING_FACTOR = 1.9


def is_tipping_point(room: Dict) -> bool:
    return room.get("template") == TEMPLATE


def new_state(player_count: int = 0) -> Dict:
    return {
        "limit": limit_for_players(player_count),
        "loads": {},
        "result": None,
    }


def total_rounds(room: Dict) -> int:
    return int((room.get("settings") or {}).get("roundCount") or DEFAULT_ROUNDS)


def is_last_round(room: Dict) -> bool:
    return int(room.get("round") or 0) >= total_rounds(room)


def limit_for_players(player_count: int) -> int:
    """13 for 3-7 players (or fewer); ceil(player_count * 1.9) for 8-40 players."""
    count = max(0, int(player_count or 0))
    if count <= SCALING_THRESHOLD:
        return BASE_LIMIT
    return math.ceil(count * SCALING_FACTOR)


def parse_load(raw: object) -> Optional[Tuple[str, int]]:
    """Validate and parse a submitted load into (platform, weight), or None."""
    platform_raw = None
    weight_raw = None
    if isinstance(raw, dict):
        platform_raw = raw.get("platform")
        weight_raw = raw.get("weight")
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except (ValueError, TypeError):
                return None
            if not isinstance(parsed, dict):
                return None
            platform_raw = parsed.get("platform")
            weight_raw = parsed.get("weight")
        else:
            sep = ":" if ":" in text else None
            parts = text.split(sep) if sep else text.split()
            if len(parts) != 2:
                return None
            platform_raw, weight_raw = parts[0], parts[1]
    else:
        return None

    if not isinstance(platform_raw, str):
        return None
    platform = platform_raw.strip().upper()
    if platform not in PLATFORM_IDS:
        return None

    if isinstance(weight_raw, bool) or weight_raw is None:
        return None
    if isinstance(weight_raw, int):
        weight = weight_raw
    elif isinstance(weight_raw, str):
        cleaned = weight_raw.strip()
        if not cleaned.isdigit():
            return None
        weight = int(cleaned)
    else:
        return None

    if weight not in WEIGHTS:
        return None
    return platform, weight


def begin_round(room: Dict) -> None:
    """Initialize state for a new loading round."""
    room["tippingPoint"] = new_state(len(room.get("players") or []))
    room["currentPrompt"] = None
    room["activeTurnTeam"] = ""
    room["lightningActiveTeams"] = []
    room["lightningTurnStats"] = None
    room["lightningLog"] = []
    for p in room.get("players") or []:
        p["answer"] = ""
        p["vote"] = ""
        p["locked"] = False
        p["lastDelta"] = 0
        p["lastSpeedBonus"] = False
        p["lastStreakBonus"] = False
        p["answeredAtMs"] = 0


def submit_load(room: Dict, player: Dict, raw: object) -> bool:
    """Record a player's secret platform and weight choice."""
    parsed = parse_load(raw)
    if parsed is None:
        return False
    platform, weight = parsed
    state = room.get("tippingPoint") or new_state(len(room.get("players") or []))
    room["tippingPoint"] = state
    loads = state.setdefault("loads", {})
    loads[player["id"]] = {"platform": platform, "weight": weight}
    # Keep secret choices out of the generic answer field.
    player["answer"] = ""
    player["locked"] = True
    return True


def forget_player(room: Dict, player_id: str, writing: bool) -> None:
    """Remove a departing player's secret load during writing."""
    state = room.get("tippingPoint")
    if not state or not writing:
        return
    loads = state.get("loads")
    if isinstance(loads, dict):
        loads.pop(player_id, None)


def rename_in_result(room: Dict, player: Dict) -> None:
    """Keep contributor display names current if someone renames during reveal."""
    result = (room.get("tippingPoint") or {}).get("result")
    if not isinstance(result, dict):
        return
    for platform in result.get("platforms") or []:
        for contributor in platform.get("contributors") or []:
            if contributor.get("playerId") == player["id"]:
                contributor["name"] = player["name"]


def score_round(room: Dict) -> None:
    """Resolve all three platforms against the round limit and update scores (floor 0)."""
    players = room.get("players") or []
    state = room.get("tippingPoint") or new_state(len(players))
    room["tippingPoint"] = state
    limit = int(state.get("limit") or limit_for_players(len(players)))
    loads = state.get("loads") or {}

    for p in players:
        p["lastDelta"] = 0

    platforms_out: List[Dict] = []
    submitted_count = 0
    for pid, label, icon in PLATFORMS:
        contributors: List[Dict] = []
        total = 0
        for p in players:
            entry = loads.get(p["id"])
            if not isinstance(entry, dict) or entry.get("platform") != pid:
                continue
            weight = int(entry.get("weight") or 0)
            if weight not in WEIGHTS:
                continue
            total += weight
            contributors.append((p, weight))

        tipped = total > limit
        scored_contributors: List[Dict] = []
        for p, weight in contributors:
            delta = -weight if tipped else weight
            old_score = int(p.get("score") or 0)
            new_score = max(0, old_score + delta)
            floored = tipped and (old_score + delta < 0)
            p["score"] = new_score
            p["lastDelta"] = delta
            scored_contributors.append(
                {
                    "playerId": p["id"],
                    "name": p["name"],
                    "color": p["color"],
                    "weight": weight,
                    "delta": delta,
                    "floored": floored,
                }
            )

        scored_contributors.sort(key=lambda c: (-c["weight"], c["name"].lower()))
        submitted_count += len(scored_contributors)
        platforms_out.append(
            {
                "id": pid,
                "label": label,
                "icon": icon,
                "total": total,
                "limit": limit,
                "tipped": tipped,
                "status": "tipped" if tipped else "safe",
                "contributorCount": len(scored_contributors),
                "contributors": scored_contributors,
            }
        )

    state["result"] = {
        "limit": limit,
        "platforms": platforms_out,
        "submittedCount": submitted_count,
        "totalPlayers": len(players),
    }


def pick_winners(room: Dict) -> List[Dict]:
    """Highest positive score wins; ties share the crown."""
    players = room.get("players") or []
    highest = max((int(p.get("score") or 0) for p in players), default=0)
    if highest <= 0:
        return []
    return [
        {"id": p["id"], "name": p["name"], "color": p["color"], "score": int(p.get("score") or 0)}
        for p in players
        if int(p.get("score") or 0) == highest
    ]


def serialize_for_client(room: Dict, viewer_id: str, writing: bool) -> Dict:
    """Return viewer-scoped Tipping Point state without leaking others' picks during writing."""
    players = room.get("players") or []
    state = room.get("tippingPoint") or new_state(len(players))
    loads = state.get("loads") or {}
    in_lobby = int(room.get("round") or 0) == 0 or room.get("phase") == "lobby"
    limit = limit_for_players(len(players)) if in_lobby else int(state.get("limit") or limit_for_players(len(players)))

    viewer_entry = loads.get(viewer_id) if viewer_id else None
    my_load = (
        {"platform": viewer_entry["platform"], "weight": viewer_entry["weight"]}
        if isinstance(viewer_entry, dict) and viewer_entry.get("platform") in PLATFORM_IDS and viewer_entry.get("weight") in WEIGHTS
        else None
    )

    submissions: List[Dict] = []
    for p in players:
        entry = loads.get(p["id"])
        has_entry = isinstance(entry, dict) and entry.get("platform") in PLATFORM_IDS and entry.get("weight") in WEIGHTS
        can_see = (not writing) or (bool(viewer_id) and p["id"] == viewer_id)
        submissions.append(
            {
                "playerId": p["id"],
                "submitted": has_entry and bool(p.get("locked", False)),
                "platform": entry["platform"] if (has_entry and can_see) else None,
                "weight": entry["weight"] if (has_entry and can_see) else None,
            }
        )

    return {
        "totalRounds": total_rounds(room),
        "isLastRound": is_last_round(room),
        "limit": limit,
        "platforms": [{"id": pid, "label": label, "icon": icon} for pid, label, icon in PLATFORMS],
        "weights": list(WEIGHTS),
        "myLoad": my_load,
        "submissions": submissions,
        "result": None if writing else state.get("result"),
    }
