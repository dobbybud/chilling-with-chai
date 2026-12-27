#!/usr/bin/env python3
"""Release pipeline for Chilling with Chai, shared by every team.

  plan-fixes / claim / release-claim / pause / resume   Pick and hold issues
  prepare-worktrees / cleanup-worktrees                 Isolated checkouts for claimed issues
  stage                 Deploy every ready PR to Staging together and validate it
  validate              Run the multiplayer gameplay checks and optionally upload the receipt
  diagnose              Find which PR broke a check (`--isolate` tests main and each suspect alone)
  open-issue, open-pr   Open an issue, or a PR for issues this team claimed
  verify                Record whether PRs on Staging do what their issue asked for
  hold                  Leave one commit of a PR out of Staging and tell its author why
  reject                Send PRs back for rework
  test-release          Run the unit tests on what Admin approved, without any Google Cloud access
  promote               Publish approved commits (Publisher only)
  resume-publishing     Turn publishing back on after a failed release (Admin's decision)
  status                Snapshot of issues, PRs, Staging and Production

Set CWC_TEAM (masala, ginger or cardamom) or pass --team before the command.
Exit codes: 0 done or nothing to do, 1 failed, 2 bad usage, 3 busy (try again later).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
import time
import uuid
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import release_support as support  # noqa: E402
from scripts.release_support import (  # noqa: E402
    EXCLUDED_STAGE_LABELS,
    PROD_BUCKET,
    PRODUCTION_LOCK,
    RELEASE_STATUS,
    STAGING_BUCKET,
    STAGING_LOCK,
    LockBusy,
    PipelineError,
)
from server.claims import (  # noqa: E402
    TEAMS,
    WRITE_ASSOCIATIONS,
    declared_issue_numbers,
    issue_claim,
    label_names,
    linked_issue_numbers,
    pr_claim_problems,
    staging_verification,
)

DEFAULT_REPO = os.environ.get("GITHUB_REPO", "sivaedupuganti/chilling-with-chai")
DEFAULT_PROJECT = support.PROJECT
STAGING_URL = "https://great-minds-staging-4tmq3f3fcq-uc.a.run.app"
PRODUCTION_URL = "https://chillinwithchai.fun"
WORKTREES_DIR = REPO_ROOT / ".worktrees"

# The publish workflow on GitHub is the Publisher. Team Ginger is the backup when Admin asks for it.
PUBLISHERS = {"github": "GitHub", "ginger": TEAMS["ginger"]}
NEEDS_HUMAN_LABEL = "needs-human"
VERIFY_FAILED_MARK = "<!-- staging-verify-failed -->"
CONTRIBUTOR_LABELS = {"help wanted", "good first issue"}
MAX_AUTO_REWORK_ATTEMPTS = 2
MAX_WAITING_PRS = 5
HEALTH_RETRY_SECONDS = 10
MAX_REVIEW_SECONDS = 2 * 3600  # how long new PRs wait for the release under review
PRIORITY_ORDER = {"p0": 0, "urgent": 0, "p1": 1, "priority:high": 1, "prioritized": 2}
EXIT_BUSY = 3
# deploy_blue_green.sh exit codes once traffic has moved
EXIT_ROLLED_BACK = 20
EXIT_ROLLBACK_FAILED = 21

GAME_FILE_SIGNATURES: Dict[str, List[Tuple[str, int]]] = {
    "preflight": [
        ("server/app.py", 5),
        ("server/store.py", 5),
        ("server/security.py", 4),
        ("public/index.html", 4),
        ("public/app.js", 3),
        ("public/styles.css", 3),
        ("public/admin.js", 2),
        ("Dockerfile", 4),
    ],
    "postflight": [
        ("server/app.py", 5),
        ("server/room_persistence.py", 4),
        ("server/store.py", 3),
    ],
    "great-minds": [
        ("server/spell_fix.py", 6),
        ("server/prompts.py", 6),
        ("server/game_logic.py", 5),
        ("server/app.py", 3),
        ("public/app.js", 2),
    ],
    "starshot": [
        ("server/starshot_bank", 6),
        ("server/live_validator.py", 6),
        ("public/starshot.js", 5),
        ("server/game_logic.py", 4),
        ("server/app.py", 3),
    ],
    "melody-movie-maestro": [
        ("server/melody_bank.py", 6),
        ("public/audio.js", 4),
        ("server/game_logic.py", 4),
        ("server/app.py", 3),
    ],
    "trivia-showdown": [
        ("server/trivia_bank.py", 6),
        ("server/game_logic.py", 5),
        ("server/app.py", 3),
    ],
    "flag-quest": [
        ("server/flag_bank.py", 6),
        ("server/game_logic.py", 4),
        ("server/app.py", 3),
    ],
    "quick-bluff": [
        ("server/game_logic.py", 5),
        ("server/store.py", 3),
        ("server/app.py", 3),
    ],
    "imposter-word": [
        ("server/imposter_bank.py", 6),
        ("server/game_logic.py", 5),
        ("server/app.py", 4),
        ("public/app.js", 3),
        ("public/styles.css", 2),
    ],
    "english-codenames": [
        ("server/english_words.py", 6),
        ("server/game_logic.py", 5),
        ("server/app.py", 3),
    ],
    "telugu-codenames": [
        ("server/telugu_words.py", 6),
        ("server/telugu_clues.py", 6),
        ("server/game_logic.py", 5),
        ("server/app.py", 3),
    ],
    "bubble-hop": [
        ("public/bubble-hop.js", 6),
        ("server/game_logic.py", 5),
        ("server/store.py", 3),
    ],
}


def _run(cmd, **kwargs):
    return support.run(cmd, **kwargs)


def _parse_int_list(raw: str) -> List[int]:
    out = set()
    for part in str(raw or "").replace(" ", ",").split(","):
        clean = part.strip().lstrip("#")
        if clean.isdigit() and int(clean) > 0:
            out.add(int(clean))
    return sorted(out)


def select_issues_for_parallel_fix(
    open_issues: Sequence[Dict[str, Any]],
    open_prs: Sequence[Dict[str, Any]],
    max_parallel: int = 3,
    explicit_issues: Optional[Sequence[int]] = None,
    team: str = "",
    broken_prs: Sequence[int] = (),
) -> List[Dict[str, Any]]:
    """Issues this team may work on: its own unfinished claims first, then unclaimed priorities.

    `broken_prs` are open PRs that Staging left out until their owner fixes them. Their issues
    come back to that owner with `fixPr` set.
    """
    in_flight: Set[int] = set()
    to_fix: Dict[int, Dict[str, Any]] = {}
    for pr in open_prs:
        if {n.lower() for n in label_names(pr.get("labels"))} & EXCLUDED_STAGE_LABELS:
            continue
        linked = linked_issue_numbers(
            str(pr.get("headRefName") or pr.get("branch") or ""),
            str(pr.get("title") or ""),
            str(pr.get("body") or ""),
        )
        if pr.get("number") in broken_prs:
            to_fix.update({n: pr for n in linked[:1]})  # one entry per PR, however many issues it has
        in_flight.update(linked)

    explicit_set = set(explicit_issues or [])
    candidates: List[Tuple[Tuple[int, int, int, int, int], Dict[str, Any]]] = []
    for issue in open_issues:
        num = int(issue.get("number") or 0)
        if num <= 0 or (explicit_set and num not in explicit_set):
            continue
        labels = label_names(issue.get("labels"))
        low_labels = {l.lower() for l in labels}
        claim = issue_claim(labels, issue.get("assignees") or [])
        mine = bool(team) and claim["owner"] == team and not claim["conflict"]
        if claim["owner"] and not mine:
            continue  # someone else holds it, even when asked for by number
        prio_rank = min((PRIORITY_ORDER[l] for l in low_labels if l in PRIORITY_ORDER), default=99)
        fix_pr = to_fix.get(num) if mine else None
        needs_rework = bool(fix_pr) or "needs-rework" in low_labels
        if not explicit_set:
            if (num in in_flight and not fix_pr) or NEEDS_HUMAN_LABEL in low_labels:
                continue
            if not mine and (low_labels & CONTRIBUTOR_LABELS or (prio_rank == 99 and not needs_rework)):
                continue
        votes = 1
        m_v = re.search(r"<!--\s*chai-votes:\s*(\d+)\s*-->", str(issue.get("body") or ""), re.I)
        if m_v:
            votes = max(1, int(m_v.group(1)))
        candidates.append(
            (
                (0 if mine else 1, 0 if needs_rework else 1, prio_rank, -votes, num),
                {
                    "number": num,
                    "title": str(issue.get("title") or "").strip(),
                    "labels": labels,
                    "priority": {0: "P0", 1: "P1", 2: "prioritized"}.get(prio_rank, ""),
                    "needsRework": needs_rework,
                    "claimedByUs": mine,
                    "paused": claim["paused"],
                    "votes": votes,
                    "branch": fix_pr["headRefName"] if fix_pr else f"fix/issue-{num}",
                    "fixPr": fix_pr["number"] if fix_pr else 0,
                    "url": str(issue.get("html_url") or issue.get("url") or ""),
                },
            )
        )

    candidates.sort(key=lambda pair: pair[0])
    limit = max(1, int(max_parallel)) if not explicit_set else len(candidates)
    return [item for _, item in candidates[:limit]]


def attribute_failures_to_prs(
    validation_report: Dict[str, Any],
    pr_details: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    failed_games = list(validation_report.get("failedGames") or [])
    failed_checks = [c for c in (validation_report.get("checks") or []) if not c.get("passed")]
    failed_areas: Set[str] = set(failed_games)
    for chk in failed_checks:
        if chk.get("game"):
            failed_areas.add(str(chk["game"]))

    ranked: List[Dict[str, Any]] = []
    for pr in pr_details:
        pr_num = int(pr.get("number") or 0)
        if pr_num <= 0:
            continue
        raw_files = pr.get("files") or []
        files = [
            str(f.get("path") if isinstance(f, dict) else f).strip()
            for f in raw_files
            if (f.get("path") if isinstance(f, dict) else f)
        ]
        score = 0
        matched_reasons: List[str] = []
        matched_files: Set[str] = set()
        for area in sorted(failed_areas):
            sigs = GAME_FILE_SIGNATURES.get(area, [])
            for fpath in files:
                for prefix, weight in sigs:
                    if fpath == prefix or fpath.startswith(prefix):
                        score += weight
                        matched_files.add(fpath)
                        reason = f"{fpath} -> {area}"
                        if reason not in matched_reasons:
                            matched_reasons.append(reason)
                        break
        confidence = "high" if score >= 6 else ("medium" if score >= 3 else ("low" if score > 0 else "none"))
        ranked.append(
            {
                "number": pr_num,
                "title": str(pr.get("title") or f"PR #{pr_num}"),
                "branch": str(pr.get("headRefName") or pr.get("branch") or ""),
                "author": str((pr.get("author") or {}).get("login") if isinstance(pr.get("author"), dict) else (pr.get("author") or "")),
                "score": score,
                "confidence": confidence,
                "matchedFiles": sorted(matched_files),
                "reasons": matched_reasons,
                "allFiles": files,
            }
        )

    ranked.sort(key=lambda r: (-r["score"], r["number"]))
    suspects = [r["number"] for r in ranked if r["score"] >= 3]
    innocent = [r["number"] for r in ranked if r["number"] not in set(suspects)]
    return {
        "failedAreas": sorted(failed_areas),
        "failedChecksCount": len(failed_checks),
        "rankedPrs": ranked,
        "suspectPrNumbers": suspects,
        "likelyUnaffectedPrNumbers": innocent,
    }


def _as_sha_map(prs: Any) -> Dict[int, str]:
    """Accept {number: sha}, [{number, sha}] or [number]."""
    if isinstance(prs, dict):
        return {int(k): str(v or "") for k, v in prs.items()}
    out: Dict[int, str] = {}
    for item in prs or []:
        if isinstance(item, dict):
            out[int(item.get("number") or 0)] = str(item.get("headSha") or item.get("sha") or "")
        else:
            out[int(item)] = ""
    out.pop(0, None)
    return out


def compute_staging_sync_state(
    ready_prs: Any,
    staged_prs: Any,
    gameplay_validation: Optional[Dict[str, Any]] = None,
    conflicted_prs: Any = None,
    staged_base_sha: str = "",
    main_sha: str = "",
) -> Dict[str, Any]:
    """Decide whether Staging must be rebuilt: only when a PR, a commit or main changed.

    A PR that was already left out for a conflict does not count until its commit, another PR
    or main changes. A failed validation alone never triggers a rebuild of the same code.
    """
    ready, staged, conflicted = _as_sha_map(ready_prs), _as_sha_map(staged_prs), _as_sha_map(conflicted_prs)

    def differs(a: str, b: str) -> bool:
        return bool(a and b and a != b)

    missing = sorted(n for n in ready if n not in staged and (n not in conflicted or differs(ready[n], conflicted[n])))
    updated = sorted(n for n in ready if n in staged and differs(ready[n], staged[n]))
    removed = sorted(set(staged) - set(ready))
    main_moved = bool(ready or staged) and differs(staged_base_sha, main_sha)
    gp = gameplay_validation if isinstance(gameplay_validation, dict) else {}
    checked = gp.get("status") == "validated" and not gp.get("stale")
    return {
        "needsSync": bool(missing or updated or removed or main_moved),
        "missingFromStaging": missing,
        "updatedSinceStaging": updated,
        "removedFromStaging": removed,
        "mainMoved": main_moved,
        "validationOk": bool(checked and gp.get("ok")),
        "validationFailed": bool(checked and not gp.get("ok")),
        "needsValidation": bool(staged) and not checked,
    }


def release_wait(
    state: Dict[str, Any], ready: Sequence[Dict[str, Any]], health: Dict[str, Any], now: Optional[float] = None
) -> str:
    """Why the release on Staging must stay as it is for now. Empty when the next one can be built.

    A release is reviewed as it was tested. PRs that arrive in the meantime join the next one, which is
    built when this one is published, has failed, or has no PR left to review. If the review takes
    longer than MAX_REVIEW_SECONDS, the waiting PRs join: approvals and validations cover exact
    commits, so they survive that.
    """
    if state["mainMoved"] or not state["validationOk"]:
        return ""
    staged = _as_sha_map(health.get("stagedPrs"))
    in_review = sorted(p["number"] for p in ready if staged.get(p["number"]) == p["headSha"])
    if not in_review:
        return ""
    waiting = sorted(set(state["missingFromStaging"]) | set(state["updatedSinceStaging"]))
    checked_at = int((health.get("gameplayValidation") or {}).get("validatedAt") or 0) / 1000
    if waiting and (now or time.time()) - checked_at > MAX_REVIEW_SECONDS:
        return ""
    return f"The release on Staging is being reviewed: {_hashes(in_review)}." + (
        f" Next release: {_hashes(waiting)}." if waiting else ""
    )


def _hashes(numbers: Sequence[int]) -> str:
    return ", ".join(f"#{n}" for n in numbers)


def _fetch_json(url: str, timeout: float = 10.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "ChillingWithChai-ReleasePipeline/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _health(url: str, attempts: int = 1) -> Dict[str, Any]:
    for left in reversed(range(attempts)):
        try:
            return _fetch_json(f"{url}/api/health")
        except Exception as exc:
            print(f"⚠️  Could not reach {url}: {exc}", file=sys.stderr)
        if left:
            time.sleep(HEALTH_RETRY_SECONDS)
    return {}


def _main_sha(repo: str) -> str:
    return support.gh_api(f"repos/{repo}/git/ref/heads/main")["object"]["sha"]


def _staging_state(repo: str, ready: Sequence[Dict[str, Any]], health: Dict[str, Any]) -> Dict[str, Any]:
    staged = _as_sha_map(health.get("stagedPrNumbers"))
    staged.update(_as_sha_map(health.get("stagedPrs")))
    return compute_staging_sync_state(
        list(ready),
        staged,
        health.get("gameplayValidation"),
        [p for p in (health.get("skippedPrs") or []) if p.get("reason") == "conflict"],
        str(health.get("baseSha") or ""),
        _main_sha(repo),
    )


def _owner(args: argparse.Namespace) -> str:
    return str(getattr(args, "team", "") or "").strip().lower().lstrip("@")


def _need_owner(args: argparse.Namespace) -> str:
    owner = _owner(args)
    if not owner:
        raise PipelineError("Say who you are: set CWC_TEAM or pass --team masala|ginger|cardamom before the command")
    return owner


def _broken_prs(repo: str, issues: Sequence[Dict[str, Any]], prs: Sequence[Dict[str, Any]]) -> List[int]:
    """Open PRs whose latest commit failed its tests or a Staging check, or conflicts with an older PR."""
    comments = {p["number"]: support.list_comments(repo, p["number"]) for p in prs}
    support.find_failed_tests(repo, prs)
    _, left_out = support.screen_prs(prs, {int(i["number"]): i for i in issues}, comments)
    held = {p["number"] for p in left_out if p["reason"] in ("hold", "tests")}
    skipped = (_health(STAGING_URL).get("skippedPrs") or []) if prs else []
    conflicts = _as_sha_map([p for p in skipped if p.get("reason") == "conflict"])
    return sorted(held | {p["number"] for p in prs if conflicts.get(p["number"]) == p["headSha"]})


def _plan(args: argparse.Namespace) -> List[Dict[str, Any]]:
    issues = support.list_open_issues(args.repo)
    prs = support.list_open_prs(args.repo)
    explicit = _parse_int_list(args.issues) if args.issues else None
    if args.issues and not explicit:
        raise PipelineError(f"No issue numbers found in --issues {args.issues!r}")
    selected = select_issues_for_parallel_fix(
        issues, prs, max_parallel=args.max_parallel, explicit_issues=explicit, team=_owner(args),
        broken_prs=_broken_prs(args.repo, issues, prs),
    )
    waiting = [
        p for p in prs
        if not p["isDraft"] and not {n.lower() for n in label_names(p["labels"])} & EXCLUDED_STAGE_LABELS
    ]
    if not explicit and len(waiting) >= MAX_WAITING_PRS:
        print(f"{len(waiting)} PRs are already waiting for review, so no new issues are started.", file=sys.stderr)
        selected = [i for i in selected if i["claimedByUs"] and i["needsRework"]]
    return selected


def cmd_plan_fixes(args: argparse.Namespace) -> int:
    selected = _plan(args)
    if args.json:
        print(json.dumps({"issues": selected, "count": len(selected)}, indent=2))
        return 0
    if not selected:
        print("No issues are ready for this team.")
        return 0
    print(f"{len(selected)} issue(s) ready:")
    for item in selected:
        flags = [f for f, on in (("ours", item["claimedByUs"]), ("paused", item["paused"]), ("needs-rework", item["needsRework"])) if on]
        if item["fixPr"]:
            flags.append(f"push a fix to PR #{item['fixPr']}")
        if item["priority"]:
            flags.append(item["priority"])
        print(f"  #{item['number']:<4} [{', '.join(flags)}] {item['title']}")
    return 0


def _each_issue(args: argparse.Namespace, action) -> int:
    numbers = _parse_int_list(args.issues)
    if not numbers:
        raise PipelineError("Pass at least one issue number with --issues")
    failed = 0
    for num in numbers:
        ok, message = action(num)
        print(f"{'✅' if ok else '❌'} {message}")
        failed += not ok
    return 1 if failed else 0


def cmd_claim(args: argparse.Namespace) -> int:
    owner = _need_owner(args)
    if args.as_person and owner in TEAMS:
        raise PipelineError(f"The name {owner} is reserved for {TEAMS[owner]}")
    if args.max_open:
        held = [
            i["number"] for i in support.list_open_issues(args.repo)
            if issue_claim(i.get("labels"), i.get("assignees") or [])["owner"] == owner
        ]
        if len(held) >= args.max_open and not set(_parse_int_list(args.issues)) <= set(held):
            raise PipelineError(f"You already hold {len(held)} open issues ({', '.join(f'#{n}' for n in held)}). Finish or release one first")
    return _each_issue(
        args,
        lambda n: support.claim_issue(
            args.repo, n, owner, args.branch or (f"fix/issue-{n}" if owner in TEAMS else ""), args.files
        ),
    )


def cmd_release_claim(args: argparse.Namespace) -> int:
    owner = "" if args.as_admin else _need_owner(args)
    return _each_issue(args, lambda n: support.release_claim(args.repo, n, owner, args.as_admin, args.reason))


def cmd_pause(args: argparse.Namespace) -> int:
    owner = _need_owner(args)
    return _each_issue(args, lambda n: support.set_paused(args.repo, n, owner, args.command == "pause"))


def cmd_prepare_worktrees(args: argparse.Namespace) -> int:
    owner = _need_owner(args)
    selected = _plan(args)
    if not selected:
        print("No issues are ready for this team.")
        return 0
    _run(["git", "fetch", "origin", "--quiet"])
    WORKTREES_DIR.mkdir(parents=True, exist_ok=True)
    prepared: List[Dict[str, Any]] = []
    for item in selected:
        num = item["number"]
        wt_path = WORKTREES_DIR / f"issue-{num}"
        if wt_path.exists():
            # It may hold unfinished work from before a pause, so never replace it.
            print(f"ℹ️  Keeping existing worktree {wt_path}", file=sys.stderr)
            prepared.append({"number": num, "branch": item["branch"], "worktree": str(wt_path), "title": item["title"]})
            continue
        if os.environ.get("GITHUB_ACTIONS") == "true":
            ok, message = support.claim_issue(args.repo, num, owner, item["branch"])
        else:
            code, message = _on_github(args.repo, owner, "claim", [f"--issues={num}", f"--branch={item['branch']}"])
            ok = code == 0
        print(message, file=sys.stderr)
        if not ok:
            continue
        branch = item["branch"]
        remote_ref = f"origin/{branch}"
        remote_exists = _run(["git", "rev-parse", "--verify", "--quiet", remote_ref], check=False, capture=True).returncode == 0
        if remote_exists and item["needsRework"] and not item["fixPr"]:
            branch, remote_exists = f"{branch}-r{int(time.time())}", False
        elif remote_exists and not item["claimedByUs"]:
            branch, remote_exists = f"{branch}-{owner}", False
        # Our own pushed work continues where it stopped; everything else starts from main.
        _run(["git", "worktree", "add", "-B", branch, str(wt_path), remote_ref if remote_exists else "origin/main"], capture=True)

        issue = support.gh_api(f"repos/{args.repo}/issues/{num}")
        comments = [
            f"### Comment by @{(c.get('user') or {}).get('login', '')} ({c.get('created_at', '')})\n\n{c.get('body', '')}\n"
            for c in support.list_comments(args.repo, num)
        ]
        (wt_path / ".issue_brief.md").write_text(
            f"# Issue #{num}: {issue.get('title')}\n\n"
            f"- **URL:** {issue.get('html_url')}\n- **Branch:** `{branch}`\n"
            f"- **Priority:** {item['priority'] or 'standard'}{' (rework requested)' if item['needsRework'] else ''}\n\n"
            f"## Description\n\n{issue.get('body') or '_No body._'}\n"
            + ("\n## Comments\n\n" + "\n---\n".join(comments) if comments else ""),
            encoding="utf-8",
        )
        prepared.append({"number": num, "branch": branch, "worktree": str(wt_path), "title": item["title"]})

    if args.json:
        print(json.dumps({"worktrees": prepared}, indent=2))
    else:
        for p in prepared:
            print(f"  #{p['number']} -> {p['worktree']}  (branch: {p['branch']})")
    return 0


def cmd_cleanup_worktrees(_args: argparse.Namespace) -> int:
    if not WORKTREES_DIR.exists():
        print("No .worktrees directory to clean up.")
        return 0
    removed = 0
    for child in sorted(WORKTREES_DIR.iterdir()):
        if child.is_dir():
            _run(["git", "worktree", "remove", "--force", str(child)], check=False)
            removed += 1
    _run(["git", "worktree", "prune"], check=False)
    print(f"Cleaned up {removed} worktree(s).")
    return 0


def _upload_validation_receipt(report_path: Path) -> bool:
    try:
        return support.gcs_write(f"{STAGING_BUCKET}/staging_validation.json", json.loads(report_path.read_text(encoding="utf-8")))
    except (PipelineError, ValueError) as exc:
        print(f"⚠️  {exc}", file=sys.stderr)
        return False


def cmd_validate(args: argparse.Namespace) -> int:
    report_path = Path(args.report) if args.report else Path(tempfile.gettempdir()) / f"cwc-val-{int(time.time())}.json"
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "validate_gameplay.py"), "--report", str(report_path)]
    if args.target == "in-process":
        cmd.append("--in-process")
    elif args.target == "local":
        cmd.append("--local")
    else:
        url = args.base_url or (PRODUCTION_URL if args.target == "prod" else STAGING_URL)
        cmd.extend(["--base-url", url])
    if args.games:
        cmd.extend(["--games", args.games])
    if args.json:
        cmd.append("--json")

    res = _run(cmd, check=False)
    if args.upload_receipt and report_path.exists():
        ok = _upload_validation_receipt(report_path)
        if not args.json:
            print(f"{'✅' if ok else '⚠️'} Uploaded staging_validation.json receipt to {STAGING_BUCKET}")
    return res.returncode


def _csv(prs: Sequence[Dict[str, Any]], with_reason: bool = False) -> str:
    return ",".join(f"{p['number']}:{p['headSha']}" + (f":{p['reason']}" if with_reason else "") for p in prs)


def cmd_stage(args: argparse.Namespace) -> int:
    owner = _need_owner(args)
    ready, left_out, comments = support.load_screened_prs(args.repo)
    for pr in left_out:
        print(f"   ⏭️  PR #{pr['number']} left out: {'; '.join(pr['details'])}")
    support.notify_left_out(args.repo, left_out, comments)

    with support.deploy_lock(STAGING_LOCK, {**TEAMS, **PUBLISHERS}.get(owner, owner), "Staging"):
        # Read Staging inside the lock, so a deploy that just finished is not repeated.
        health = _health(STAGING_URL, attempts=5)
        state = _staging_state(args.repo, ready, health)
        # Without a result for what is deployed, the last run stopped halfway, so it is done again.
        if health and not state["needsSync"] and not state["needsValidation"] and not (args.now or args.force):
            print("Staging already has every ready PR at its latest commit. Nothing to deploy.")
            return 0
        wait = release_wait(state, ready, health) if health and not (args.now or args.force) else ""
        if wait:
            print(wait)
            if state["missingFromStaging"] or state["updatedSinceStaging"]:
                _tell_workflow("next", "30")
            return 0
        if not state["mainMoved"] and not args.force and _is_publishing():
            print("A release is being published from what is on Staging, so it was not changed. Try again later.")
            return EXIT_BUSY
        # Not activeSse: closed connections stay counted for a while, including our own checks'.
        if int(health.get("recentPlayers", health.get("activePlayers")) or 0) > 0 and not args.force:
            print("Someone is playing in a Staging room, so it was not redeployed. Try again later.")
            return EXIT_BUSY

        report_path = (
            Path(args.report).resolve() if args.report
            else Path(tempfile.gettempdir()) / f"cwc-staging-val-{int(time.time())}.json"
        )
        report_path.unlink(missing_ok=True)
        with support.combined_build(ready, "staging") as build:
            for pr in build["conflicts"]:
                print(f"   ⚠️  PR #{pr['number']} left out: {'; '.join(pr['details'])}")
            skipped = sorted(left_out + build["conflicts"], key=lambda p: p["number"])
            cmd = [
                str(REPO_ROOT / "scripts" / "deploy_staging.sh"),
                "--source", str(build["path"]),
                "--base-sha", build["baseSha"],
                "--pr-shas", _csv(build["included"]),
                "--skipped", _csv(skipped, with_reason=True),
                "--validation-report", str(report_path),
            ]
            if args.skip_unit_tests:
                cmd.append("--skip-tests")
            if args.skip_gameplay_tests:
                cmd.append("--skip-gameplay-tests")
            code = _run(cmd, check=False).returncode
            if code == 0 and not args.skip_gameplay_tests:
                _wait_for_receipt()
            support.notify_left_out(args.repo, [{**p, "notify": True} for p in build["conflicts"]], comments)
    if code != 0 and report_path.exists():
        print("\n🔎 Looking for the PR behind the failed checks...")
        args_diag = argparse.Namespace(report=str(report_path), prs="", repo=args.repo, json=False, isolate=False)
        cmd_diagnose(args_diag)
    if code != 0 and args.hold_culprits and _hold_culprits(args.repo, str(report_path), build["included"]):
        _tell_workflow("next", "5")  # the next release has the others
    if code == 0:
        _tell_workflow("deployed", "true")
    return 1 if code else 0


def _tell_workflow(name: str, value: str) -> None:
    """Set an output of the Deploy Staging workflow. `next` is in how many minutes it should look again."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def _is_publishing() -> bool:
    release = _health(PRODUCTION_URL).get("release") or {}
    age = time.time() - int(release.get("updatedAt") or 0) / 1000
    return release.get("state") == "publishing" and age < support.LOCK_TTL_SECONDS


def _wait_for_receipt(seconds: int = 180) -> None:
    """Staging reads the result of its checks from a bucket, which takes a minute to show new files."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        checks = _health(STAGING_URL).get("gameplayValidation") or {}
        if checks.get("status") == "validated" and not checks.get("stale"):
            return
        time.sleep(10)
    print("⚠️  Staging does not show the result of its checks yet.", file=sys.stderr)


def _hold_culprits(repo: str, report_path: str, staged: Sequence[Dict[str, Any]]) -> bool:
    """Leave out the PRs that fail on their own. Returns whether there were any.

    Without a report the deploy stopped before the game checks, so the unit tests are run instead.
    """
    report = Path(report_path)
    result = json.loads(report.read_text(encoding="utf-8")) if report.exists() else None
    if not staged or (result and result.get("ok")):
        return False
    games = result.get("failedGames") or [] if result else None  # [] means the checks outside the games failed
    what = "the unit tests fail" if games is None else "these games fail their checks" if games else "the site checks fail"
    found = _isolate(games, staged)
    if not found["mainPasses"]:
        print("The same checks also fail on main alone, so no PR is held. File an issue.")
    elif not found["culprits"]:
        print("No PR fails on its own, so no PR is held.")
    else:
        cmd_hold(argparse.Namespace(
            repo=repo, prs=",".join(map(str, found["culprits"])), report=report_path if games else "",
            reason=f"With only this PR added to main, {what}.",
            # The commits that were tested, not a fix that was pushed in the meantime.
            shas={p["number"]: p["headSha"] for p in staged},
        ))
    return bool(found["mainPasses"] and found["culprits"])


def _isolate(games: Optional[Sequence[str]], suspects: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Run the failed games against main alone, then against main plus each suspect alone.

    `games` None runs the unit tests instead.
    """

    def passes(prs: Sequence[Dict[str, Any]]) -> Optional[bool]:
        with support.combined_build(prs, "isolate") as build:
            if build["conflicts"]:
                return None
            if games is None:
                cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
            else:
                # A game that only one PR adds does not exist on main or in the other PRs.
                known = [g for g in games if _has_game(build["path"], g)]
                if games and not known:
                    return True
                cmd = [sys.executable, "scripts/validate_gameplay.py", "--in-process"]
                if known:
                    cmd += ["--games", ",".join(known)]
            return _run_from_build(cmd, build["path"], capture=True) == 0

    if not passes([]):
        return {"mainPasses": False, "culprits": [], "cleared": []}
    results = {pr["number"]: passes([pr]) for pr in suspects}
    return {
        "mainPasses": True,
        "culprits": [n for n, ok in results.items() if ok is False],
        "cleared": [n for n, ok in results.items() if ok],
    }


def _run_from_build(cmd: Sequence[str], path: Path, capture: bool = False) -> int:
    """Run Python code from PRs. On GitHub it runs in a container, away from the login and the token."""
    if os.environ.get("STAGING_IMAGE") or os.environ.get("TEST_IN_CONTAINER"):
        cmd = [
            "docker", "run", "--rm", "--init", "--volume", f"{path}:/build:ro", "--workdir", "/build",
            "--env", "PYTHONDONTWRITEBYTECODE=1", "--env", "STAGING_URL=", "--env", "ARCADE_DATA_DIR=/tmp/data",
            "python:3.12", "python3", *cmd[1:],
        ]
    return _run(cmd, cwd=path, check=False, capture=capture, env={"GH_TOKEN": "", "STAGING_URL": ""}).returncode


def _has_game(path: Path, game_id: str) -> bool:
    return _run(["git", "grep", "-qwF", "-e", game_id, "--", "server"], cwd=path, check=False, capture=True).returncode == 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    rep_path = Path(args.report)
    if not rep_path.exists():
        print(f"Report file not found: {rep_path}", file=sys.stderr)
        return 2
    report = json.loads(rep_path.read_text(encoding="utf-8"))
    pr_nums = _parse_int_list(args.prs) if args.prs else [int(n) for n in (report.get("stagedPrNumbers") or []) if int(n) > 0]
    if not pr_nums:
        print("No staged PR numbers found in report or --prs.")
        return 0

    pr_details = []
    for num in pr_nums:
        try:
            files = [f["filename"] for f in support.gh_list(f"repos/{args.repo}/pulls/{num}/files")]
            pr_details.append({**support.get_pr(args.repo, num), "files": files})
        except PipelineError as exc:
            print(f"⚠️  Could not inspect PR #{num}: {exc}", file=sys.stderr)

    diag = attribute_failures_to_prs(report, pr_details)
    if args.isolate:
        # File overlap is only a hint, so when it finds nobody, test every PR.
        suspects = diag["suspectPrNumbers"] or pr_nums
        diag["isolation"] = _isolate(report.get("failedGames") or [], [p for p in pr_details if p["number"] in suspects])
    if args.json:
        print(json.dumps(diag, indent=2))
        return 0

    print(f"Failed areas: {', '.join(diag['failedAreas']) or 'none'}")
    for pr in diag["rankedPrs"]:
        matched = ", ".join(pr["reasons"][:4]) or "no direct file overlap"
        print(f"  PR #{pr['number']:<4} [{pr['confidence'].upper():<6} score={pr['score']:<2}] {pr['title']} — {matched}")
    iso = diag.get("isolation")
    if iso and not iso["mainPasses"]:
        print("The failed games also fail on main alone. No PR is to blame: file an issue and leave the PRs as they are.")
    elif iso:
        print(f"Proven alone: broken by {iso['culprits'] or 'none'}, cleared {iso['cleared'] or 'none'}")
    else:
        print("File overlap is only a hint. Prove it before rejecting anything:")
        print(f"  python3 scripts/release_pipeline.py diagnose --report {rep_path} --isolate")
    return 0


def _report_summary(report_path: str) -> str:
    if not report_path or not Path(report_path).exists():
        return ""
    rep = json.loads(Path(report_path).read_text(encoding="utf-8"))
    lines = [f"- **Failed games:** {', '.join(rep['failedGames'])}"] if rep.get("failedGames") else []
    failed = [c for c in (rep.get("checks") or []) if not c.get("passed")]
    lines += [f"- `[{c.get('game')}] {c.get('name')}`: {c.get('detail')}" for c in failed[:6]]
    return "\n\n**Failed checks:**\n" + "\n".join(lines) if lines else ""


def _claim_owner_of(repo: str, issues: Sequence[int]) -> str:
    owners = set()
    for num in issues:
        issue = support.gh_api(f"repos/{repo}/issues/{num}")
        owners.add(issue_claim(issue.get("labels"), issue.get("assignees") or [])["owner"])
    owners.discard("")
    return ",".join(sorted(owners))


def cmd_hold(args: argparse.Namespace) -> int:
    """Leave a PR's current commit out of Staging. Works for anyone's PR because it takes nothing away."""
    numbers = _parse_int_list(args.prs)
    if not numbers or len(args.reason.strip()) < 3:
        raise PipelineError("hold needs --prs and a --reason")
    details = _report_summary(args.report)
    for num in numbers:
        sha = getattr(args, "shas", {}).get(num) or support.get_pr(args.repo, num)["headSha"]
        support.add_comment(
            args.repo, num,
            f"<!-- staging-hold:{sha} -->\n### Left out of Staging\n\n{args.reason.strip()}{details}\n\n"
            f"Commit `{sha[:7]}` stays out. Push a fix and the new commit is picked up automatically.",
        )
        print(f"⏸️  PR #{num} left out of Staging at {sha[:7]}")
    # The Staging workflow has no access to Production's queue. That is safe: a held commit
    # leaves Staging, and only commits on Staging can be published.
    for bucket in (PROD_BUCKET, STAGING_BUCKET):
        with contextlib.suppress(PipelineError):
            support.remove_approvals(bucket, {n: "" for n in numbers})
    return 0


def _to_verify(repo: str) -> List[Dict[str, Any]]:
    """PRs on Staging whose game checks passed and that no agent has validated yet."""
    staging = _health(STAGING_URL)
    checks = staging.get("gameplayValidation") or {}
    if checks.get("status") != "validated" or not checks.get("ok") or checks.get("stale"):
        return []
    out = []
    for num, sha in _as_sha_map(staging.get("stagedPrs")).items():
        pr = support.get_pr(repo, num)
        if pr["state"] == "open" and pr["headSha"] == sha and not staging_verification(support.list_comments(repo, num), sha):
            out.append({
                "number": num, "sha": sha, "title": pr["title"], "branch": pr["headRefName"],
                "issues": declared_issue_numbers(pr["title"], pr["body"]),
            })
    return out


def cmd_verify(args: argparse.Namespace) -> int:
    waiting = _to_verify(args.repo)
    if not args.prs:
        if args.json:
            print(json.dumps({"prs": waiting}, indent=2))
        else:
            print("\n".join(f"  PR #{p['number']} for {p['issues']}: {p['title']}" for p in waiting) or "No PRs are waiting for validation.")
        return 0
    team, notes = _need_owner(args), args.notes.strip()
    if team not in TEAMS:
        raise PipelineError(f"Only a team can record a validation: {', '.join(TEAMS)}")
    if args.passed == args.failed or len(notes) < 20:
        raise PipelineError("verify needs --passed or --failed, and --notes saying what you tried and what you saw")
    numbers = _parse_int_list(args.prs)
    found = {p["number"]: p for p in waiting}
    missing = [n for n in numbers if n not in found]
    if missing:
        raise PipelineError(f"These PRs are not waiting for validation on Staging: {missing}")
    result = "passed" if args.passed else "failed"
    changed = [n for n in numbers if args.sha and args.sha != found[n]["sha"]]
    if changed:
        raise PipelineError(f"PRs {changed} changed while they were validated. Validate the new commits")
    for num in numbers:
        pr = found[num]
        _post_verification(args.repo, pr, team, result, notes)
        print(f"✅ PR #{num} is ready for Admin to review" if args.passed else f"↩️  PR #{num} goes back to its team")
    return 0


def _post_verification(repo: str, pr: Dict[str, Any], team: str, result: str, notes: str) -> None:
    num, sha, notes = pr["number"], pr["sha"], notes.replace("<!--", "")
    if result == "passed":
        body = f"<!-- staging-verified:{sha} -->\n### Validated on Staging by {TEAMS[team]}\n\n{notes}"
    else:
        body = (
            f"<!-- staging-hold:{sha} -->\n{VERIFY_FAILED_MARK}\n### Does not do what the issue asked for yet\n\n"
            f"Checked by {TEAMS[team]}.\n\n{notes}\n\n"
            f"Commit `{sha[:7]}` stays out of Staging. Push a fix to this PR and it is checked again."
        )
        if any(VERIFY_FAILED_MARK in str(c.get("body") or "") for c in support.list_comments(repo, num)):
            for issue in pr["issues"]:
                support.add_labels(repo, issue, [NEEDS_HUMAN_LABEL])
    support.add_comment(repo, num, body)


def cmd_reject(args: argparse.Namespace) -> int:
    numbers = _parse_int_list(args.prs)
    reason = args.reason.strip()
    if not numbers or len(reason) < 3:
        raise PipelineError("reject needs --prs and a clear --reason")
    team = _owner(args)
    if not team and not args.as_admin:
        raise PipelineError("Set CWC_TEAM to reject your own PRs, or pass --as-admin when Admin asked for it")
    details = _report_summary(args.report)

    targets = []
    for num in numbers:
        pr = support.get_pr(args.repo, num)
        if pr["merged"]:
            raise PipelineError(f"PR #{num} is already merged")
        issues = linked_issue_numbers(pr["headRefName"], pr["title"], pr["body"])
        owner = _claim_owner_of(args.repo, issues)
        if not args.as_admin and owner != team:
            raise PipelineError(
                f"PR #{num} is not yours (claimed by {owner or 'nobody'}). Use `hold` to leave it out of Staging instead"
            )
        targets.append((pr, issues, owner))

    for pr, issues, owner in targets:
        num = pr["number"]
        by_builder = pr["authorAssociation"].upper() in WRITE_ASSOCIATIONS and (not owner or owner in TEAMS)
        close = by_builder and not args.keep_open
        for issue in issues:
            earlier = sum("Rejected on Staging" in str(c.get("body") or "") for c in support.list_comments(args.repo, issue))
            escalate = earlier + 1 >= MAX_AUTO_REWORK_ATTEMPTS
            support.gh_api(f"repos/{args.repo}/issues/{issue}", "PATCH", {"state": "open"})
            support.add_labels(args.repo, issue, ["prioritized", "needs-rework"] + ([NEEDS_HUMAN_LABEL] if escalate else []))
            support.add_comment(
                args.repo, issue,
                f"### 🔁 Rejected on Staging (PR #{num})\n\n**What to fix:**\n{reason}{details}"
                + (f"\n\nThis is rejection {earlier + 1}, so it waits for Admin (`{NEEDS_HUMAN_LABEL}`)." if escalate else ""),
            )
        if not issues:
            print(f"⚠️  PR #{num} links no issue, so nothing was sent back for rework", file=sys.stderr)
        support.add_labels(args.repo, num, ["needs-rework"] + (["release-rejected"] if close else []))
        marker = "" if close else f"<!-- staging-hold:{pr['headSha']} -->\n"
        support.add_comment(
            args.repo, num,
            f"{marker}### ❌ Rejected on Staging\n\n**What to fix:**\n{reason}{details}\n\n"
            + ("The fix will come in a new PR." if close else "This PR stays open. Push a fix and the new commit is picked up automatically."),
        )
        if close:
            support.gh_api(f"repos/{args.repo}/pulls/{num}", "PATCH", {"state": "closed"})
            if pr["sameRepo"] and pr["headRefName"].startswith(("fix/", "rework/")):
                support.delete_branch(args.repo, pr["headRefName"])
        print(f"  ❌ Rejected PR #{num} ({'closed' if close else 'kept open'}), issues sent back: {issues or 'none'}")

    support.remove_approvals(PROD_BUCKET, {n: "" for n in numbers})
    support.remove_approvals(STAGING_BUCKET, {n: "" for n in numbers})
    if args.redeploy_staging:
        return cmd_stage(argparse.Namespace(
            repo=args.repo, team=args.team or "admin", report="", hold_culprits=False, force=False, now=True,
            skip_unit_tests=False, skip_gameplay_tests=False,
        ))
    return 0


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------


def _read_release_status() -> Dict[str, Any]:
    return support.gcs_read(RELEASE_STATUS)[0] or {"state": "idle", "paused": False}


def _write_release_status(state: str, prs: Sequence[Dict[str, Any]], paused: bool = False, message: str = "", git_sha: str = "") -> None:
    support.gcs_write(RELEASE_STATUS, {
        "state": state,
        "paused": paused,
        "message": message,
        "prs": [{"number": p["number"], "sha": p["headSha"]} for p in prs],
        "gitSha": git_sha,
        "updatedAt": int(time.time() * 1000),
    })


def check_approvals(
    approvals: Sequence[Dict[str, Any]],
    prs_by_number: Dict[int, Dict[str, Any]],
    claims: Dict[int, Dict[str, Any]],
    staged: Dict[int, str],
    last_release: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Sort approvals into publish / drop / wait / merged. Only the exact approved commit is ever published."""
    last = last_release or {}
    failed = {int(p["number"]): p["sha"] for p in (last.get("prs") or [])} if last.get("state") == "failed" else {}
    out: Dict[str, List[Dict[str, Any]]] = {"publish": [], "drop": [], "wait": [], "merged": []}
    for approval in approvals:
        num, sha = int(approval["number"]), str(approval.get("sha") or "")
        pr = prs_by_number[num]
        declared = declared_issue_numbers(pr["title"], pr["body"])
        entry = {**pr, "approvedSha": sha, "issues": declared}
        _, problems = pr_claim_problems(declared, claims, pr["author"]["login"], pr["authorAssociation"])
        blocked = {n.lower() for n in label_names(pr["labels"])} & EXCLUDED_STAGE_LABELS
        reason = ""
        if pr["merged"]:
            out["merged"].append(entry)
            continue
        if pr["state"] != "open":
            reason = "the PR is closed"
        elif pr["isDraft"]:
            reason = "the PR is a draft"
        elif pr["baseRefName"] != "main":
            reason = "the PR does not target main"
        elif blocked:
            reason = f"it has the label {', '.join(sorted(blocked))}"
        elif not sha:
            reason = "the approval does not say which commit was reviewed"
        elif sha != pr["headSha"]:
            reason = f"new commits arrived after `{sha[:7]}` was approved"
        elif failed.get(num) == sha and int(approval.get("approvedAt") or 0) <= int(last.get("updatedAt") or 0):
            reason = "this commit was in the last failed release"
        elif problems:
            reason = "; ".join(problems)
        if reason:
            out["drop"].append({**entry, "reason": reason})
        elif staged.get(num) != sha:
            out["wait"].append({**entry, "reason": "Staging does not have this commit right now"})
        else:
            out["publish"].append(entry)
    return out


def _drop_from_release(repo: str, prs: Sequence[Dict[str, Any]]) -> None:
    for pr in prs:
        print(f"   ⏭️  PR #{pr['number']} taken off the publish queue: {pr['reason']}")
        support.add_comment(
            repo, pr["number"],
            f"Taken off the publish queue because {pr['reason']}. Admin can mark it again after reviewing it on Staging.",
        )
    _clear_queue(prs)


def _clear_queue(prs: Sequence[Dict[str, Any]]) -> None:
    shas = {p["number"]: p["approvedSha"] for p in prs}
    if shas:
        support.remove_approvals(PROD_BUCKET, shas)
        # Staging's copy is not used for publishing, and the Publish workflow has no access to it.
        with contextlib.suppress(PipelineError):
            support.remove_approvals(STAGING_BUCKET, shas)


def cmd_promote(args: argparse.Namespace) -> int:
    publisher = PUBLISHERS.get(_owner(args))
    if not publisher:
        raise PipelineError("Only the publish workflow, or Team Ginger as its backup, publishes to Production")
    if args.dry_run:
        return _promote(args)
    with support.deploy_lock(PRODUCTION_LOCK, publisher, "Production"):
        code = _promote(args)
    if code == 0 and not args.no_stage:
        print("\n🔄 Refreshing Staging with the remaining PRs...")
        with contextlib.suppress(LockBusy):
            cmd_stage(argparse.Namespace(
                repo=args.repo, team=args.team, report="", hold_culprits=False, force=False, now=True, skip_unit_tests=True, skip_gameplay_tests=False,
            ))
    return code


def _sort_approvals(
    repo: str, approvals: Sequence[Dict[str, Any]], staging: Dict[str, Any], last: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    issues = {int(i["number"]): i for i in support.list_open_issues(repo)}
    return check_approvals(
        approvals,
        {int(a["number"]): support.get_pr(repo, int(a["number"])) for a in approvals},
        {n: issue_claim(i.get("labels"), i.get("assignees") or []) for n, i in issues.items()},
        _as_sha_map(staging.get("stagedPrs")),
        last,
    )


def _tree(path: Path) -> str:
    return _run(["git", "rev-parse", "HEAD^{tree}"], cwd=path, capture=True).stdout.strip()


def cmd_test_release(args: argparse.Namespace) -> int:
    """Test what `promote` would publish now. Reads public pages only, so it can run without a login."""
    result = {"tree": "", "passed": ""}
    production = _fetch_json(f"{PRODUCTION_URL}/api/health")
    release = production.get("release") or {}
    approvals = production.get("adminApprovals") or []
    if release.get("paused"):
        print("Publishing is paused.")
    elif release.get("state") == "publishing":
        if time.time() - int(release.get("updatedAt") or 0) / 1000 > support.LOCK_TTL_SECONDS:
            print("That release stopped halfway. `promote` pauses publishing and tells Admin.")
            result["tree"] = "stopped"
        else:
            print("Another release is running.")
    elif not approvals:
        print("No PRs are marked for publishing.")
    else:
        staging = _fetch_json(f"{STAGING_URL}/api/health")
        checks = staging.get("gameplayValidation") or {}
        found = _sort_approvals(args.repo, approvals, staging)
        for pr in found["wait"]:
            print(f"   ⏳ PR #{pr['number']} waits: {pr['reason']}")
        if checks.get("status") != "validated" or not checks.get("ok") or checks.get("stale"):
            print("Staging has not passed its checks yet, so nothing is published.")
            found = {**found, "publish": [], "drop": [], "merged": []}
        with support.combined_build(found["publish"], "release-test") as build:
            if found["publish"] or found["drop"] or found["merged"]:
                result["tree"] = _tree(build["path"])
            if build["included"]:
                print(f"🧪 Testing {_csv(build['included'])} on main {build['baseSha'][:7]}")
                code = _run_from_build([sys.executable, "-m", "unittest", "discover", "-s", "tests"], build["path"])
                result["passed"] = "true" if code == 0 else "false"
    if args.output:
        with open(args.output, "a", encoding="utf-8") as fh:
            fh.writelines(f"{key}={value}\n" for key, value in result.items())
    return 0


def _promote(args: argparse.Namespace) -> int:
    repo = args.repo
    last = _read_release_status()
    if last.get("paused"):
        print(f"⏸️  Publishing is paused: {last.get('message')}\n   Admin can resume it in {PRODUCTION_URL}/admin#releases.", file=sys.stderr)
        return 1
    if last.get("state") == "publishing":
        # We hold the lock, so the run that wrote this died halfway.
        message = "The last release stopped halfway. Check that Production and main match before resuming."
        if not args.dry_run:
            support.gcs_write(RELEASE_STATUS, {**last, "state": "failed", "paused": True, "message": message})
        print(f"❌ {message}", file=sys.stderr)
        return 1

    queue = support.gcs_read(f"{PROD_BUCKET}/promotion_approval.json")[0] or {}
    approvals = [
        p for p in (queue.get("approvedPrs") or []) if isinstance(p, dict) and int(p.get("number") or 0) > 0
    ] if queue.get("status") == "approved" else []
    if args.prs:
        wanted = set(_parse_int_list(args.prs))
        not_approved = sorted(wanted - {int(p["number"]) for p in approvals})
        if not_approved:
            raise PipelineError(f"Admin has not marked these PRs for publishing: {not_approved}")
        approvals = [p for p in approvals if int(p["number"]) in wanted]
    if not approvals:
        print("No PRs are marked for publishing.")
        return 0 if args.dry_run or args.tested_tree else 1

    # Anyone with Cloud access can write to the queue file. Only Production can tell which entries
    # Admin made in the admin view.
    confirmed = _as_sha_map(_fetch_json(f"{PRODUCTION_URL}/api/health").get("adminApprovals"))
    unconfirmed = [int(p["number"]) for p in approvals if not p.get("sha") or confirmed.get(int(p["number"])) != p["sha"]]
    if unconfirmed:
        print(
            f"❌ PRs {unconfirmed} are in the queue, but Production has no approval from the admin view for them. "
            f"Nothing was published. Admin can mark them in {PRODUCTION_URL}/admin#releases.",
            file=sys.stderr,
        )
        return 1

    staging = _fetch_json(f"{STAGING_URL}/api/health")
    checks = staging.get("gameplayValidation") or {}
    if checks.get("status") != "validated" or not checks.get("ok") or checks.get("stale"):
        print(f"❌ Staging has not passed its checks (failed games: {checks.get('failedGames') or 'none recorded'}). Nothing was published.", file=sys.stderr)
        return 1

    sorted_out = _sort_approvals(repo, approvals, staging, last)
    for pr in sorted_out["wait"]:
        print(f"   ⏳ PR #{pr['number']} waits: {pr['reason']}")
    if args.dry_run:
        for pr in sorted_out["drop"]:
            print(f"   ⏭️  Would take PR #{pr['number']} off the queue: {pr['reason']}")
        print(f"[DRY RUN] Would publish PRs {[p['number'] for p in sorted_out['publish']]}")
        return 0
    _clear_queue(sorted_out["merged"])
    _drop_from_release(repo, sorted_out["drop"])
    if not sorted_out["publish"]:
        print("Nothing to publish.")
        return 0 if sorted_out["merged"] or sorted_out["drop"] else 1

    with support.combined_build(sorted_out["publish"], "release") as build:
        if build["conflicts"]:
            _drop_from_release(repo, [{**p, "reason": p["details"][0]} for p in build["conflicts"]])
        prs = build["included"]
        if not prs:
            print("Nothing to publish.")
            return 0
        if args.tested_tree and args.tested_tree != _tree(build["path"]):
            print("main or the approvals changed after the tests ran, so nothing was published. The next run tests again.")
            return EXIT_BUSY
        if args.tests_failed:
            return _release_failed(repo, prs, 1, build["sha"])
        _write_release_status("publishing", prs, git_sha=build["sha"])
        print(f"🚀 Publishing {_csv(prs)} on main {build['baseSha'][:7]}")
        cmd = [
            str(REPO_ROOT / "scripts" / "deploy_blue_green.sh"),
            "--source", str(build["path"]), "--expect-main", build["baseSha"],
        ]
        if args.wait:
            cmd.append("--wait")
        if args.tested_tree:
            cmd.append("--skip-tests")
        code = _run(cmd, check=False, env={"CWC_PRODUCTION_LOCK": "held"}).returncode
        if code != 0:
            return _release_failed(repo, prs, code, build["sha"])

        # Live and healthy. Only now does main move, to exactly the commit that is live.
        pushed = _run(["git", "push", "origin", f"{build['sha']}:refs/heads/main"], check=False)
        if pushed.returncode != 0:
            branch = f"live-{build['sha'][:7]}"
            _run(["git", "branch", "-f", branch, build["sha"]], check=False)
            kept = _run(["git", "push", "origin", f"{build['sha']}:refs/heads/{branch}"], check=False)
            message = (
                f"Production is live and healthy on {build['sha'][:7]}, but main could not be moved to it. "
                f"The commit is kept {'on GitHub' if kept.returncode == 0 else 'on the machine that published it'} as branch {branch}."
            )
            _write_release_status("published", prs, paused=True, message=message, git_sha=build["sha"])
            _clear_queue(prs)
            print(f"❌ {message}", file=sys.stderr)
            return 1
        _write_release_status("published", prs, git_sha=build["sha"])
        _clear_queue(prs)

    for pr in prs:
        # Housekeeping only: the release itself is already complete.
        try:
            support.add_comment(repo, pr["number"], f"🚀 Published to {PRODUCTION_URL} in `{build['sha'][:7]}`.")
            for issue in pr["issues"]:
                support.gh_api(f"repos/{repo}/issues/{issue}", "PATCH", {"state": "closed", "state_reason": "completed"})
            if pr["sameRepo"] and pr["headRefName"].startswith(("fix/", "rework/")):
                support.delete_branch(repo, pr["headRefName"])
        except PipelineError as exc:
            print(f"⚠️  Clean-up for PR #{pr['number']}: {exc}", file=sys.stderr)
    print(f"\n🎉 Published {', '.join('#' + str(p['number']) for p in prs)}")
    return 0


def _release_failed(repo: str, prs: Sequence[Dict[str, Any]], code: int, git_sha: str) -> int:
    killed = code < 0 or code >= 128  # by a signal, perhaps after the switch
    message = "The release was stopped halfway. Check that Production and main match before resuming." if killed else {
        EXIT_ROLLED_BACK: "The release failed its checks after going live, so the previous version was restored.",
        EXIT_ROLLBACK_FAILED: "The release failed after going live AND the previous version could not be restored. Production needs attention now.",
    }.get(code, "The release failed its checks before going live. Players were not affected.")
    _write_release_status("failed", prs, paused=killed or code in (EXIT_ROLLED_BACK, EXIT_ROLLBACK_FAILED), message=message, git_sha=git_sha)
    _clear_queue(prs)
    for pr in prs:
        with contextlib.suppress(PipelineError):
            support.add_comment(
                repo, pr["number"],
                f"{message} It was released together with {', '.join('#' + str(p['number']) for p in prs)}. "
                "main was not changed, and Admin has to mark this PR again before another attempt.",
            )
    print(f"❌ {message}", file=sys.stderr)
    return 1


def cmd_resume_publishing(_args: argparse.Namespace) -> int:
    support.gcs_write(RELEASE_STATUS, {**_read_release_status(), "paused": False, "updatedAt": int(time.time() * 1000)})
    print("Publishing is on again.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    issues = support.list_open_issues(args.repo)
    prs = support.list_open_prs(args.repo)
    ready_issues = select_issues_for_parallel_fix(issues, prs, max_parallel=args.max_parallel, team=_owner(args))
    comments = {p["number"]: support.list_comments(args.repo, p["number"]) for p in prs}
    support.find_failed_tests(args.repo, prs)
    ready, left_out = support.screen_prs(prs, {int(i["number"]): i for i in issues}, comments)
    staging, prod = _health(STAGING_URL), _health(PRODUCTION_URL)
    state = _staging_state(args.repo, ready, staging)
    waiting_for = release_wait(state, ready, staging) if staging and state["needsSync"] else ""
    out = {
        "releaseWait": waiting_for,
        "readyIssues": ready_issues,
        "readyIssueCount": len(ready_issues),
        "stageablePrNumbers": [p["number"] for p in ready],
        "excludedPrNumbers": [p["number"] for p in left_out],
        "leftOut": [{"number": p["number"], "reason": p["reason"], "details": p["details"]} for p in left_out],
        "stagingNeedsSync": state.pop("needsSync"),
        **state,
        "staging": {
            "reachable": bool(staging),
            "revision": staging.get("revision", ""),
            "stagedPrs": staging.get("stagedPrs") or [],
            "stagedPrNumbers": staging.get("stagedPrNumbers") or [],
            "gameplayValidation": staging.get("gameplayValidation"),
        },
        "production": {
            "reachable": bool(prod),
            "revision": prod.get("revision", ""),
            "promotionPending": bool(prod.get("promotionPending")),
            "promotionPrNumbers": prod.get("promotionPrNumbers") or [],
            "release": prod.get("release") or {},
            "activeRooms": int(prod.get("activeRooms") or 0),
        },
    }
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print(f"Issues ready:   {[i['number'] for i in ready_issues]}")
    print(f"PRs ready:      {out['stageablePrNumbers']}")
    for pr in left_out:
        print(f"  left out #{pr['number']}: {'; '.join(pr['details'])}")
    print(f"Staging:        PRs {out['staging']['stagedPrNumbers']}, needs deploy: {out['stagingNeedsSync']}, checks passed: {out['validationOk']}")
    if waiting_for:
        print(f"                {waiting_for}")
    rel = out["production"]["release"]
    print(f"Production:     marked for publishing {out['production']['promotionPrNumbers']}, last release: {rel.get('state') or 'unknown'}{' (PAUSED)' if rel.get('paused') else ''}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Chilling with Chai release pipeline.")
    parser.add_argument("--repo", default=DEFAULT_REPO, help=f"GitHub repo (default: {DEFAULT_REPO})")
    parser.add_argument("--team", default=os.environ.get("CWC_TEAM", ""), help="masala, ginger or cardamom (default: $CWC_TEAM)")
    sub = parser.add_subparsers(dest="command", required=True)

    for name, func, text in (
        ("plan-fixes", cmd_plan_fixes, "List issues this team may work on"),
        ("prepare-worktrees", cmd_prepare_worktrees, "Claim issues and create a worktree for each"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--max-parallel", type=int, default=3)
        p.add_argument("--issues", default="", help="Only these issue numbers (comma-separated)")
        p.add_argument("--json", action="store_true")
        p.set_defaults(func=func)

    p_clean = sub.add_parser("cleanup-worktrees", help="Remove .worktrees/issue-* directories")
    p_clean.set_defaults(func=cmd_cleanup_worktrees)

    p_claim = sub.add_parser("claim", help="Claim issues for this team")
    p_claim.add_argument("--issues", required=True)
    p_claim.add_argument("--branch", default="", help="Branch the work happens on (default: fix/issue-N)")
    p_claim.add_argument("--files", default="", help="Files you expect to change")
    p_claim.add_argument("--as-person", action="store_true", help="The name is a GitHub login, not a team")
    p_claim.add_argument("--max-open", type=int, default=0, help="Refuse when this many open issues are already held")
    p_claim.set_defaults(func=cmd_claim)

    p_rel = sub.add_parser("release-claim", help="Give up a claim when the work is dropped")
    p_rel.add_argument("--issues", required=True)
    p_rel.add_argument("--reason", default="")
    p_rel.add_argument("--as-admin", action="store_true", help="Release someone else's claim because Admin asked")
    p_rel.set_defaults(func=cmd_release_claim)

    for name, text in (("pause", "Keep the claim and come back later"), ("resume", "Continue a paused claim")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--issues", required=True)
        p.set_defaults(func=cmd_pause)

    p_val = sub.add_parser("validate", help="Run the multiplayer gameplay checks")
    p_val.add_argument("--target", choices=("staging", "prod", "local", "in-process"), default="staging")
    p_val.add_argument("--base-url", default="")
    p_val.add_argument("--games", default="")
    p_val.add_argument("--report", default="")
    p_val.add_argument("--upload-receipt", action="store_true", help="Upload the result to the Staging bucket")
    p_val.add_argument("--json", action="store_true")
    p_val.set_defaults(func=cmd_validate)

    p_stage = sub.add_parser("stage", help="Put the next release on Staging: every ready PR, checked together")
    p_stage.add_argument("--force", action="store_true", help="Deploy even if nothing changed or someone is playing on Staging")
    p_stage.add_argument("--now", action="store_true", help="Add the waiting PRs even while the release on Staging is being reviewed")
    p_stage.add_argument("--skip-unit-tests", action="store_true")
    p_stage.add_argument("--skip-gameplay-tests", action="store_true")
    p_stage.add_argument("--report", default="")
    p_stage.add_argument("--hold-culprits", action="store_true", help="If games fail, leave out each PR proven to break them")
    p_stage.set_defaults(func=cmd_stage)

    p_diag = sub.add_parser("diagnose", help="Find which PR broke a check")
    p_diag.add_argument("--report", required=True, help="Path to a validate_gameplay.py JSON report")
    p_diag.add_argument("--prs", default="")
    p_diag.add_argument("--isolate", action="store_true", help="Re-run the failed games on main alone and on each suspect alone")
    p_diag.add_argument("--json", action="store_true")
    p_diag.set_defaults(func=cmd_diagnose)

    p_hold = sub.add_parser("hold", help="Leave a PR's current commit out of Staging")
    p_hold.add_argument("--prs", required=True)
    p_hold.add_argument("--reason", required=True)
    p_hold.add_argument("--report", default="")
    p_hold.set_defaults(func=cmd_hold)

    p_ver = sub.add_parser("verify", help="List PRs waiting for validation on Staging, or record the result")
    p_ver.add_argument("--prs", default="")
    p_ver.add_argument("--passed", action="store_true")
    p_ver.add_argument("--failed", action="store_true")
    p_ver.add_argument("--notes", default="", help="What you tried on Staging and what you saw")
    p_ver.add_argument("--sha", default="", help="Record the result only if this is still the commit on Staging")
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_issue = sub.add_parser("open-issue", help="Open an issue")
    p_issue.add_argument("--labels", default="")
    p_issue.set_defaults(func=cmd_open_issue)
    p_pr = sub.add_parser("open-pr", help="Open a PR to main for issues this team claimed")
    p_pr.add_argument("--head", required=True, help="The pushed branch")
    p_pr.add_argument("--draft", action="store_true")
    p_pr.set_defaults(func=cmd_open_pr)
    for p in (p_issue, p_pr):
        p.add_argument("--title", required=True)
        p.add_argument("--body", default="")
        p.add_argument("--body-file", default="")

    p_on = sub.add_parser("on-github", help="Only for the Team action workflow")
    p_on.set_defaults(func=cmd_on_github)

    p_rej = sub.add_parser("reject", help="Send your own PRs back for rework")
    p_rej.add_argument("--prs", required=True)
    p_rej.add_argument("--reason", required=True)
    p_rej.add_argument("--report", default="", help="Optional failed validate_gameplay.py JSON report")
    p_rej.add_argument("--as-admin", action="store_true", help="Reject any PR because Admin asked")
    p_rej.add_argument("--keep-open", action="store_true", help="Do not close the PR (contributors' PRs always stay open)")
    p_rej.add_argument("--redeploy-staging", action="store_true")
    p_rej.set_defaults(func=cmd_reject)

    p_test = sub.add_parser("test-release", help="Run the unit tests on what Admin approved")
    p_test.add_argument("--output", default="", help="File to add tree=... and passed=... to")
    p_test.set_defaults(func=cmd_test_release)

    p_prom = sub.add_parser("promote", help="Publish the commits Admin approved (Publisher only)")
    p_prom.add_argument("--prs", default="", help="Only these approved PRs (default: all approved)")
    p_prom.add_argument("--wait", action="store_true", help="Wait up to 10 minutes for live games to finish before switching")
    p_prom.add_argument("--dry-run", action="store_true")
    p_prom.add_argument("--tested-tree", default="", help="Publish only if the build is exactly what test-release tested")
    p_prom.add_argument("--tests-failed", action="store_true", help="test-release failed: take that build off the queue")
    p_prom.add_argument("--no-stage", action="store_true", help="Leave the Staging refresh to someone else")
    p_prom.set_defaults(func=cmd_promote)

    p_res = sub.add_parser("resume-publishing", help="Turn publishing back on after Admin has checked a failed release")
    p_res.set_defaults(func=cmd_resume_publishing)

    p_stat = sub.add_parser("status", help="Snapshot of issues, PRs, Staging and Production")
    p_stat.add_argument("--max-parallel", type=int, default=3)
    p_stat.add_argument("--json", action="store_true")
    p_stat.set_defaults(func=cmd_status)
    return parser


# These change issues, PRs or comments. They run in the Team action workflow, so the result looks the
# same whichever agent did the work.
GITHUB_COMMANDS = ("claim", "pause", "resume", "release-claim", "verify", "open-issue", "open-pr")
_OUTPUT_START, _OUTPUT_END = "--- output ---", "--- end of output ---"


def _runs_on_github(args: argparse.Namespace) -> bool:
    if os.environ.get("GITHUB_ACTIONS") == "true" or args.command not in GITHUB_COMMANDS:
        return False
    if args.command == "verify" and not args.prs:
        return False  # only lists what is waiting
    return not getattr(args, "as_admin", False) and not getattr(args, "as_person", False)


def _on_github(repo: str, team: str, command: str, command_args: Sequence[str]) -> Tuple[int, str]:
    """Run a command in the Team action workflow and wait for it. Returns its exit code and output."""
    run_id = uuid.uuid4().hex[:12]
    support.gh_api(
        f"repos/{repo}/actions/workflows/team.yml/dispatches", "POST",
        {"ref": "main", "inputs": {"team": team, "command": command, "args": json.dumps(list(command_args)), "id": run_id}},
    )
    for _ in range(60):
        time.sleep(3)
        runs = (support.gh_api(f"repos/{repo}/actions/workflows/team.yml/runs?per_page=30") or {}).get("workflow_runs") or []
        found = next((r for r in runs if f"[{run_id}]" in str(r.get("display_title"))), None)
        if found and found["status"] == "completed":
            job = support.gh_api(f"repos/{repo}/actions/runs/{found['id']}/jobs")["jobs"][0]["id"]
            log = _run(["gh", "api", f"repos/{repo}/actions/jobs/{job}/logs"], check=False, capture=True).stdout or ""
            lines = [line.partition("Z ")[2] for line in log.splitlines()]
            if _OUTPUT_START in lines and _OUTPUT_END in lines:
                lines = lines[lines.index(_OUTPUT_START) + 1 : lines.index(_OUTPUT_END)]
            else:
                lines = [f"See {found.get('html_url')}"]
            return (0 if found["conclusion"] == "success" else 1), "\n".join(lines)
    raise PipelineError(f"The {command} run did not finish in time. Look at the Team action runs in GitHub Actions before you try again")


def cmd_on_github(args: argparse.Namespace) -> int:
    """What the Team action workflow runs."""
    command, command_args = os.environ.get("COMMAND", ""), json.loads(os.environ.get("ARGS") or "[]")
    if os.environ.get("GITHUB_ACTIONS") != "true" or command not in GITHUB_COMMANDS or _need_owner(args) not in TEAMS:
        raise PipelineError("Only the Team action workflow uses this command")
    # Shortened names count too. A file would be one on GitHub's machine, never the caller's.
    if any(str(a).startswith(("--a", "--body-")) for a in command_args):
        raise PipelineError("Admin's options and files are not available here")
    print(_OUTPUT_START, flush=True)
    try:
        with contextlib.redirect_stderr(sys.stdout):
            return main(["--repo", args.repo, "--team", args.team, command, *map(str, command_args)])
    finally:
        print(_OUTPUT_END, flush=True)


# Credits that tools add on their own: "Generated with [Tool](link)", co-author and session lines, links to a session.
_TOOLS = r"(?:claude|anthropic|antigravity|gemini|copilot|codex|chatgpt|openai|cursor|windsurf|devin|aider)"
_CREDIT_LINE_RE = re.compile(
    r"(?:<\w+>|[\W_])*"
    r"(?:co-authored-by:.*"
    rf"|{_TOOLS}[\w-]*-session:.*"
    r"|(?:generated|created|made|written|built|opened|validated)\s+(?:by|with|using|in)\s+"
    rf"(?:\[[^\]]*\]\(https?://[^)]*\)|(?:the\s+)?{_TOOLS}\b(?:\s+\w+)?)"
    rf"|https?://(?:[\w-]+\.)*{_TOOLS}\.\w+\S*)"
    r"(?:</\w+>|[\W_])*",
    re.I,
)
_CREDIT_INLINE_RE = re.compile(r"<!--\s*claude-projects-attribution.*?-->|https?://claude\.ai/\S*?session_\w+", re.I | re.S)


def _without_credits(text: str) -> str:
    lines = _CREDIT_INLINE_RE.sub("", text).split("\n")
    kept = [line for line in lines if not _CREDIT_LINE_RE.fullmatch(line)]
    if len(kept) == len(lines) and "\n".join(lines) == text:
        return text
    return re.sub(r"\n---\s*\Z", "", "\n".join(kept).rstrip()).rstrip()


def _public_text(args: argparse.Namespace) -> str:
    text = _without_credits(args.body).strip()
    if not args.title.strip() or len(text) < 20:
        raise PipelineError("Give a --title and a --body or --body-file that explains it")
    return text + "\n"


def cmd_open_issue(args: argparse.Namespace) -> int:
    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    if any(x.lower() in PRIORITY_ORDER or x.lower().startswith("claimed:") for x in labels):
        raise PipelineError("Admin prioritizes issues, and `claim` adds the claim. Leave those labels out")
    issue = support.gh_api(
        f"repos/{args.repo}/issues", "POST",
        {"title": args.title.strip(), "body": _public_text(args), "labels": labels},
    )
    print(f"Opened issue #{issue['number']}: {issue.get('html_url')}")
    return 0


def cmd_open_pr(args: argparse.Namespace) -> int:
    owner, body = _need_owner(args), _public_text(args)
    issues = {int(i["number"]): i for i in support.list_open_issues(args.repo)}
    claims = {n: issue_claim(i.get("labels"), i.get("assignees") or []) for n, i in issues.items()}
    holder, problems = pr_claim_problems(declared_issue_numbers(args.title, body), claims, owner, "MEMBER")
    if problems or holder != owner:
        raise PipelineError("; ".join(problems) or f"its issues are claimed by {holder}, not by {owner}")
    pr = support.gh_api(
        f"repos/{args.repo}/pulls", "POST",
        {"title": args.title.strip(), "body": body, "head": args.head, "base": "main", "draft": args.draft},
    )
    print(f"Opened PR #{pr['number']}: {pr.get('html_url')}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "body_file", ""):
            args.body = Path(args.body_file).read_text(encoding="utf-8")
        for name in ("title", "body", "notes", "reason", "files"):
            if isinstance(getattr(args, name, None), str):
                setattr(args, name, _without_credits(getattr(args, name)))
        if _runs_on_github(args):
            command_args = argv[argv.index(args.command) + 1 :]
            if args.command in ("open-issue", "open-pr"):
                command_args = [f"--title={args.title}", f"--body={_public_text(args)}"] + (
                    [f"--labels={args.labels}"] if args.command == "open-issue"
                    else [f"--head={args.head}"] + (["--draft"] if args.draft else [])
                )
            elif args.command == "verify":  # the run log is public too
                command_args = [f"--prs={args.prs}", f"--notes={args.notes}", "--passed" if args.passed else "--failed"] + (
                    [f"--sha={args.sha}"] if args.sha else []
                )
                if args.passed == args.failed:
                    raise PipelineError("verify needs --passed or --failed")
            code, output = _on_github(args.repo, _need_owner(args), args.command, command_args)
            print(output)
            return code
        return int(args.func(args))
    except LockBusy as exc:
        print(f"⏳ {exc}", file=sys.stderr)
        return EXIT_BUSY
    except PipelineError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
