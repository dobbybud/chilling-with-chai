# Chilling with Chai ☕🎮

A zero-dependency, real-time multiplayer **Community Party Game Arcade** built for **TV browsers**, **iPads**, **laptops**, and **phones**.

Play live at **[chillinwithchai.fun](https://chillinwithchai.fun)**.

- **Zero backend dependencies**: Pure Python 3 standard library (`ThreadingHTTPServer` + Server-Sent Events + atomic JSON persistence).
- **Zero frontend build step**: Vanilla HTML, CSS, and JavaScript with an offline QR code generator, synthesized Web Audio SFX, and HTML5 Canvas gameplay.
- **No player accounts required**: Open a game on the TV or laptop, scan the QR code (or type the 4-letter room code) on any phone, and play instantly.
- **Built for big living-room parties**: Supports up to **40 players per game** (hard cap **50**) on the same shared Wi-Fi network without throttling or room caps.
- **Auto spell-check built in**: Both **Great Minds** and **Shooting Stars** automatically fix typos and match spelling variants while protecting distinct valid words.
- **Releases run on GitHub, without downtime**: Every ready PR is tried on a shared Staging site, the owner marks what should go live, and GitHub publishes it with a Blue/Green switch. Per-room snapshots, silent SSE reconnects and a ~2-second rollback keep active games alive across updates.
- **Owner Admin & Issue Triage**: Single owner-only dashboard on Production (`/admin`) with real-time analytics, GitHub issue priority triage (`P0`/`P1`/`prioritized`), and per-PR marks for publishing.
- **Built-in player feedback**: Tap **Help improve** in the top bar anytime mid-game to suggest features or report bugs straight to GitHub Issues — similar asks auto-upvote without interrupting your round.

**Documentation:** [Design & Architecture](./docs/DESIGN.md) · [Contributing Guide](./CONTRIBUTING.md) · [Release Process](./docs/RELEASE_PROCESS.md) · [Agent Rules](./AGENTS.md)

---

## Built-In Arcade Games

All **8 published games** support **up to 40 simultaneous players** and are ranked daily on the Arcade Hub based on live room activity:

| Game | Mode | Players | Bank Size | Description |
| --- | --- | :---: | :---: | --- |
| **🧠 Great Minds** | Word Match (`blank-slate`) | 2–40 | **267** cue cards | Fill in the blank with one word — match **exact 1 friend** for `+3` or a crowd of 3+ for `+1`. Includes automatic spell-check, variant matching, and host merge/split controls. |
| **🌠 Shooting Stars** | Space-Launch Trivia (`starshot`) | 2–40 | **225** prompts | Think obscure! Type the rarest valid answer you know to blast your rocket farthest across 7 altitude tiers (`+10` to `+100 pts` / `1,000 km`), with auto spell-check and optional live Gemini fact-checking. |
| **🎵 Melody Maestro** | Audio Movie Trivia (`trivia`) | 1–40 | **74** song clips | Listen to 15-second Hollywood, Bollywood, and Telugu movie song clips played on the host TV/laptop and guess the film fast on your phone, with speed and streak bonuses. |
| **🕵️ English Codenames** | Team Word Grid (`codenames`) | 2–40 | **1,015** words (48 themes) | Classic 5×5 Red vs. Blue word association with a private Spymaster color key, Operatives board, and safe 2-per-game Spymaster clue hints. |
| **🕵️ తెలుగు Codenames** | Team Word Grid (`codenames`) | 2–40 | **808** words (72 themes) | 5×5 Telugu-in-English Codenames (with Telugu script support), separate Spymaster color key & Operatives board, and curated Telugu clue-theme hints. |
| **🎯 Trivia Showdown** | Solo Sprint / Team Blitz (`trivia`) | 2–40 | **555** questions | Switch between **Solo Sprint** (answer fast for `+1` speed bonus, first to reach the target score wins) and **Team Blitz** (2–4 teams + Scribes racing a fixed clock across 1–5 equal rounds per team — most points wins!). |
| **🏁 Flag Quest** | World Flag Trivia (`trivia`) | 1–40 | **155** country flags | Identify flags from 155 countries around the globe — `+3` for every right answer and `0` for wrong (lose nothing!). |
| **🎭 Quick Bluff** | Prompt & Vote (`prompt-vote`) | 3–40 | **12** prompts | Secretly write the funniest answer to a party prompt, then vote anonymously for your favorite (`+2` per vote received). |

> **Staging (unpublished):** **🫧 Bubble Hop** (`bubble-pop`) is currently moved to staging (`published: false`) and hidden from the live Arcade Hub.
>
> On container startup, `server/store.py` automatically seeds all built-in games, syncs upgraded question/word decks, and enforces 40-player caps into the persistent `arcade.json` store without overwriting existing room stats or user data.

### Great Minds Auto Spell-Check

Great Minds (`server/spell_fix.py`) automatically cleans up spelling during Reveal so typos never cost a pair match:

- **Fixes typos & misspellings**: Missing/doubled/transposed/phonetic errors (`Choclate` + `Chocolat` → `CHOCOLATE`, `Strawbery` → `STRAWBERRY`, `Sandwhich` → `SANDWICH`, `Ice creem` → `ICE CREAM`).
- **Matches standard variants**: US/UK spellings (`Color` / `Colour`, `Gray` / `Grey`, `Donut` / `Doughnut`), spacing/compounds (`Ice cream` / `Icecream`), accents (`Café` / `Cafe`), leading articles (`The Moon` / `Moon`), and regular plurals (`Cookie` / `Cookies`).
- **Pairs OOV / proper-noun typos**: Fuzzy-matches brands and names between players (`Pikachu` + `Pikachuu`).
- **Zero false merges on distinct valid words**: Never merges distinct known English words (`House` vs `Mouse`, `Night` vs `Light`, `Cream` vs `Dream`, `Shorts` vs `Short`, `News` vs `New`), and never corrupts short cultural/brand words (`Chai`, `Boba`, `Dosa`).
- **Transparent & overrideable**: Cards show a subtle `✨` spell-fix note with each player's original text, and the Host can still split (`✕`) or merge any cards manually.

---

## Quick Start

### Run Locally

```bash
python3 server/app.py
```

The server prints both your local URL and your Wi-Fi/LAN URL:

```text
  Chilling with Chai is running!
  Local:   http://localhost:3000
  Network: http://192.168.1.42:3000  (open on TV, iPad, or phones!)
```

### Run with Docker

```bash
docker build -t chilling-with-chai .
docker run -p 8080:8080 \
  -e PORT=8080 \
  -e GITHUB_REPO="sivaedupuganti/chilling-with-chai" \
  -e GITHUB_TOKEN="ghp_optional_issues_token" \
  -e GEMINI_API_KEY="optional_gemini_key" \
  chilling-with-chai
```

### Environment Variables

See [`.env.example`](./.env.example) for the configuration template:

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `3000` (`8080` in Docker) | HTTP server listen port |
| `ARCADE_DATA_DIR` | `./data` | Persistent directory for `arcade.json`, `starshot_verified.json`, `promotion_approval.json`, and `rooms/` snapshots |
| `APP_ENV` | `production` | Runtime environment (`production` or `staging`; Staging redirects `/admin` to Production) |
| `PRODUCTION_URL` | `https://chillinwithchai.fun` | Canonical Production URL (used by Admin & Staging redirects) |
| `STAGING_URL` | `https://great-minds-staging-4tmq3f3fcq-uc.a.run.app` | Isolated Staging preview URL queried by Production `/admin#releases` |
| `GOOGLE_CLIENT_ID` | *(unset)* | Google OAuth Client ID for owner-only Sign-In on `/admin` |
| `ADMIN_EMAIL` | *(owner email)* | Owner email permitted to access `/admin` analytics and release controls |
| `ADMIN_INVITE_CODE` | *(unset)* | Local/dev passcode fallback when `GOOGLE_CLIENT_ID` is unset |
| `GITHUB_REPO` | `sivaedupuganti/chilling-with-chai` | Target GitHub repo for player feedback & bug reports |
| `GITHUB_TOKEN` | *(unset)* | Fine-grained PAT. `Issues: Read and write` is enough for player feedback. The admin view also needs `Pull requests: Read and write` (see [Access](./docs/RELEASE_PROCESS.md#access)) |
| `GEMINI_API_KEY` | *(unset)* | Optional Gemini API key for Shooting Stars live fact-checking & semantic issue matching |
| `GEMINI_VALIDATOR_MODEL` | `gemini-3.5-flash-lite` | Optional Gemini model override |
| `DEFAULT_MAX_PLAYERS` | `40` | Default per-room player limit |
| `MAX_PLAYERS_PER_ROOM` | `50` | Hard ceiling for players in a single room |
| `MAX_ROOMS` | `2000` | Max concurrent rooms in memory |
| `MAX_SSE_PER_ROOM` | `120` | Max concurrent SSE streams per room |
| `MAX_SSE_PER_IP` | `200` | Max concurrent SSE streams per shared Wi-Fi NAT IP |
| `MAX_SSE_GLOBAL` | `3000` | Global SSE connection ceiling |

---

## How a Change Goes Live

1. **Prioritize.** The owner prioritizes an issue in the [admin view](https://chillinwithchai.fun/admin#releases).
2. **Build.** A team or contributor claims it and opens a PR with `Fixes #N`. Every push runs the quick tests.
3. **Release.** GitHub collects the ready PRs of all teams into one release, puts it on the shared [Staging site](https://great-minds-staging-4tmq3f3fcq-uc.a.run.app) and plays through every published game once. The release then stays as it is while it is reviewed. Later PRs join the next one.
4. **Validate.** An agent that did not write the change checks on Staging that it does what the issue asked for.
5. **Mark.** The owner tries it on Staging and clicks **Mark Publish** or **Reject**.
6. **Publish.** 5 minutes after the last mark, GitHub tests the marked PRs together, checks the new version without players, switches the live site to it, and checks again. If a check fails after the switch, the previous version comes back.
7. **`main` follows.** Only after the live site passes does `main` move to that commit. The PRs show as merged and their issues close.

Steps 1 and 5 are the owner's. Nobody merges PRs or pushes to `main` by hand, so `main` matches what is live. The full rules, and what happens when a step fails, are in [`docs/RELEASE_PROCESS.md`](./docs/RELEASE_PROCESS.md).

| Workflow | What it does | Starts |
| --- | --- | --- |
| [`tests.yml`](./.github/workflows/tests.yml) | Runs the unit tests and plays every game on a local server | On every push |
| [`collect-release.yml`](./.github/workflows/collect-release.yml) | Waits until no PR was opened or updated for 5 minutes, then starts Deploy Staging | When a PR is opened, updated, closed or sent back |
| [`stage.yml`](./.github/workflows/stage.yml) | Puts the next release on Staging and checks all games, unless a release is still being reviewed | After PRs are collected, after each release, on a backup timer, or by hand |
| [`publish-after-mark.yml`](./.github/workflows/publish-after-mark.yml) | Waits 5 minutes after the last mark, then starts Publish | When the owner marks a PR |
| [`publish.yml`](./.github/workflows/publish.yml) | Publishes what the owner marked, and nothing else | After a mark, on a backup timer, or by hand |
| [`claim.yml`](./.github/workflows/claim.yml) | Handles `/claim` and `/unclaim` comments on issues | On a comment |
| [`team.yml`](./.github/workflows/team.yml) | Runs the teams' claims, issues, PRs and validation results | When a team runs `release_pipeline.py` |

See the runs under [Actions](https://github.com/sivaedupuganti/chilling-with-chai/actions).

---

## Owner Admin, Staging & Production

### Single Admin Dashboard (`chillinwithchai.fun/admin`)

Production hosts the single owner-only Admin dashboard (secured via Google Sign-In for `ADMIN_EMAIL`; visiting `/admin` on Staging automatically redirects to `https://chillinwithchai.fun/admin#releases`):

- **📊 Analytics (`/admin#analytics`)**: Live active rooms, players, SSE connections, 30-day game activity trends, daily Arcade Hub ranking recalculation, and deployment capacity health.
- **🚀 Releases & PRs (`/admin#releases`)**:
  - **Publish queue**: Shows each PR on Staging, the result of the game checks and what the agent checked. **Mark Publish** appears once both have passed. **Hold** takes a mark back, **Clear** takes all of them back, and **Reject** sends a PR back with your feedback while the others continue.
  - **Release status**: Shows what is being published, why the last release failed, and **Resume publishing** when a failure has paused it.
  - **Issue Triage — Prioritized Fix Queue**: Confirm and label open player feedback issues (`P0`, `P1`, or `prioritized`) so the teams pick up only owner-approved work.

### Staging (`great-minds-staging`)

Staging runs on a dedicated Cloud Run service (`great-minds-staging`, backed by the isolated `gs://great-minds-party-8472-staging-data` bucket) so open PRs can be previewed and validated together across **every published game** without touching Production:

```bash
python3 scripts/validate_gameplay.py --in-process      # Fast zero-socket multiplayer validation (all games)
python3 scripts/validate_gameplay.py --local           # Full HTTP+SSE validation on ephemeral local server
export CWC_TEAM=masala                                 # masala, ginger or cardamom
python3 scripts/release_pipeline.py plan-fixes         # Issues this team may pick up
python3 scripts/release_pipeline.py claim --issues 16  # Claim before starting work
```

### Zero-Downtime Blue/Green Production Rollout (`great-minds`)

Production runs on Google Cloud Run (`great-minds` in `us-central1`) with a persistent GCS bucket mounted at `/data` (`ARCADE_DATA_DIR`). Active rooms persist atomically to `/data/rooms/<CODE>.json`, and `SIGTERM` triggers a graceful flush + silent SSE reconnect so live games continue seamlessly across revision cutovers.

The Publish workflow runs `release_pipeline.py promote`, which calls [`scripts/deploy_blue_green.sh`](./scripts/deploy_blue_green.sh). The only deploy command to run by hand is the emergency rollback:

```bash
./scripts/deploy_blue_green.sh --rollback        # ~2-second rollback to the previous version (Blue)
```

Check live service health and active room counts anytime:

```bash
curl -s https://chillinwithchai.fun/api/health | python3 -m json.tool
```

---

## Help Me Improve (GitHub Issues Feedback)

Players can open the **Help Me Improve** drawer from the top bar without leaving their room or interrupting live SSE game updates:

- **Duplicate detection & auto-upvote**: Matches paraphrased asks deterministically (with optional Gemini semantic matching) and upvotes existing open issues automatically.
- **Privacy-first context chips**: Players choose exactly which context fields to attach; deselected fields are omitted and tokens/secrets are scrubbed before posting.
- **Kid-safe & anti-spam guards**: Validates submissions and falls back gracefully with a pre-filled GitHub New Issue link when `GITHUB_TOKEN` is unset.

---

## Project Layout

```text
├── server/
│   ├── app.py                  # ArcadeHTTPServer, REST API, /api/health, Admin/Releases API, SSE & SIGTERM drain
│   ├── auth.py                 # Owner-only Google Sign-In verification & signed HttpOnly admin sessions
│   ├── game_logic.py           # Multi-template room state machine & viewer-scoped serialization
│   ├── spell_fix.py            # Great Minds offline spell-check, US/UK & OOV typo grouping engine
│   ├── room_persistence.py     # Per-room atomic JSON snapshots (/data/rooms/<CODE>.json) for handoff
│   ├── store.py                # Atomic JSON persistence, analytics, promotion queue, daily ranking & seeding
│   ├── github_feedback.py      # Direct GitHub Issues feedback, PR listing, issue priority labels & auto-upvoting
│   ├── live_validator.py       # Optional Gemini live fact-checker with caching & offline fallback
│   ├── security.py             # Shared-Wi-Fi rate limiter, abuse guard, kid-safe filter & origin checks
│   ├── prompts.py              # 267 Great Minds cue cards
│   ├── trivia_bank.py          # 555 kid-safe Trivia Showdown questions
│   ├── flag_bank.py            # 155 world country flags for Flag Quest
│   ├── melody_bank.py          # 74 verified Hollywood, Bollywood & Telugu movie song clips
│   ├── starshot_bank*.py       # 225 Shooting Stars prompts across core + packs 1–4
│   ├── english_words.py        # 1,015 English Codenames words & 48 clue themes
│   ├── telugu_words.py         # 808 Telugu Codenames words (English + Telugu script)
│   └── telugu_clues.py         # 72 curated Telugu clue themes for Spymaster hints
├── public/
│   ├── index.html              # SPA shell, How to Play & Rename modals
│   ├── app.js                  # Arcade Hub, multiplayer views, silent SSE reconnect & URL router
│   ├── admin.js                # Unified Production Admin dashboard (Analytics, Releases & Issue Triage)
│   ├── styles.css              # Light & dark themes and responsive TV/mobile layout
│   ├── starshot.js             # Shooting Stars space-launch visuals & UI
│   ├── bubble-hop.js           # 60fps HTML5 Canvas Bubble Hop game
│   ├── feedback.js             # Non-intrusive Help Me Improve drawer
│   ├── audio.js                # Web Audio API synthesized sound effects
│   └── qr.js                   # Offline QR code generator
├── scripts/
│   ├── deploy_blue_green.sh    # Blue/Green deploy step with automatic rollback, called by release_pipeline.py promote
│   ├── deploy_staging.sh       # Staging deploy step, called by release_pipeline.py stage
│   ├── release_pipeline.py     # Release commands (claim, open-pr, stage, verify, hold, reject, promote)
│   ├── release_support.py      # GitHub, claims, deploy locks and combined builds for the pipeline
│   ├── validate_gameplay.py    # All-games multiplayer HTTP+SSE validation suite (auto-discovers published games)
│   └── workflows/              # Agent workflow scripts (fix_and_stage; promote_prod is only a backup)
├── .agents/                    # Checked-in workspace skills & 7 specialist agents for automated triage/QA
├── .github/                    # Workflows (Staging, publishing, claims) & the pull request template
├── tests/                      # Standard-library unittest suite (game logic, privacy, security, Blue/Green, pipeline)
├── docs/
│   ├── DESIGN.md               # Live system design, privacy invariants & New Game Blueprint
│   ├── RELEASE_PROCESS.md      # How an issue becomes a live change, and what happens when a step fails
│   └── specs/                  # Historical design & architecture specifications
├── CONTRIBUTING.md             # Contributor setup, branching, Gate 1 checks & PR flow
├── AGENTS.md                   # Always-on rules shared by human and AI contributors
├── Dockerfile                  # Zero-dependency python:3.12-slim container
└── .env.example                # Configuration reference
```

---

## Contributing & Tests

See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for local setup, branching, and the New Game Blueprint. Before opening a PR, run **Gate 1**:

```bash
python3 -m unittest discover -s tests -q
python3 scripts/validate_gameplay.py --in-process
```
