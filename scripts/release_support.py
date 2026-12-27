"""Building blocks for the release pipeline: GitHub access, issue claims, deploy locks,
shared state files and combined-build creation.

GitHub calls use the REST API through `gh api`, so every team's sign-in works the same way.
Standard library plus the git, gh and gcloud command line tools only.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.claims import (  # noqa: E402
    CLAIM_LABEL_PREFIX,
    PAUSED_LABEL,
    TEAMS,
    WRITE_ASSOCIATIONS,
    declared_issue_numbers,
    issue_claim,
    label_names,
    pr_association,
    pr_claim_problems,
    staging_marks,
)

PROJECT = "great-minds-party-8472"
STAGING_BUCKET = "gs://great-minds-party-8472-staging-data"
PROD_BUCKET = "gs://great-minds-party-8472-data"
STAGING_LOCK = f"{STAGING_BUCKET}/locks/staging.json"
PRODUCTION_LOCK = f"{PROD_BUCKET}/locks/production.json"
RELEASE_STATUS = f"{PROD_BUCKET}/release_status.json"
LOCK_TTL_SECONDS = 2 * 60 * 60

EXCLUDED_STAGE_LABELS = {"release-rejected", "do-not-stage"}

_ALLOW_RE = re.compile(r"^/allow-staging\s+([0-9a-f]{40})\s*$", re.I | re.M)
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class PipelineError(RuntimeError):
    """A step could not be completed; the message is safe to show as is."""


class GitHubError(PipelineError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def run(
    cmd: List[str],
    cwd: Optional[Path] = None,
    check: bool = True,
    capture: bool = False,
    stdin: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    full_env = {**os.environ, **(env or {})}
    if not full_env.get("CLOUDSDK_PYTHON") and os.access("/opt/homebrew/bin/python3.13", os.X_OK):
        full_env["CLOUDSDK_PYTHON"] = "/opt/homebrew/bin/python3.13"
    return subprocess.run(
        cmd,
        cwd=str(cwd or REPO_ROOT),
        env=full_env,
        check=check,
        text=True,
        input=stdin,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


# ---------------------------------------------------------------------------
# GitHub (REST only)
# ---------------------------------------------------------------------------


def gh_api(path: str, method: str = "GET", payload: Optional[Dict[str, Any]] = None) -> Any:
    cmd = ["gh", "api", "-X", method, path]
    if payload is not None:
        cmd += ["--input", "-"]
    res = run(cmd, check=False, capture=True, stdin=json.dumps(payload) if payload is not None else None)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        match = re.search(r"HTTP (\d{3})", err)
        raise GitHubError(f"GitHub {method} {path} failed: {err[:300]}", int(match.group(1)) if match else 0)
    out = (res.stdout or "").strip()
    return json.loads(out) if out else None


def gh_list(path: str) -> List[Dict[str, Any]]:
    """Read every page of a list endpoint."""
    sep = "&" if "?" in path else "?"
    items: List[Dict[str, Any]] = []
    page = 1
    while True:
        batch = gh_api(f"{path}{sep}per_page=100&page={page}") or []
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def normalize_pr(raw: Dict[str, Any], repo: str) -> Dict[str, Any]:
    head = raw.get("head") or {}
    return {
        "number": int(raw.get("number") or 0),
        "title": str(raw.get("title") or ""),
        "body": str(raw.get("body") or ""),
        "headRefName": str(head.get("ref") or ""),
        "headSha": str(head.get("sha") or ""),
        "sameRepo": str((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower(),
        "baseRefName": str((raw.get("base") or {}).get("ref") or ""),
        "author": {"login": str((raw.get("user") or {}).get("login") or "")},
        "authorAssociation": pr_association(raw),
        "isDraft": bool(raw.get("draft")),
        "state": str(raw.get("state") or ""),
        "merged": bool(raw.get("merged") or raw.get("merged_at")),
        "labels": raw.get("labels") or [],
        "url": str(raw.get("html_url") or ""),
    }


def list_open_prs(repo: str) -> List[Dict[str, Any]]:
    return [normalize_pr(p, repo) for p in gh_list(f"repos/{repo}/pulls?state=open")]


def get_pr(repo: str, number: int) -> Dict[str, Any]:
    return normalize_pr(gh_api(f"repos/{repo}/pulls/{number}") or {}, repo)


def list_open_issues(repo: str) -> List[Dict[str, Any]]:
    return [i for i in gh_list(f"repos/{repo}/issues?state=open") if "pull_request" not in i]


def list_comments(repo: str, number: int) -> List[Dict[str, Any]]:
    return gh_list(f"repos/{repo}/issues/{number}/comments")


def add_comment(repo: str, number: int, body: str) -> None:
    gh_api(f"repos/{repo}/issues/{number}/comments", "POST", {"body": body})


CLAIM_RELEASED_MARK = "<!-- claim-released -->"
CLAIM_SETTLE_SECONDS = 2.0
_CLAIM_MARK_RE = re.compile(r"<!-- claim:([\w-]+) -->")

LABEL_META: Dict[str, Tuple[str, str]] = {
    "release-rejected": ("b60205", "Excluded from Staging and Production until reworked"),
    "needs-rework": ("d93f0b", "Rejected on Staging, rework requested"),
    "prioritized": ("0e8a16", "Confirmed by Admin for fixing"),
    "needs-human": ("5319e7", "Rejected more than once, needs Admin review"),
    PAUSED_LABEL: ("c5def5", "Claimed, and the owner will come back to it"),
}


def add_labels(repo: str, number: int, names: Sequence[str]) -> None:
    for name in names:
        color, description = LABEL_META.get(name, ("1d76db", ""))
        if name.startswith(CLAIM_LABEL_PREFIX):
            owner = name[len(CLAIM_LABEL_PREFIX):]
            description = f"Claimed by {TEAMS.get(owner, '@' + owner)}"
        try:
            gh_api(f"repos/{repo}/labels", "POST", {"name": name, "color": color, "description": description})
        except GitHubError as exc:
            if exc.status != 422:  # 422 = the label already exists
                raise
    gh_api(f"repos/{repo}/issues/{number}/labels", "POST", {"labels": list(names)})


def remove_label(repo: str, number: int, name: str) -> None:
    with ignore_missing():
        gh_api(f"repos/{repo}/issues/{number}/labels/{urllib.parse.quote(name, safe='')}", "DELETE")


def delete_branch(repo: str, branch: str) -> None:
    with ignore_missing():
        gh_api(f"repos/{repo}/git/refs/heads/{urllib.parse.quote(branch, safe='/')}", "DELETE")


@contextlib.contextmanager
def ignore_missing() -> Iterator[None]:
    """Deleting something that is already gone is a success."""
    try:
        yield
    except GitHubError as exc:
        if exc.status not in (404, 422):
            raise


# ---------------------------------------------------------------------------
# Issue claims
# ---------------------------------------------------------------------------


def _active_claim_comments(repo: str, number: int) -> List[Dict[str, Any]]:
    """Claim comments since the last release, oldest first. Only builders and our own automation count."""
    active: List[Dict[str, Any]] = []
    for comment in sorted(list_comments(repo, number), key=lambda c: int(c["id"])):
        trusted = str(comment.get("author_association") or "").upper() in WRITE_ASSOCIATIONS
        if not trusted and (comment.get("user") or {}).get("login") != "github-actions[bot]":
            continue
        body = str(comment.get("body") or "")
        if CLAIM_RELEASED_MARK in body:
            active = []
        elif _CLAIM_MARK_RE.search(body):
            active.append(comment)
    return active


def claim_issue(repo: str, number: int, owner: str, work_branch: str = "", files: str = "") -> Tuple[bool, str]:
    """Claim an issue. If several callers try at once, the earliest claim comment wins."""

    def holder() -> Dict[str, Any]:
        issue = gh_api(f"repos/{repo}/issues/{number}")
        if issue.get("state") != "open" or "pull_request" in issue:
            return {"owner": "closed", "label": "nobody: it is not an open issue"}
        return issue_claim(issue.get("labels"), issue.get("assignees") or [])

    current = holder()
    if current["owner"] == owner:
        return True, f"Issue #{number} is already claimed by you."
    if current["owner"]:
        return False, f"Issue #{number} is held by {current['label']}."

    lines = [f"<!-- claim:{owner} -->\nClaimed by {TEAMS.get(owner, '@' + owner)}."]
    if work_branch:
        lines.append(f"Working branch: `{work_branch}`.")
    if files:
        lines.append(f"Expected files: {files}.")
    mine = gh_api(f"repos/{repo}/issues/{number}/comments", "POST", {"body": " ".join(lines)})["id"]

    def back_off(winner: str) -> Tuple[bool, str]:
        gh_api(f"repos/{repo}/issues/comments/{mine}", "DELETE")
        return False, f"Issue #{number} is held by {winner}."

    time.sleep(CLAIM_SETTLE_SECONDS)  # let a claim made at the same moment become visible
    first = _active_claim_comments(repo, number)[0]
    if first["id"] != mine:
        name = _CLAIM_MARK_RE.search(first["body"]).group(1)
        return back_off(TEAMS.get(name, f"@{name}"))
    label = f"{CLAIM_LABEL_PREFIX}{owner}"
    add_labels(repo, number, [label])
    # A person may have added a tag by hand in the same moment. People win.
    after = holder()
    if after["owner"] != owner:
        remove_label(repo, number, label)
        return back_off(after["label"])
    return True, f"Claimed issue #{number}."


def release_claim(repo: str, number: int, owner: str, as_admin: bool = False, reason: str = "") -> Tuple[bool, str]:
    issue = gh_api(f"repos/{repo}/issues/{number}")
    current = issue_claim(issue.get("labels"), issue.get("assignees") or [])
    if current["owner"] and current["owner"] != owner and not as_admin:
        return False, f"Issue #{number} is held by {current['label']}. Only they or Admin can release it."
    for name in label_names(issue.get("labels")):
        if name.lower().startswith(CLAIM_LABEL_PREFIX) or name.lower() == PAUSED_LABEL:
            remove_label(repo, number, name)
    if current["owner"] or _active_claim_comments(repo, number):
        who = f"Claim by {current['label']}" if current["owner"] else "Unfinished claim"
        add_comment(repo, number, f"{CLAIM_RELEASED_MARK}\n{who} released." + (f" {reason}" if reason else ""))
    return True, f"Released issue #{number}."


def set_paused(repo: str, number: int, owner: str, paused: bool) -> Tuple[bool, str]:
    issue = gh_api(f"repos/{repo}/issues/{number}")
    current = issue_claim(issue.get("labels"), issue.get("assignees") or [])
    if current["owner"] != owner:
        return False, f"Issue #{number} is not claimed by you."
    if paused:
        add_labels(repo, number, [PAUSED_LABEL])
    else:
        remove_label(repo, number, PAUSED_LABEL)
    return True, f"Issue #{number} {'paused, claim kept' if paused else 'resumed'}."


# ---------------------------------------------------------------------------
# Which PRs may go to Staging
# ---------------------------------------------------------------------------


def find_failed_tests(repo: str, prs: Sequence[Dict[str, Any]]) -> None:
    """Mark the PRs whose latest commit failed the Tests workflow. A run that is still going does not count."""
    failures = ("failure", "timed_out", "startup_failure")
    for pr in prs:
        try:
            runs = (gh_api(f"repos/{repo}/commits/{pr['headSha']}/check-runs?check_name=tests&filter=all") or {}).get("check_runs") or []
        except GitHubError:
            continue  # the tests run again on the combined build
        done = [
            r for r in runs
            if r.get("conclusion") in ("success", *failures) and (r.get("app") or {}).get("slug") == "github-actions"
        ]
        latest = max(done, key=lambda r: str(r.get("completed_at") or ""), default={})
        pr["testsFailed"] = latest.get("conclusion") in failures


def screen_prs(
    prs: Sequence[Dict[str, Any]],
    issues_by_number: Dict[int, Dict[str, Any]],
    comments_by_pr: Dict[int, List[Dict[str, Any]]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split open PRs into (ready for Staging, left out), oldest first.

    Each left-out PR gets `reason` (short code), `details` (sentences) and `notify`
    (whether its author needs to be told).
    """
    claims = {
        num: issue_claim(issue.get("labels"), issue.get("assignees") or [])
        for num, issue in issues_by_number.items()
    }
    ready: List[Dict[str, Any]] = []
    left_out: List[Dict[str, Any]] = []
    for pr in sorted(prs, key=lambda p: p["number"]):
        num, sha = pr["number"], pr["headSha"]
        declared = declared_issue_numbers(pr["title"], pr["body"])
        author = pr["author"]["login"]
        owner, problems = pr_claim_problems(declared, claims, author, pr["authorAssociation"])
        entry = {**pr, "issues": declared, "claimOwner": owner}
        comments = comments_by_pr.get(num) or []

        def skip(reason: str, details: Sequence[str] = (), notify: bool = False) -> None:
            left_out.append({**entry, "reason": reason, "details": list(details), "notify": notify})

        blocked = {n.lower() for n in label_names(pr["labels"])} & EXCLUDED_STAGE_LABELS
        if pr["baseRefName"] != "main":
            skip("base", ["it does not target main"])
        elif pr["isDraft"]:
            skip("draft", ["it is still a draft"])
        elif blocked:
            skip("label", [f"it has the label {', '.join(sorted(blocked))}"])
        elif problems:
            skip("claim", problems, notify=True)
        elif pr.get("testsFailed"):
            skip("tests", [f"its tests fail on GitHub at `{sha[:7]}`"], notify=True)
        elif any(
            ("hold", sha.lower()) in staging_marks(c) for c in comments
        ):
            skip("hold", ["this commit failed a check. A new commit makes it eligible again"])
        elif pr["authorAssociation"].upper() not in WRITE_ASSOCIATIONS and not any(
            sha.lower() in {m.lower() for m in _ALLOW_RE.findall(str(c.get("body") or ""))}
            for c in comments
            if str(c.get("author_association") or "").upper() == "OWNER"
        ):
            skip(
                "outside",
                ["it is from outside the project, so Team Masala checks the code before it runs on Staging. There is nothing you need to do"],
                notify=True,
            )
        else:
            ready.append(entry)
    return ready, left_out


def load_screened_prs(repo: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, List[Dict[str, Any]]]]:
    prs = list_open_prs(repo)
    issues = {int(i["number"]): i for i in list_open_issues(repo)} if prs else {}
    comments = {p["number"]: list_comments(repo, p["number"]) for p in prs}
    find_failed_tests(repo, prs)
    ready, left_out = screen_prs(prs, issues, comments)
    return ready, left_out, comments


def notify_left_out(repo: str, left_out: Sequence[Dict[str, Any]], comments: Dict[int, List[Dict[str, Any]]]) -> None:
    """Tell authors what is missing, once per distinct message."""
    for pr in left_out:
        if not pr.get("notify"):
            continue
        body = (
            "<!-- staging-check -->\nThis PR was left out of Staging because "
            + "; ".join(pr["details"])
            + ".\n\nIt will be picked up automatically once that is done."
        )
        earlier = [c for c in comments.get(pr["number"]) or [] if "<!-- staging-check -->" in str(c.get("body") or "")]
        if earlier and str(earlier[-1].get("body") or "").replace("\r\n", "\n").strip() == body.strip():
            continue
        add_comment(repo, pr["number"], body)


# ---------------------------------------------------------------------------
# Shared state in Cloud Storage
# ---------------------------------------------------------------------------


def gcs_generation(url: str) -> str:
    """Current generation of an object, or "0" when it does not exist."""
    res = run(
        ["gcloud", "storage", "objects", "describe", url, "--project", PROJECT, "--format=value(generation)"],
        check=False,
        capture=True,
    )
    if res.returncode == 0:
        return (res.stdout or "").strip()
    err = (res.stderr or "").lower()
    if "not found" in err or "404" in err or "matched no objects" in err:
        return "0"
    raise PipelineError(f"Could not read {url}: {(res.stderr or '').strip()[:300]}")


def gcs_read(url: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Return (JSON content or None, generation)."""
    generation = gcs_generation(url)
    if generation == "0":
        return None, "0"
    res = run(["gcloud", "storage", "cat", f"{url}#{generation}", "--project", PROJECT], check=False, capture=True)
    if res.returncode != 0:
        raise PipelineError(f"Could not read {url}: {(res.stderr or '').strip()[:300]}")
    try:
        data = json.loads(res.stdout or "")
    except ValueError as exc:
        raise PipelineError(f"{url} does not contain valid JSON") from exc
    return (data if isinstance(data, dict) else {}), generation


def gcs_write(url: str, data: Dict[str, Any], if_generation: Optional[str] = None) -> bool:
    """Write JSON. With `if_generation`, returns False when someone else changed the object first."""
    cmd = ["gcloud", "storage", "cp", "-", url, "--project", PROJECT, "--content-type", "application/json", "--quiet"]
    if if_generation is not None:
        cmd.append(f"--if-generation-match={if_generation}")
    res = run(cmd, check=False, capture=True, stdin=json.dumps(data, indent=2))
    if res.returncode == 0:
        return True
    if if_generation is not None and gcs_generation(url) != if_generation:
        return False
    raise PipelineError(f"Could not write {url}: {(res.stderr or '').strip()[:300]}")


class LockBusy(PipelineError):
    """Another team is deploying."""


@contextlib.contextmanager
def deploy_lock(url: str, owner: str, purpose: str) -> Iterator[str]:
    """Hold a deploy lock. Expires after two hours so a crashed run cannot block everyone."""
    token = uuid.uuid4().hex
    now = int(time.time())
    existing, generation = gcs_read(url)
    if existing is not None and int(existing.get("expiresAt") or 0) > now:
        minutes = max(1, (int(existing["expiresAt"]) - now) // 60)
        raise LockBusy(
            f"{existing.get('owner') or 'Someone'} is deploying ({existing.get('purpose') or 'unknown'}). "
            f"The lock expires in {minutes} min at the latest."
        )
    mine = {"owner": owner, "purpose": purpose, "token": token, "acquiredAt": now, "expiresAt": now + LOCK_TTL_SECONDS}
    if not gcs_write(url, mine, if_generation=generation):
        raise LockBusy("Another deploy started at the same moment.")
    try:
        yield token
    finally:
        # Only ever remove our own lock, even if it expired and someone else took over.
        with contextlib.suppress(PipelineError):
            current, held_generation = gcs_read(url)
            if current and current.get("token") == token:
                run(
                    ["gcloud", "storage", "rm", url, f"--if-generation-match={held_generation}", "--project", PROJECT, "--quiet"],
                    check=False,
                    capture=True,
                )


IDLE_APPROVAL: Dict[str, Any] = {
    "status": "idle", "revision": "", "gitRef": "", "gitSha": "", "prNumber": "",
    "approvedPrs": [], "approvedAt": 0, "approvedBy": "", "notes": "",
}


def remove_approvals(bucket: str, shas_by_pr: Dict[int, str]) -> None:
    """Take PRs off the publish queue.

    An empty sha removes the PR whatever commit was approved. Otherwise only that commit's
    approval goes, so a newer approval given in the meantime survives.
    """
    url = f"{bucket}/promotion_approval.json"
    for _ in range(4):
        data, generation = gcs_read(url)
        if not data:
            return
        queued = [p for p in (data.get("approvedPrs") or []) if isinstance(p, dict)]
        kept = [
            p for p in queued
            if int(p.get("number") or 0) not in shas_by_pr
            or (shas_by_pr[int(p["number"])] and shas_by_pr[int(p["number"])] != str(p.get("sha") or ""))
        ]
        if len(kept) == len(queued):
            return
        updated = {**data, "approvedPrs": kept, "prNumber": str(kept[0]["number"])} if kept else dict(IDLE_APPROVAL)
        if gcs_write(url, updated, if_generation=generation):
            return
    raise PipelineError(f"Could not update {url}: it kept changing")


# ---------------------------------------------------------------------------
# Combined builds
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def combined_build(prs: Sequence[Dict[str, Any]], label: str) -> Iterator[Dict[str, Any]]:
    """Merge the exact commit of each PR onto current main in a throwaway worktree.

    Yields path, sha, baseSha, included and conflicts. Older PRs win conflicts. Works for
    PRs from forks because it fetches `refs/pull/N/head`.
    """
    run(["git", "fetch", "origin", "main", "--quiet"])
    base_sha = run(["git", "rev-parse", "FETCH_HEAD"], capture=True).stdout.strip()
    path = Path(tempfile.mkdtemp(prefix=f"cwc-{label}."))
    path.rmdir()
    run(["git", "worktree", "add", "--detach", "--quiet", str(path), base_sha])
    included: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    try:
        for pr in sorted(prs, key=lambda p: p["number"]):
            num, sha = pr["number"], pr["headSha"]
            if not _SHA_RE.match(sha):
                raise PipelineError(f"PR #{num} has no usable commit id")
            run(["git", "fetch", "origin", f"refs/pull/{num}/head", "--quiet"])
            if run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], check=False, capture=True).returncode != 0:
                raise PipelineError(f"Commit {sha[:7]} of PR #{num} is no longer available")
            message = f"Merge pull request #{num} from {pr['headRefName']}\n\n{pr['title']}"
            merged = run(["git", "merge", "--no-ff", "-m", message, sha], cwd=path, check=False, capture=True)
            if merged.returncode == 0:
                included.append(pr)
                continue
            unmerged = run(["git", "diff", "--name-only", "--diff-filter=U"], cwd=path, capture=True).stdout.strip()
            run(["git", "merge", "--abort"], cwd=path, check=False, capture=True)
            if not unmerged:
                raise PipelineError(f"Could not merge PR #{num}: {(merged.stderr or merged.stdout or '').strip()[:300]}")
            conflicts.append({**pr, "reason": "conflict", "details": [f"it conflicts in {', '.join(unmerged.splitlines()[:5])}"]})
        head = run(["git", "rev-parse", "HEAD"], cwd=path, capture=True).stdout.strip()
        yield {"path": path, "sha": head, "baseSha": base_sha, "included": included, "conflicts": conflicts}
    finally:
        run(["git", "worktree", "remove", "--force", str(path)], check=False, capture=True)
        shutil.rmtree(path, ignore_errors=True)
        run(["git", "worktree", "prune"], check=False, capture=True)
