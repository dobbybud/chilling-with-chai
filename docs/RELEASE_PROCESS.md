# Chilling with Chai — Release Process

How an issue becomes a live change when several teams and contributors work at the same time. The rules here are built into `scripts/release_pipeline.py`, so following the commands follows the process.

Architecture and the New Game Blueprint: [`docs/DESIGN.md`](./DESIGN.md). Contributor setup: [`CONTRIBUTING.md`](../CONTRIBUTING.md). Agent rules: [`AGENTS.md`](../AGENTS.md).

## Who does what

| Who | Does |
| --- | --- |
| **Admin** (repository owner) | Prioritizes issues, reviews what an agent has validated on Staging, approves or sends back, resumes publishing after a failure |
| **Team Masala** | Fixes issues. Checks outside contributors' code before Staging, and validates PRs on Staging |
| **Team Ginger** | Fixes issues. Backup for publishing when Admin asks |
| **Publish workflow** (GitHub) | The only **Publisher**: releases what Admin marked, 5 minutes after the last mark |
| **Team Cardamom** (open place) | Fixes issues |
| **Deploy Staging workflow** (GitHub) | Puts the next release, every ready PR together, on Staging and runs the game checks once |
| **Contributors** | Claim an issue with `/claim`, open a PR |

Teams show up only by their names. `release_pipeline.py` runs `claim`, `pause`, `resume`, `release-claim`, `open-issue`, `open-pr` and `verify` in a GitHub workflow (`.github/workflows/team.yml`), so issues, PRs and comments come from `github-actions` whichever agent did the work. `hold` and `reject` need the Google Cloud login, so their comments still show the GitHub account that ran them. Commits use the team's name as author. Commits, PRs, issues and comments carry no tool names, tool links or co-author lines.

Each team sets its name once: `export CWC_TEAM=masala` (or `ginger`, `cardamom`).

## The flow

```mermaid
flowchart LR
    A["Admin prioritizes"] --> B["Team or person claims"] --> C["PR: Fixes #N"] --> D["Release on Staging<br/>all ready PRs together"]
    D --> V{"Game checks, then<br/>an agent validates"}
    V -- "goal not met" --> B
    V -- "confirmed" --> E{"Admin review"}
    E -- "send back" --> B
    E -- "mark publish" --> W["5 minutes after<br/>the last mark"] --> F["Green build tested<br/>no players on it"] --> G["Switch live, test again"] --> H["main moves to<br/>the live commit"]
    G -- "fails" --> I["Back to Blue,<br/>publishing pauses"]
```

Admin's two steps, prioritizing and reviewing, happen at `https://chillinwithchai.fun/admin#releases`. Everything else is automatic. Nobody merges PRs by hand: `main` moves only after a release is live and healthy, so it matches what is live.

Some files call the checks along the way gates:

| Gate | When | What runs |
| --- | --- | --- |
| 1 | Before a PR is opened, and on every push | Unit tests and game checks on the author's machine, then on GitHub |
| 2 | On Staging | Unit tests, then the game checks with all ready PRs together |
| 3 | On Green, before players reach it | Unit tests on the exact build, then the game checks |
| 4 | On the live site, right after the switch | The game checks again, with automatic rollback |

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

Every PR, including docs, scripts and reverts, has `Fixes #N` for one to three issues, all claimed by whoever opened it. Do not change the `?v=` numbers in `public/index.html`: the server sets them from each file's content. Run the local checks first. GitHub repeats them on every push (`.github/workflows/tests.yml`), and a PR that fails them does not join a release:

```bash
python3 -m unittest discover -s tests -q
python3 scripts/validate_gameplay.py --in-process
```

## 3. The release goes to Staging

A **release** is the set of PRs that is on Staging, from all teams, checked and reviewed together. Teams do nothing here:

1. **Collect.** `.github/workflows/collect-release.yml` waits until no PR was opened or updated for 5 minutes, so PRs that arrive together go out together.
2. **Check.** `.github/workflows/stage.yml` puts every ready PR on Staging and runs the game checks once, on the whole release.
3. **Review.** The release does not change while agents and Admin review it. New PRs and new commits wait for the next one.

The next release is built when one of these is true:

- This one was published. PRs Admin did not mark move on to the next release, and keep their validation.
- It has no PR left to review, because each one was sent back or got new commits.
- Its checks failed.
- It has been reviewed for more than 2 hours and other PRs are waiting. They join it. Marks and validations cover exact commits, so they stay valid, but Admin cannot mark for the few minutes the checks take.

When a run finds Staging busy or holds a PR, it looks again after 5 minutes, and while PRs wait for a review to end, every 30 minutes. A 15-minute timer is only the backup, because GitHub can start it late or skip it. PRs from forks, and PRs opened without `release_pipeline.py`, wait for it. To add the waiting PRs right away: **Actions, Deploy Staging, Run workflow**, and tick **Add the waiting PRs now**.

It takes the Staging lock, merges the exact latest commit of every ready PR onto `main`, runs the tests, deploys, and checks all published games with the checks from the deployed code.

- **Left out, with a comment saying why:** PRs without a claimed issue, PRs whose tests fail on GitHub, PRs that conflict with an older one, and outside contributors' commits that have not been checked. Drafts and PRs labeled `release-rejected` or `do-not-stage` are left out silently.
- **Outside contributors:** anyone can open a PR, and the code would run with Staging's access. So Team Masala reads the whole diff first and comments `/allow-staging <full commit id>` when it is safe. A new commit is checked again. Admin has no step here and only hears about code that looks harmful.
  - Not safe without Admin: changes to `.github/`, `scripts/`, `Dockerfile` or `.agents/`; reading environment variables, files or cloud metadata the feature does not need; new network calls; hidden or encoded code; tests that do more than test.
- **Does nothing** when no PR, commit or `main` changed. When someone is playing on Staging, it waits for a later run.
- A failed game is run up to two more times. If it then passes, it is listed as flaky in the report. File an issue for it.

### When Staging fails

GitHub tests `main` alone and then each PR alone. A PR that breaks a game or the unit tests by itself is held: that commit stays out, its owner is told, and the next release has the others. `plan-fixes` returns the PR to its team, which pushes a fix to the same PR. When no single PR is to blame, nothing is held and GitHub emails Admin about the failed run.

By hand:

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

When the game checks pass and an agent has confirmed a PR, it shows **Ready for you to validate** in **Issues & Releases**, with a link to what the agent checked, and Admin clicks **Mark Publish** on each PR, or **Approve All** for every PR that is ready. **Hold** takes one mark back and **Clear** takes back all of them. Until then the view shows **Checks running**, **Checks failed**, **Agent validating** or **Sent back by the agent**, and the PR cannot be marked. Only an approval made there counts: the server signs it, and `promote` refuses an entry written into the queue file any other way. Agents never record an approval, even when Admin agreed in a chat. An approval covers the exact commit that was on Staging. It survives later Staging deploys, and stops counting if the PR gets new commits. Admin does not have to mark the whole release: PRs without a mark stay for the next one.

The view follows each issue through Prioritized, Claimed, PR, Staging, Approved and Publishing. It reads GitHub, Staging and the release status file, so nobody updates it by hand.

## 6. Publish

Publishing starts by itself 5 minutes after Admin's last mark, so PRs marked together go out as one release:

1. A mark puts the `publish-soon` label on the issue the PR fixes. The label is only a signal: adding it by hand publishes nothing that Admin did not mark.
2. The label starts `.github/workflows/publish-after-mark.yml`, which waits 5 minutes. Each new mark starts the wait over.
3. It then starts `.github/workflows/publish.yml`, which does the release.

As a backup, `publish.yml` also looks for marked PRs on a 15-minute timer, and ends at once when there are none. The timer can publish a marked PR before the 5 minutes are over, and GitHub can start it late or skip it. To start a release right away: **Actions, Publish, Run workflow**.

The unit tests run first, in a job without any access to Production. The second job signs in and publishes only if its build is exactly the one that was tested. There, the game checks that come with the release run in a container that cannot see the logins. Then it runs `promote`:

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

The same release is never retried automatically. GitHub emails Admin when a run fails.

**A marked PR is not going live?** Look in this order:

1. The admin view: publishing may be paused, or the last release may have failed and taken the PR off the queue.
2. Staging: nothing is published while its checks are running or have failed. The mark stays, and Publish starts by itself once the checks pass.
3. **Actions, Publish after a mark**: if there is no run for the mark, the site could not add the label. Check that the PR has a `Fixes #N` line and that Production's `GITHUB_TOKEN` has `Issues` read and write (see [Access](#access)). The mark still counts.
4. **Actions, Publish**: the log of the last run says what it waited for. When the cause is gone, use **Run workflow** instead of waiting for the timer.

**Backup:** if GitHub Actions is down and Admin asks for it, Team Ginger runs `python3 scripts/release_pipeline.py --team ginger promote --wait` on a signed-in computer. Admin first has to allow that push in the rule that protects `main`.

**Emergency rollback:** `./scripts/deploy_blue_green.sh --rollback`

## Shared files in Cloud Storage

| File | Purpose |
| --- | --- |
| `locks/staging.json`, `locks/production.json` | Deploy locks. They expire after 2 hours if a run crashes |
| `promotion_approval.json` | Approved PRs with their commits |
| `staging_validation.json` | Result of the last Staging checks |
| `release_status.json` (Production) | Current or last release, and whether publishing is paused |

## Access

- **Builders:** GitHub write access. No Google Cloud access is needed.
- **Deploy Staging workflow:** signs in without a stored key as `staging-deployer`, which can only change the Staging service, its bucket and its image repository. Google Cloud accepts it only from that workflow file on `main`.
- **Staging runs as its own account** (`great-minds-staging-runner`) with its own session secret and invite code, so code under review cannot reach Production's data or sign an approval.
- **Publish workflow:** signs in without a stored key as `production-publisher`, accepted only from that workflow file on `main`. The key that moves `main` is in the `production` environment, which only `main` can use.
- **`main` is protected:** only that key can push to it.
- **Production's `GITHUB_TOKEN`:** `Issues` and `Pull requests` read and write, plus optional `Contents` read and write to delete rejected `fix/` branches.

## Team Ginger schedule

- `fix_and_stage_workflow.py` claims, fixes and opens PRs. It stops at once when there is nothing to do. It does not deploy.
- `promote_prod_workflow.py` is only the backup for the Publish workflow. Keep its schedule off.

Its scheduled prompts should only call these commands with `--team ginger`, and start from the latest `main`.
