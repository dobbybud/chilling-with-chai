# Chilling with Chai — Release Process

How an issue becomes a live change when several teams and contributors work at the same time. The rules here are built into `scripts/release_pipeline.py`, so following the commands follows the process.

Architecture and the New Game Blueprint: [`docs/DESIGN.md`](./DESIGN.md). Contributor setup: [`CONTRIBUTING.md`](../CONTRIBUTING.md). Agent rules: [`AGENTS.md`](../AGENTS.md).

## Who does what

| Who | Does |
| --- | --- |
| **Admin** (repository owner) | Prioritizes issues, reviews what an agent has validated on Staging, approves or sends back, resumes publishing after a failure |
| **Team Masala** | Fixes issues, deploys Staging |
| **Team Ginger** | Fixes issues, deploys Staging, and is the only **Publisher** |
| **Team Cardamom** (open place) | Fixes issues, deploys Staging |
| **Contributors** | Claim an issue with `/claim`, open a PR |

Teams show up only by their names. `release_pipeline.py` runs `claim`, `pause`, `resume`, `release-claim`, `open-issue`, `open-pr` and `verify` in a GitHub workflow (`.github/workflows/team.yml`), so issues, PRs and comments come from `github-actions` whichever agent did the work. `hold` and `reject` need the Google Cloud login, so their comments still show the GitHub account that ran them. Commits use the team's name as author. Commits, PRs, issues and comments carry no tool names, tool links or co-author lines.

Each team sets its name once: `export CWC_TEAM=masala` (or `ginger`, `cardamom`).

## The flow

```mermaid
flowchart LR
    A["Admin prioritizes"] --> B["Team or person claims"] --> C["PR: Fixes #N"] --> D["Shared Staging<br/>all ready PRs"]
    D --> V{"Game checks, then<br/>an agent validates"}
    V -- "goal not met" --> B
    V -- "confirmed" --> E{"Admin review"}
    E -- "send back" --> B
    E -- "mark publish" --> F["Green build tested<br/>no players on it"] --> G["Switch live, test again"] --> H["main moves to<br/>the live commit"]
    G -- "fails" --> I["Back to Blue,<br/>publishing pauses"]
```

Admin's two steps happen at `https://chillinwithchai.fun/admin#releases`. Everything else is automatic.

## 1. Claim an issue

```bash
python3 scripts/release_pipeline.py plan-fixes                  # what this team may pick up
python3 scripts/release_pipeline.py claim --issues 16,17 --files "server/game_logic.py"
python3 scripts/release_pipeline.py prepare-worktrees           # claims and creates .worktrees/issue-N
python3 scripts/release_pipeline.py pause --issues 16           # out of budget: keep it, come back later
python3 scripts/release_pipeline.py resume --issues 16
python3 scripts/release_pipeline.py release-claim --issues 16   # dropped for good
```

- A claim is a `claimed:<team or login>` tag. If two teams try at the same moment, the earliest claim comment wins and the other backs off.
- A person's claim beats a team's. An assignee without a tag counts as a person's claim.
- Claims do not expire. A paused issue stays with its team, which returns to it first. Only the owner or Admin releases a claim.
- `plan-fixes` skips issues held by others, `needs-human`, and `help wanted` / `good first issue` (left for contributors). It offers no new issues while 5 PRs wait for review.
- Contributors use `/claim` and `/unclaim` comments (`.github/workflows/claim.yml`).

## 2. Open a PR

```bash
git config user.name "Team Masala"                                        # your team's name
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
python3 scripts/release_pipeline.py open-pr --head fix/issue-16 --title "..." --body-file pr.md
```

Every PR, including docs, scripts and reverts, has `Fixes #N` for one to three issues, all claimed by whoever opened it. Do not change the `?v=` numbers in `public/index.html`: the server sets them from each file's content. Run the local checks first:

```bash
python3 -m unittest discover -s tests -q
python3 scripts/validate_gameplay.py --in-process
```

## 3. Deploy to Staging

```bash
python3 scripts/release_pipeline.py stage
```

A team without its own Google Cloud access starts the same command on GitHub: **Actions, Deploy Staging, Run workflow** (`.github/workflows/stage.yml`).

One command for every team. It takes the Staging lock, merges the exact latest commit of every ready PR onto `main`, runs the tests, deploys, and checks all published games with the checks from the deployed code.

- **Left out, with a comment saying why:** PRs without a claimed issue, PRs that conflict with an older one, and outside contributors' commits Admin has not allowed. Drafts and PRs labeled `release-rejected` or `do-not-stage` are left out silently.
- **Outside contributors:** Admin comments `/allow-staging <full commit id>`. A new commit needs a new OK, because their code runs with Staging's access.
- **Does nothing** when no PR, commit or `main` changed. Exit code 3 means another team is deploying or someone is playing on Staging; try again on the next run.
- A failed game is run up to two more times. If it then passes, it is listed as flaky in the report. File an issue for it.

### When Staging fails

```bash
python3 scripts/release_pipeline.py diagnose --report <file> --isolate   # main alone, then each suspect alone
python3 scripts/release_pipeline.py reject --prs 12 --reason "..."       # your own PR
python3 scripts/release_pipeline.py hold --prs 14 --reason "..."         # someone else's PR
```

`hold` keeps one commit out of Staging until its owner pushes a new one. `reject` returns every linked issue for rework and closes the PR; contributors' PRs stay open. A second rejection adds `needs-human` and waits for Admin.

## 4. An agent validates each PR

The game checks show that nothing broke. They do not show that a PR does what its issue asked for, so an agent that did not write the change tries it on Staging before Admin sees it.

```bash
python3 scripts/release_pipeline.py verify                                          # PRs waiting for validation
python3 scripts/release_pipeline.py verify --prs 12 --passed --notes "What I tried and saw"
python3 scripts/release_pipeline.py verify --prs 12 --failed --notes "What is missing"
```

- Steps for the agent: [`.agents/agents/goal-validator.md`](../.agents/agents/goal-validator.md).
- The result is a comment on the PR and covers one commit. A new commit is validated again.
- `--failed` keeps that commit out of Staging. The PR's team pushes a fix to the same PR. A second failure adds `needs-human` to the issue.

## 5. Admin reviews on Staging

When the game checks pass and an agent has confirmed a PR, it shows **Ready for you to validate** in **Issues & Releases**, with a link to what the agent checked, and Admin marks PRs one by one. Until then the view shows **Checks running**, **Checks failed**, **Agent validating** or **Sent back by the agent**, and the PR cannot be marked. Only an approval made there counts: the server signs it, and `promote` refuses an entry written into the queue file any other way. Agents never record an approval, even when Admin agreed in a chat. An approval covers the exact commit that was on Staging. It survives later Staging deploys, and stops counting if the PR gets new commits.

The view follows each issue through Prioritized, Claimed, PR, Staging, Approved and Publishing. It reads GitHub, Staging and the release status file, so nobody updates it by hand.

## 6. Publish (Team Ginger only)

```bash
python3 scripts/release_pipeline.py --team ginger promote --dry-run
python3 scripts/release_pipeline.py --team ginger promote --wait
```

1. Take the Production lock. Stop if publishing is paused or Staging has not passed its checks.
2. Re-check every approval: same commit, still claimed, still on Staging. Anything that changed leaves the queue with a comment.
3. Build `main` plus the approved commits. Nothing is pushed yet.
4. Deploy it as **Green** with no players, and run all checks.
5. Move players to Green (waiting up to 10 minutes for live games), then run all checks on the live site.
6. Move `main` to exactly the live commit. GitHub marks the PRs merged, issues close, and Staging refreshes.

| Fails | Result |
| --- | --- |
| Before the switch | Players and `main` are untouched. The PRs leave the queue and need a new approval |
| After the switch | Traffic returns to the previous version. Publishing pauses until Admin clicks **Resume publishing** |
| `main` cannot be moved after a good release | Production stays on the new version. Publishing pauses so Admin can fix `main` |

The same release is never retried automatically.

**Emergency rollback:** `./scripts/deploy_blue_green.sh --rollback`

## Shared files in Cloud Storage

| File | Purpose |
| --- | --- |
| `locks/staging.json`, `locks/production.json` | Deploy locks. They expire after 2 hours if a run crashes |
| `promotion_approval.json` | Approved PRs with their commits |
| `staging_validation.json` | Result of the last Staging checks |
| `release_status.json` (Production) | Current or last release, and whether publishing is paused |

## Access

- **Builders:** GitHub write access, and deploy rights to the Staging service and bucket only.
- **Deploy Staging workflow:** signs in without a stored key as `staging-deployer`, which can only change the Staging service, its bucket and its image repository. Google Cloud accepts it only from that workflow file on `main`.
- **Staging runs as its own account** (`great-minds-staging-runner`) with its own session secret and invite code, so code under review cannot reach Production's data or sign an approval.
- **Publisher:** also Production deploy rights, and permission to push to `main`.
- **Production's `GITHUB_TOKEN`:** `Issues` and `Pull requests` read and write, plus optional `Contents` read and write to delete rejected `fix/` branches.

## Team Ginger schedule

- **Hourly at :00**, `fix_and_stage_workflow.py`: checks `status --json` first and stops at once when there is nothing to do.
- **Hourly at :30**, `promote_prod_workflow.py`: checks `/api/health` first and stops at once when nothing is approved or publishing is paused.

Its scheduled prompts should only call these commands with `--team ginger`, and start from the latest `main`.
