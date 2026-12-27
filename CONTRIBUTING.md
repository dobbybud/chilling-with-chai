# Contributing to Chilling with Chai

Thank you for contributing to **Chilling with Chai** (`sivaedupuganti/chilling-with-chai`)!

Start by reading:
- **[`docs/DESIGN.md`](./docs/DESIGN.md)** — architecture, invariants, and the New Game Blueprint
- **[`docs/RELEASE_PROCESS.md`](./docs/RELEASE_PROCESS.md)** — how an issue becomes a live change
- **[`AGENTS.md`](./AGENTS.md)** — workspace rules shared by human and AI contributors

---

## Non-Negotiable Constraints

- **Zero backend dependencies:** Pure Python 3 standard library only. Do not add `pip` / third-party packages.
- **Zero frontend build step:** Vanilla HTML, CSS, and JS in `public/`. Do not introduce npm, bundlers, or transpilers.
- **No 1-phone Pass-and-Play modes:** Every game uses separate phones/devices per player (plus an optional shared TV/Host screen).
- **Both themes:** All UI/CSS changes must have high contrast in both light mode and dark mode (`html[data-theme="dark"]`).
- **No runtime files in git:** Never commit `data/arcade.json`, `data/starshot_verified.json`, `data/promotion_approval.json`, `data/staging_validation.json`, `data/release_status.json`, `data/rooms/`, `.env`, `.env.local`, or `.worktrees/`.

---

## Local Setup

```bash
# 1. Clone the repository
git clone https://github.com/sivaedupuganti/chilling-with-chai.git
cd chilling-with-chai

# 2. Run the server (Python 3 standard library only — no install step!)
python3 server/app.py
```

Open `http://localhost:3000` (or the LAN URL printed in your terminal to test on phones/tablets on the same Wi-Fi).

---

## Finding Work & Branching

1. **Issue selection:** Look for open issues labeled `P0`, `P1`, `urgent`, `priority:high`, `prioritized`, or `needs-rework` (avoid issues labeled `needs-human`, which are paused for owner review).
2. **Read all comments first:** Issues labeled `needs-rework` include exact feedback from Staging review — every comment is a mandatory requirement.
3. **Claim it before you start:** Comment `/claim` on the issue. It gets a `claimed:<your-name>` tag, and nobody else will work on it. You can hold 2 at a time. Comment `/unclaim` to give one back. Issues that already have a `claimed:` tag or an assignee are taken.
4. **Create an independent branch from `origin/main`:**
   ```bash
   git fetch origin main
   git checkout -B fix/issue-<NUMBER> origin/main
   ```
   - Never stack your branch on another open PR branch.
   - If `fix/issue-<NUMBER>` already exists from a previously rejected PR, use `fix/issue-<NUMBER>-r2`.

---

## Mandatory Local Checks (Gate 1)

Before opening or updating a PR, run all three checks:

```bash
# 1. Full unit test suite
python3 -m unittest discover -s tests -q

# 2. Full multiplayer gameplay validation (zero sockets, tests all published games)
python3 scripts/validate_gameplay.py --in-process

# 3. Check clean mergeability against other open PR branches (optional if none touch your files)
git fetch origin
git merge-tree --write-tree origin/<other-open-branch> HEAD
```

> Tip: To test against a real ephemeral HTTP + SSE server locally, run `python3 scripts/validate_gameplay.py --local`.

---

## Adding or Publishing a New Game

New games must follow the **New Game Blueprint** in [`docs/DESIGN.md`](./docs/DESIGN.md#adding-or-publishing-a-new-game-blueprint) and include validation updates in the **same PR**:

1. Seed the game in `server/store.py` (`_default_games()`, `maxPlayers >= 40`).
2. Follow `Phases`, host-only `403` guards, `serialize_room_for_client` viewer-scoped privacy, and JSON-serializable room snapshots (`server/room_persistence.py`).
3. Support TV/Host + Phone layouts in light & dark mode (no 1-phone Pass-and-Play).
4. Add an end-to-end validator in `scripts/validate_gameplay.py` (`GAME_VALIDATORS`, plus `PUBLISHED_EXPECTED_GAMES` if published and `CORE_STATIC_ASSETS` if adding a new `public/*.js`).
5. Register the game's source files in `GAME_FILE_SIGNATURES` inside `scripts/release_pipeline.py`.
6. Add focused unit tests in `tests/`.

`scripts/validate_gameplay.py` dynamically discovers all published games from `/api/arcade/games` and **fails loudly** if a validator is missing.

---

## Opening a Pull Request

1. Every PR must be for an issue **you claimed**, including docs and script changes. Write `Fixes #<NUMBER>` in the description for each issue it fixes. Related issues can share a PR (up to 3). If there is no issue yet, open one and claim it.
2. Fill out the PR template checklist (`.github/PULL_REQUEST_TEMPLATE.md`) and mark the PR ready for review. Drafts are not deployed.
3. **What happens next:**
   - **Shared Staging:** Ready PRs from everyone go to Staging together as one release, and all published games are checked. While a release is reviewed, new PRs wait for the next one. If yours is left out, a comment says why. A PR from outside the team waits until Team Masala has read each new commit, because its code runs there.
   - **Validation:** An agent that did not write the change checks on Staging that it does what the issue asked for, and comments the result on your PR. If something is missing, push a fix to the same PR.
   - **Admin review:** Admin tries it on Staging and marks it for publishing or sends it back with feedback. Your PR stays open if it is sent back: push a fix and it is picked up again. New commits after approval need a new review.
   - **Production:** Publishing starts 5 minutes after Admin's last mark, so PRs marked together go out as one release. The new version is tested next to the live site, switched live, and checked again. Only then does `main` move, your issue closes, and GitHub shows your PR as merged. Nobody merges PRs by hand.
   - **If a release fails:** The PRs in it get a comment and stay open. Admin has to mark them again.
