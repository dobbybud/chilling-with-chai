"""Multi-agent workflow: Triage -> Parallel Fix & Conditional Peer Review -> PRs.

Run via `run_workflow(ScriptPath="/Users/sivaedupuganti/agyexplore/GreatMinds/scripts/workflows/fix_and_stage_workflow.py", Args={...})`.

It ends at open PRs. An agent from another team checks and merges them, `main` goes to Staging by
itself, and the owner approves each version for Production (docs/RELEASE_PROCESS.md).
`issue-triager` ONLY chooses amongst issues the owner prioritized, and every chosen issue is claimed
for this team before any work starts.

Token-quota optimizations:
- Pre-fetches issue/PR bodies and comments once in Python (eliminates duplicate `gh issue view` turns).
- Skips `issue-triager` when only one candidate or explicit issues are given.
- Routes fixer models by risk (`flash` for low/medium first attempts; `inherit` for high-risk/rework).
- Pushes in Turn 1 and opens approved PRs directly in Python (0 Turn 2 tokens on approved fixes).
- Skips internal `pr-reviewer` on low-risk first attempts (CI + `goal-validator` still gate merges).
- Isolates per-fixer failures and enforces per-fixer token/time budgets with `tokens_used()` telemetry.

Optional Args:
  team (str, default: signed-in user):      GitHub login that `gh` is signed in as
  team_name (str, default "Ginger"):        Team name shown on claims
  max_parallel (int, default 3):            Max owner-prioritized issues to fix concurrently
  issues (str, default ""):                 Optional explicit comma-separated issue numbers
  repo (str):                               GitHub repo slug (default: sivaedupuganti/chilling-with-chai)
  fixer_model (str, default "auto"):        "auto" (risk-tiered), "flash", "inherit", or "pro"
  skip_review_low_risk (bool, default True): Skip internal pr-reviewer on low-risk first attempts
  max_tokens_per_fixer (int, default 1200000): Per-fixer total token cap including cache reads (0 = unlimited)
  max_seconds_per_fixer (int, default 900): Per-fixer wall-clock cap in seconds
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path

HIGH_RISK_RE = re.compile(
    r"\b(auth|oauth|security|secret|token|admin|permission|privacy|persist|snapshot|"
    r"blue[- ]green|cutover|codeowners|workflow|deploy|migration|new game|publish)\b",
    re.I,
)
LOW_RISK_RE = re.compile(
    r"\b(css|style|color|theme|dark mode|light mode|logo|icon|copy|typo|wording|"
    r"label|button|padding|margin|font|layout|header|footer|question bank|word bank|"
    r"clue|card|melody|flag|prompt|tooltip|text)\b",
    re.I,
)


def load_agent_persona(name: str) -> str:
    """Load specialist agent instructions from .agents/agents/<name>.md (strip YAML frontmatter)."""
    p = Path(".agents/agents") / f"{name}.md"
    text = p.read_text(encoding="utf-8")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return text.strip()


def infer_risk(item: dict, brief: str = "") -> str:
    """Deterministic fallback risk classifier when issue-triager is skipped."""
    existing = str(item.get("risk") or "").strip().lower()
    if existing in ("low", "medium", "high"):
        return existing
    labels = {str(lbl).lower() for lbl in (item.get("labels") or [])}
    text = f"{item.get('title', '')}\n{brief[:2000]}"
    if "security" in labels or HIGH_RISK_RE.search(text):
        return "high"
    if LOW_RISK_RE.search(text):
        return "low"
    return "medium"


def select_fixer_model(item: dict, fixer_model_arg: str = "auto") -> str:
    """Route fixers to flash for routine first attempts and inherit for high-risk or rework."""
    override = str(fixer_model_arg or "auto").strip()
    if override and override != "auto":
        return override
    if item.get("needsRework") or item.get("fixPr") or item.get("risk") == "high":
        return "inherit"
    return "flash"


def should_run_peer_review(item: dict, skip_review_low_risk: bool = True) -> bool:
    """Skip internal pr-reviewer for low-risk first attempts; CI + goal-validator still gate merges."""
    if not skip_review_low_risk:
        return True
    if item.get("needsRework") or item.get("fixPr"):
        return True
    return str(item.get("risk") or "medium").lower() != "low"


def ensure_pr_body(issue_num: int, pr_body: str, summary: str) -> str:
    """Guarantee a non-empty plain-English PR body containing `Fixes #<issue_num>`."""
    body = (pr_body or "").strip()
    if len(body) < 20:
        body = (summary or "").strip() or f"Implement the requested fix for issue #{issue_num}."
    if not re.search(rf"\b(?:fixes|closes|resolves)\s+#{issue_num}\b", body, re.I):
        body = f"{body}\n\nFixes #{issue_num}"
    return body + "\n"


def parse_opened_pr(output: str) -> tuple:
    """Parse `Opened PR #<num>: <url>` emitted by release_pipeline.py open-pr."""
    match = re.search(r"Opened PR #(\d+):\s*(\S+)", output or "")
    if match:
        return int(match.group(1)), match.group(2)
    return 0, ""


def format_issue_brief(
    issue: dict,
    comments: list,
    pr: dict = None,
    pr_comments: list = None,
    max_chars: int = 12000,
) -> str:
    """Format a compact issue + comments (+ optional PR) brief for prompts."""
    lines = [
        f"### Issue #{issue.get('number', '')}: {str(issue.get('title') or '').strip()}",
        "",
        (str(issue.get("body") or "").strip() or "_No description._"),
    ]
    if comments:
        lines.append("\n#### Issue Comments")
        for c in comments:
            author = ((c.get("user") or {}).get("login") or "unknown")
            body = str(c.get("body") or "").strip()
            if body:
                lines.append(f"- @{author}: {body}")
    if pr:
        lines.append(f"\n#### Existing PR #{pr.get('number', '')}: {str(pr.get('title') or '').strip()}")
        pr_body = str(pr.get("body") or "").strip()
        if pr_body:
            lines.append(pr_body)
        if pr_comments:
            lines.append("\n#### PR Comments / Reviews")
            for c in pr_comments:
                author = ((c.get("user") or {}).get("login") or "unknown")
                body = str(c.get("body") or "").strip()
                if body:
                    lines.append(f"- @{author}: {body}")
    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 40].rstrip() + "\n\n... [truncated for prompt budget]"
    return text


def _gh_api_json(path: str):
    res = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if res.returncode != 0 or not (res.stdout or "").strip():
        return None
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return None


def fetch_issue_brief(repo: str, num: int, fix_pr: int = 0) -> str:
    """Fetch issue body, comments, and (if set) existing PR feedback once in Python."""
    issue = _gh_api_json(f"repos/{repo}/issues/{num}") or {"number": num, "title": "", "body": ""}
    comments = _gh_api_json(f"repos/{repo}/issues/{num}/comments?per_page=100") or []
    pr = None
    pr_comments = []
    if fix_pr:
        pr = _gh_api_json(f"repos/{repo}/pulls/{fix_pr}")
        issue_c = _gh_api_json(f"repos/{repo}/issues/{fix_pr}/comments?per_page=100") or []
        review_c = _gh_api_json(f"repos/{repo}/pulls/{fix_pr}/comments?per_page=100") or []
        reviews = _gh_api_json(f"repos/{repo}/pulls/{fix_pr}/reviews?per_page=100") or []
        pr_comments = list(issue_c) + list(review_c) + [r for r in reviews if str(r.get("body") or "").strip()]
    return format_issue_brief(issue, comments, pr=pr, pr_comments=pr_comments)


def fetch_branch_diff(branch: str, fallback: str = "", max_chars: int = 12000) -> str:
    """Fetch bounded `origin/main...origin/<branch>` diff in Python for pr-reviewer."""
    try:
        subprocess.run(
            ["git", "fetch", "origin", "--quiet", "main", branch],
            capture_output=True,
            text=True,
            check=False,
        )
        stat = subprocess.run(
            ["git", "diff", "--stat", f"origin/main...origin/{branch}"],
            capture_output=True,
            text=True,
            check=False,
        )
        diff = subprocess.run(
            ["git", "diff", f"origin/main...origin/{branch}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if diff.returncode == 0 and (diff.stdout or "").strip():
            combined = f"{(stat.stdout or '').strip()}\n\n{diff.stdout.strip()}".strip()
            if len(combined) > max_chars:
                combined = combined[: max_chars - 45].rstrip() + "\n\n... [diff truncated for review budget]"
            return combined
    except Exception:
        pass
    return fallback


def open_pr_via_pipeline(pipeline_cmd: list, branch: str, title: str, body: str) -> tuple:
    """Open a ready-for-review PR directly from Python (0 LLM tokens)."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=True) as fh:
        fh.write(body)
        fh.flush()
        res = subprocess.run(
            pipeline_cmd + ["open-pr", "--head", branch, "--title", title.strip(), "--body-file", fh.name],
            capture_output=True,
            text=True,
        )
    out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    pr_num, pr_url = parse_opened_pr(out)
    return res.returncode == 0 and pr_num > 0, pr_num, pr_url, out


def remove_rework_label(repo: str, pr_num: int) -> None:
    """Remove `needs-rework` from an existing PR if present (best effort)."""
    subprocess.run(
        ["gh", "api", "-X", "DELETE", f"repos/{repo}/issues/{pr_num}/labels/needs-rework"],
        capture_output=True,
        text=True,
        check=False,
    )


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


# ---------------------------------------------------------------------------
# Workflow Execution
# ---------------------------------------------------------------------------

max_parallel = int(args.get("max_parallel", 3) or 3)
team = str(args.get("team") or subprocess.check_output(["gh", "api", "user", "-q", ".login"], text=True)).strip().lower()
team_name = str(args.get("team_name", "Ginger") or "Ginger").strip()
explicit_issues = str(args.get("issues", "") or "").strip()
repo = str(args.get("repo", "sivaedupuganti/chilling-with-chai") or "sivaedupuganti/chilling-with-chai")
fixer_model_arg = str(args.get("fixer_model", "auto") or "auto").strip()
skip_review_low_risk = _as_bool(args.get("skip_review_low_risk"), True)
max_tokens_per_fixer = int(args.get("max_tokens_per_fixer", 1_200_000) if args.get("max_tokens_per_fixer") is not None else 1_200_000)
max_seconds_per_fixer = int(args.get("max_seconds_per_fixer", 900) or 900)
pipeline_cmd = ["python3", "scripts/release_pipeline.py", "--repo", repo, "--team", team, "--team-name", team_name]

phase("0. Check Queue")
# plan-fixes skips issues other people hold.
plan_args = ["--issues", explicit_issues] if explicit_issues else ["--max-parallel", "10"]
plan_out = subprocess.check_output(pipeline_cmd + ["plan-fixes", *plan_args, "--json"], text=True)
candidate_issues = json.loads(plan_out or "{}").get("issues") or []

log(f"Prioritized candidates={len(candidate_issues)} {[i['number'] for i in candidate_issues]}")

if not candidate_issues:
    print(
        json.dumps(
            {
                "status": "idle",
                "message": "No issues are ready for this team.",
                "openedPrs": [],
                "tokensUsed": tokens_used(),
            },
            indent=2,
        )
    )
else:
    # Pre-fetch full issue descriptions & comments once in Python (0 LLM tokens).
    briefs_by_num = {
        int(c["number"]): fetch_issue_brief(repo, int(c["number"]), int(c.get("fixPr") or 0))
        for c in candidate_issues
    }

    selected_issues = []
    fix_results = []
    opened_prs = []

    if len(candidate_issues) == 1 or (explicit_issues and len(candidate_issues) <= max_parallel):
        phase("1. Triage (Skipped — single/explicit selection)")
        for c in candidate_issues[:max_parallel]:
            num = int(c["number"])
            risk = infer_risk(c, briefs_by_num.get(num, ""))
            selected_issues.append({**c, "predictedFiles": [], "risk": risk, "conflictAvoidanceNote": ""})
        log(f"Skipped triager; selected {[(i['number'], i['risk']) for i in selected_issues]}")
    else:
        phase("1. Conflict-Aware Triage (issue-triager)")
        triage_schema = {
            "type": "object",
            "properties": {
                "selected": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "number": {"type": "integer"},
                            "title": {"type": "string"},
                            "branch": {"type": "string"},
                            "needsRework": {"type": "boolean"},
                            "predictedFiles": {"type": "array", "items": {"type": "string"}},
                            "risk": {"type": "string", "enum": ["low", "medium", "high"]},
                            "conflictAvoidanceNote": {"type": "string"},
                        },
                        "required": ["number", "title", "branch", "predictedFiles", "risk"],
                    },
                },
                "deferred": {"type": "array", "items": {"type": "integer"}},
                "rationale": {"type": "string"},
            },
            "required": ["selected", "rationale"],
        }

        briefs_block = "\n\n---\n\n".join(briefs_by_num[int(c["number"])] for c in candidate_issues)
        triager_prompt = (
            f"{load_agent_persona('issue-triager')}\n\n"
            f"You work for Team {team_name}. Candidate issues (your own claims and unclaimed owner-prioritized issues; "
            f"strictly choose ONLY from this list, up to {max_parallel}):\n"
            f"{json.dumps(candidate_issues, indent=2)}\n\n"
            f"Pre-fetched issue bodies and comments (DO NOT call `gh issue view` again):\n\n"
            f"{briefs_block}\n\n"
            f"Predict touched files, classify risk (`low` = UI/CSS/copy/word bank, `medium` = game logic/endpoints, "
            f"`high` = auth/security/persistence), select up to {max_parallel} highest-priority conflict-free issues, "
            f"and return the selection via `finish`."
        )
        triage_res = await agent(
            prompt=triager_prompt,
            schema=triage_schema,
            role="Issue Triager",
            model="flash",
        )
        # Safety clamp: strictly intersect with owner-prioritized candidates and cap at max_parallel
        allowed_by_num = {int(c["number"]): c for c in candidate_issues}
        for item in triage_res.get("selected") or []:
            num = int(item.get("number") or 0)
            if num in allowed_by_num and len(selected_issues) < max_parallel:
                merged_item = {**allowed_by_num[num], **item}
                selected_issues.append(merged_item)
        log(f"Triager selected {[(i['number'], i.get('risk')) for i in selected_issues]}: {triage_res.get('rationale', '')}")

    # Claim before any work starts. Whoever loses a race for an issue simply leaves it.
    claimed_issues = []
    for item in selected_issues:
        num = str(item["number"])
        claim_cmd = ["claim", "--issues", num, "--branch", item.get("branch") or f"fix/issue-{num}"]
        if item.get("predictedFiles"):
            claim_cmd += ["--files", ", ".join(item["predictedFiles"])]
        claim = subprocess.run(pipeline_cmd + claim_cmd, text=True, capture_output=True)
        log(f"Claim #{num}: {(claim.stdout + claim.stderr).strip()}")
        if claim.returncode != 0:
            continue
        if item.get("paused"):
            subprocess.run(pipeline_cmd + ["resume", "--issues", num], check=True)
        claimed_issues.append(item)
    selected_issues = claimed_issues

    if selected_issues:
        phase("2. Parallel Issue Fix + Conditional Peer Review")

        turn1_schema = {
            "type": "object",
            "properties": {
                "issueNumber": {"type": "integer"},
                "status": {"type": "string", "enum": ["ready_for_review", "blocked", "skipped"]},
                "branch": {"type": "string"},
                "pushed": {"type": "boolean"},
                "filesChanged": {"type": "array", "items": {"type": "string"}},
                "checksPassed": {"type": "boolean"},
                "prTitle": {"type": "string"},
                "prBody": {"type": "string"},
                "diffSummary": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["issueNumber", "status", "checksPassed", "pushed", "prTitle", "prBody", "summary"],
        }

        review_schema = {
            "type": "object",
            "properties": {
                "approved": {"type": "boolean"},
                "mustFix": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string"},
            },
            "required": ["approved", "mustFix", "notes"],
        }

        turn2_schema = {
            "type": "object",
            "properties": {
                "issueNumber": {"type": "integer"},
                "status": {"type": "string", "enum": ["ready", "blocked", "skipped"]},
                "branch": {"type": "string"},
                "pushed": {"type": "boolean"},
                "filesChanged": {"type": "array", "items": {"type": "string"}},
                "testsPassed": {"type": "boolean"},
                "prTitle": {"type": "string"},
                "prBody": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["issueNumber", "status", "testsPassed", "pushed", "summary"],
        }

        fixer_persona = load_agent_persona("issue-fixer")
        reviewer_persona = load_agent_persona("pr-reviewer")

        async def fix_and_review_one(item):
            num = int(item["number"])
            branch = item.get("branch") or f"fix/issue-{num}"
            fix_pr = int(item.get("fixPr") or 0)
            risk = infer_risk(item, briefs_by_num.get(num, ""))
            item = {**item, "risk": risk}
            chosen_model = select_fixer_model(item, fixer_model_arg)
            run_review = should_run_peer_review(item, skip_review_low_risk)
            issue_brief = briefs_by_num.get(num, f"### Issue #{num}: {item['title']}")
            conflict_note = item.get("conflictAvoidanceNote") or ""
            rework_note = (
                "IMPORTANT: This issue has `needs-rework` because a prior attempt was sent back. "
                "Address EVERY comment.\n"
                if item.get("needsRework")
                else ""
            )
            if fix_pr:
                rework_note = (
                    f"IMPORTANT: PR #{fix_pr} for this issue is already open but cannot be merged yet. "
                    f"Check out its branch `{branch}`, merge `origin/main` if it conflicts, fix the cause, "
                    f"and push to that same branch `{branch}`. Do NOT open a new PR.\n"
                )

            scope_tokens = {}

            async def run_one(scope):
                nonlocal scope_tokens
                fixer = agent(
                    prompt=fixer_persona,
                    role=f"Fixer #{num} ({chosen_model}/{risk})",
                    workspace="branch",
                    model=chosen_model,
                )
                try:
                    t1_prompt = (
                        f"Turn 1 — Implement, Verify Locally, Commit, and Push Branch (DO NOT open a PR; the workflow opens it).\n\n"
                        f"Issue #{num}: {item['title']}\n"
                        f"Repository: {repo}\n"
                        f"Risk: {risk} | Target branch: `{branch}`\n"
                        f"Predicted files: {item.get('predictedFiles') or []}\n"
                        + (f"Conflict avoidance guidance: {conflict_note}\n" if conflict_note else "")
                        + rework_note
                        + "\nPre-fetched issue description & comments (DO NOT call `gh issue view` or `gh pr view`):\n\n"
                        + f"{issue_brief}\n\n"
                        + "Steps:\n"
                        + f"1. `git fetch origin main` and create `{branch}` cleanly off `origin/main` "
                        + f"(use `{branch}-r2` if remote branch exists from a rejected PR; if it holds your team's own work or PR #{fix_pr or 'N/A'}, continue on it).\n"
                        + "2. Grep for target symbols/selectors first and read narrow line windows (avoid reading entire multi-thousand-line files).\n"
                        + "3. Implement the minimal clean fix + focused unit tests.\n"
                        + "4. Iterate with targeted tests first, then run the full local checks once in one command: "
                        + "`STAGING_URL=\"\" python3 -m unittest discover -s tests -q && python3 scripts/validate_gameplay.py --in-process`.\n"
                        + f"5. Commit (`Fixes #{num}`) and push `git push -u origin <branch>` (do NOT call `open-pr`). "
                        + "Return `branch`, `pushed: true`, `filesChanged`, `prTitle`, `prBody` (1–2 plain-English sentences + `Fixes #"
                        + f"{num}`), and concise `diffSummary` via `finish`."
                    )
                    t1 = await fixer(t1_prompt, turn1_schema)
                    actual_branch = (t1.get("branch") or branch).strip()
                    if t1.get("status") != "ready_for_review" or not t1.get("checksPassed"):
                        scope_tokens = tokens_used(scope)
                        return {
                            "issueNumber": num,
                            "status": t1.get("status", "blocked"),
                            "model": chosen_model,
                            "risk": risk,
                            "prNumber": fix_pr,
                            "prUrl": "",
                            "branch": actual_branch,
                            "filesChanged": t1.get("filesChanged") or [],
                            "testsPassed": False,
                            "summary": t1.get("summary", "Blocked in Turn 1"),
                        }

                    if run_review:
                        real_diff = fetch_branch_diff(actual_branch, fallback=t1.get("diffSummary", ""))
                        review_prompt = (
                            f"{reviewer_persona}\n\n"
                            f"Audit Turn 1 fix for Issue #{num}: {item['title']}\n"
                            f"Branch: {actual_branch}\n"
                            f"Files changed: {t1.get('filesChanged') or []}\n"
                            f"Fixer summary: {t1.get('summary', '')}\n\n"
                            f"Pre-fetched issue & comments (DO NOT call `gh issue view`):\n{issue_brief}\n\n"
                            f"Diff (`origin/main...origin/{actual_branch}`):\n{real_diff}\n\n"
                            f"Check completeness, SSE privacy invariants, zero dependencies, dark/light CSS safety, "
                            f"and test coverage. Return verdict via `finish`."
                        )
                        review = await agent(
                            prompt=review_prompt,
                            schema=review_schema,
                            role=f"Reviewer #{num}",
                            model="flash",
                        )
                    else:
                        review = {
                            "approved": True,
                            "mustFix": [],
                            "notes": "Skipped internal review for low-risk first attempt",
                        }

                    pr_title = (t1.get("prTitle") or item["title"]).strip()
                    pr_body = ensure_pr_body(num, t1.get("prBody", ""), t1.get("summary", ""))
                    files_changed = t1.get("filesChanged") or []
                    summary = t1.get("summary", "")
                    pushed = bool(t1.get("pushed"))

                    # Only wake up Turn 2 if peer review requested changes or Turn 1 failed to push.
                    if not review.get("approved") or not pushed:
                        must_fix_lines = "\n".join(f"- {m}" for m in (review.get("mustFix") or []))
                        reason_block = (
                            f"Peer review requested fixes:\n{must_fix_lines}\nNotes: {review.get('notes', '')}"
                            if not review.get("approved")
                            else "Branch was not pushed in Turn 1. Push the committed branch now."
                        )
                        t2_prompt = (
                            f"Turn 2 — {reason_block}\n\n"
                            f"Apply every requested fix, re-run the full local checks once "
                            f"(`STAGING_URL=\"\" python3 -m unittest discover -s tests -q && python3 scripts/validate_gameplay.py --in-process`), "
                            f"commit, and push `git push -u origin {actual_branch}` (do NOT call `open-pr`). "
                            f"Return updated `branch`, `pushed`, `filesChanged`, `testsPassed`, `prTitle`, `prBody`, and `summary` via `finish`."
                        )
                        t2 = await fixer(rework_note + t2_prompt, turn2_schema)
                        actual_branch = (t2.get("branch") or actual_branch).strip()
                        pushed = bool(t2.get("pushed"))
                        files_changed = t2.get("filesChanged") or files_changed
                        pr_title = (t2.get("prTitle") or pr_title).strip()
                        pr_body = ensure_pr_body(num, t2.get("prBody", ""), t2.get("summary", "") or summary)
                        summary = t2.get("summary", "") or summary
                        if t2.get("status") != "ready" or not t2.get("testsPassed") or not pushed:
                            scope_tokens = tokens_used(scope)
                            return {
                                "issueNumber": num,
                                "status": t2.get("status", "blocked"),
                                "model": chosen_model,
                                "risk": risk,
                                "prNumber": fix_pr,
                                "prUrl": "",
                                "branch": actual_branch,
                                "filesChanged": files_changed,
                                "testsPassed": bool(t2.get("testsPassed")),
                                "summary": summary or "Blocked in Turn 2",
                            }

                    # Open PR (or clear rework label on existing PR) directly in Python — 0 LLM tokens.
                    if fix_pr:
                        remove_rework_label(repo, fix_pr)
                        scope_tokens = tokens_used(scope)
                        return {
                            "issueNumber": num,
                            "status": "pr_opened",
                            "model": chosen_model,
                            "risk": risk,
                            "prNumber": fix_pr,
                            "prUrl": f"https://github.com/{repo}/pull/{fix_pr}",
                            "branch": actual_branch,
                            "filesChanged": files_changed,
                            "testsPassed": True,
                            "summary": summary,
                        }

                    ok, pr_num, pr_url, open_out = open_pr_via_pipeline(pipeline_cmd, actual_branch, pr_title, pr_body)
                    scope_tokens = tokens_used(scope)
                    return {
                        "issueNumber": num,
                        "status": "pr_opened" if ok else "blocked",
                        "model": chosen_model,
                        "risk": risk,
                        "prNumber": pr_num,
                        "prUrl": pr_url,
                        "branch": actual_branch,
                        "filesChanged": files_changed,
                        "testsPassed": True,
                        "summary": summary if ok else f"Branch pushed, but open-pr failed: {open_out}",
                    }
                finally:
                    del fixer

            budget_kwargs = {"max_agents": 3, "max_seconds": max_seconds_per_fixer}
            if max_tokens_per_fixer > 0:
                budget_kwargs["max_tokens"] = max_tokens_per_fixer

            try:
                res = await with_budget(run_one, **budget_kwargs)
                res["tokens"] = scope_tokens
                return res
            except BudgetExceeded as exc:
                log(f"Issue #{num}: stopped by per-fixer budget ({exc})")
                return {
                    "issueNumber": num,
                    "status": "budget_exceeded",
                    "model": chosen_model,
                    "risk": risk,
                    "prNumber": fix_pr,
                    "prUrl": "",
                    "branch": branch,
                    "filesChanged": [],
                    "testsPassed": False,
                    "summary": f"Stopped by per-fixer budget: {exc}",
                    "tokens": scope_tokens,
                }
            except Exception as exc:
                log(f"Issue #{num}: fixer error ({exc})")
                return {
                    "issueNumber": num,
                    "status": "blocked",
                    "model": chosen_model,
                    "risk": risk,
                    "prNumber": fix_pr,
                    "prUrl": "",
                    "branch": branch,
                    "filesChanged": [],
                    "testsPassed": False,
                    "summary": f"Fixer failed: {exc}",
                    "tokens": scope_tokens,
                }

        fix_results = await parallel(selected_issues, fix_and_review_one)
        for res in fix_results:
            tok = res.get("tokens") or {}
            log(
                f"Issue #{res['issueNumber']} [{res.get('model', '?')}/{res.get('risk', '?')}]: "
                f"{res['status']} (PR #{res.get('prNumber', 0)}) "
                f"tokens={tok.get('total_tokens', 0)} (in={tok.get('input_tokens', 0)}, "
                f"out={tok.get('output_tokens', 0)}, cache={tok.get('cache_read_tokens', 0)}) — {res['summary']}"
            )
            if res.get("status") == "pr_opened" and res.get("prNumber"):
                opened_prs.append(int(res["prNumber"]))

    total_tokens = tokens_used()
    log(
        f"Workflow total tokens={total_tokens.get('total_tokens', 0)} "
        f"(in={total_tokens.get('input_tokens', 0)}, out={total_tokens.get('output_tokens', 0)}, "
        f"cache={total_tokens.get('cache_read_tokens', 0)})"
    )
    print(
        json.dumps(
            {
                "status": "prs_opened" if opened_prs else "no_prs_opened",
                "selectedIssues": [i["number"] for i in selected_issues],
                "fixResults": fix_results,
                "openedPrs": opened_prs,
                "tokensUsed": total_tokens,
            },
            indent=2,
        )
    )
