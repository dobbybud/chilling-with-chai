---
name: release-pipeline
description: >-
  Run parallel issue fixers, deploy combined PRs to Staging, validate multiplayer
  gameplay across all Chilling with Chai games, reject or hold culprit PRs
  without blocking healthy PRs, and promote validated releases to Production.
  Use whenever the user asks to fix multiple issues in parallel, validate all games
  on Staging or Production, reject a Staging release/PR selectively, or promote a
  validated Staging build to Production.
---

# Chilling with Chai — Release Pipeline & All-Games Multiplayer Validation

Full specification: [`docs/RELEASE_PROCESS.md`](../../../docs/RELEASE_PROCESS.md).

## Who You Are
Set `CWC_TEAM`, or pass `--team` before the command: `masala`, `ginger` or `cardamom` (third team). Every team fixes issues and opens PRs. The Publish workflow on GitHub publishes to Production; no team does, unless Admin asks Team Ginger to step in.

Always go through `release_pipeline.py`. The deploy scripts refuse to run on their own because they need its locks. Exit codes: `0` done or nothing to do, `1` failed, `2` bad usage, `3` busy (stop and leave it for the next run).

**Never yours:** `/allow-staging` (Team Masala, after checking an outside PR), and Admin's decisions: `--as-admin`, `resume-publishing`, and marking PRs for publishing.

## 1. Validate All Games (Multiplayer HTTP + Live SSE)
```bash
python3 scripts/release_pipeline.py validate --target staging --upload-receipt
python3 scripts/validate_gameplay.py --base-url https://chillinwithchai.fun
python3 scripts/validate_gameplay.py --local
python3 scripts/validate_gameplay.py --in-process
```

## 2. Run Multi-Agent Parallel Fix & Staging QA Workflow
Invoke `run_workflow` with `ScriptPath: "/Users/sivaedupuganti/agyexplore/GreatMinds/scripts/workflows/fix_and_stage_workflow.py"` and `Args: {"max_parallel": 3}` (or CLI `plan-fixes` / `prepare-worktrees`). Only selects your own unfinished claims and unclaimed owner-prioritized issues (`P0`/`P1`/`prioritized`/`needs-rework`), and claims them before any work starts. Add `"team"` to `Args` for a team other than `ginger`.

## 3. Combine PRs & Validate on Staging
`.github/workflows/stage.yml` does this by itself. It collects the ready PRs into one release, checks it once, and leaves it unchanged while it is reviewed. New PRs wait for the next one ([rules](../../../docs/RELEASE_PROCESS.md#3-the-release-goes-to-staging)). Do not deploy Staging yourself; use `release_pipeline.py --team <team> stage` only when Admin asks for it.

Deploys every ready PR of every team at its latest commit, as one release. Left out: drafts, PRs whose tests fail, PRs without a claimed issue, rejected or held commits, conflicts (the older PR wins), and outside contributors' commits that have not been checked.

## 4. Send Back or Hold ONLY Culprit PRs
```bash
python3 scripts/release_pipeline.py --team <team> diagnose --report /tmp/cwc-staging-val.json --isolate
# Your own PRs
python3 scripts/release_pipeline.py --team <team> reject --prs 12 --reason "..." --report /tmp/cwc-staging-val.json --redeploy-staging
# After the checks pass: validate PRs you did not write (see .agents/agents/goal-validator.md)
python3 scripts/release_pipeline.py --team <team> verify --json
# Anyone else's PRs: leaves that commit out of Staging until a new one is pushed
python3 scripts/release_pipeline.py --team <team> hold --prs 14 --reason "..." --report /tmp/cwc-staging-val.json
```
Contributors' PRs always stay open. A second rejection adds `needs-human`.

## 5. Publish Owner-Approved PRs
`.github/workflows/publish.yml` does this by itself, 5 minutes after Admin's last mark. Do not run it from an agent schedule.

Backup, only when Admin asks Team Ginger: invoke `run_workflow` with `ScriptPath: "/Users/sivaedupuganti/agyexplore/GreatMinds/scripts/workflows/promote_prod_workflow.py"` or run:
```bash
python3 scripts/release_pipeline.py --team ginger promote --wait
```
Order: exact approved commits merged onto `main` in a temporary worktree → unit tests → Green at 0% traffic validated → switch → live site validated (back to Blue on failure) → `main` moved to the live commit. A failed release leaves the queue and is never retried. A failure after the switch pauses publishing until the owner resumes it.
