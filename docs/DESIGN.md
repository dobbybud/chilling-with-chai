# Chilling with Chai — System Design & Architecture

This document is the up-to-date architecture reference for **Chilling with Chai** (`sivaedupuganti/chilling-with-chai`). For historical design specs, see [`docs/specs/`](./specs/). For how changes are tested and released, see [`docs/RELEASE_PROCESS.md`](./RELEASE_PROCESS.md). For contributor setup, see [`CONTRIBUTING.md`](../CONTRIBUTING.md).

---

## Core Design Principles (Non-Negotiable)

1. **Zero backend dependencies:** Pure Python 3 standard library only (`ThreadingHTTPServer` + Server-Sent Events + atomic JSON persistence). Never add `pip` packages.
2. **Zero frontend build step:** Vanilla HTML (`public/index.html`), CSS (`public/*.css`), and JavaScript (`public/*.js`). Never add npm, webpack, or bundlers.
3. **Separate devices per player (no 1-phone Pass-and-Play):** Every game is built for each player to use their own phone/device, plus an optional shared TV/Host screen.
4. **Big living-room party scale:** Every published game supports **up to 40 players/room** (hard cap **50**) on a shared Wi-Fi NAT IP without throttling players out.
5. **High-contrast light & dark themes:** All UI and CSS changes must remain readable in both light mode and dark mode (`html[data-theme="dark"]`).

---

## High-Level Architecture

```mermaid
flowchart LR
    TV["TV / Host Browser<br/>public/index.html + app.js"]
    Phone["Player Phones (up to 40/room)<br/>public/*.js"]
    Admin["Owner Admin<br/>/admin (Prod only)"]

    subgraph Server["Pure Python 3 Server (Cloud Run, max_instances=1)"]
        HTTP["server/app.py<br/>ThreadingHTTPServer + REST + SSE"]
        Logic["server/game_logic.py<br/>State Machine + Privacy Scoper"]
        Sec["server/security.py & auth.py<br/>Rate Limits, Kid-Safe Filter, OAuth"]
        Persist["server/room_persistence.py<br/>Per-Room Atomic Snapshots"]
        Store["server/store.py<br/>Catalog, Analytics, Queues"]
        GH["server/github_feedback.py<br/>Issues, Labels, PR Lists"]
    end

    GCS[("GCS Bucket mounted at /data<br/>arcade.json · rooms/*.json")]

    TV -- "POST /api/action + GET /api/events (SSE)" --> HTTP
    Phone -- "POST /api/action + GET /api/events (SSE)" --> HTTP
    Admin -- "Google Sign-In (ADMIN_EMAIL)" --> Sec
    HTTP --> Sec
    HTTP --> Logic
    HTTP --> Store
    HTTP --> Persist
    HTTP --> GH
    Store --> GCS
    Persist --> GCS
```

### Runtime Environments

| Environment | Cloud Run Service | URL | Data Bucket | Admin Access |
| --- | --- | --- | --- | --- |
| **Production** | `great-minds` | `https://chillinwithchai.fun` | `gs://great-minds-party-8472-data` | Owner-only via Google OAuth (`ADMIN_EMAIL`) |
| **Staging** | `great-minds-staging` | `https://great-minds-staging-4tmq3f3fcq-uc.a.run.app` | `gs://great-minds-party-8472-staging-data` | Redirects `/admin` → Production `/admin#releases` |

---

## Backend Module Responsibilities

| Module | Responsibility |
| --- | --- |
| `server/app.py` | HTTP router, REST APIs (`/api/health`, `/api/arcade/games`, `/api/action`, `/api/events` SSE, `/api/analytics/*`), background timer ticker, empty-room cleanup on last `leave_room`, and graceful `SIGTERM` room flush. |
| `server/game_logic.py` | Pure multi-template room state machine (`Phases`: `lobby`, `writing`, `voting`, `reveal`, `scored`, `finished`) and viewer-scoped serialization (`serialize_room_for_client(room, viewer_id)`). |
| `server/cube_count.py` | Generates gravity-supported Cube Count puzzles, projects visible faces and validates counts. |
| `server/room_persistence.py` | Atomic per-room JSON snapshots (`/data/rooms/<CODE>.json`) enabling zero-downtime Blue/Green handoff with lazy room hydration on the new revision. |
| `server/store.py` | Persistent `arcade.json` store, built-in game seeding (`_default_games()`), daily Arcade Hub ranking, and analytics. |
| `server/auth.py` | Owner-only Google Sign-In verification and signed `HttpOnly` admin sessions. |
| `server/security.py` | Shared-Wi-Fi rate limiting, abuse guards, kid-safe content filter, and origin validation. |
| `server/github_feedback.py` | Player feedback issue creation and upvoting, PR listing, and issue priority triage. |
| `server/spell_fix.py` | Offline spell-check, US/UK variant normalization, and OOV typo grouping for Think Alike. |
| `server/live_validator.py` | Optional Gemini-backed live fact validation for Shooting Stars with persistent cache and deterministic offline fallback. |
| `server/*_bank*.py`, `server/*_words.py`, `server/*_clues.py`, `server/prompts.py` | Curated game prompt, trivia, flag, melody, and Codenames word/clue banks. |

---

## Frontend Architecture (`public/`)

`public/index.html` loads one script and one stylesheet per game or feature, so that unrelated changes rarely touch the same file. The scripts share one global scope: a function or variable name can be used only once, and `app.js` comes last because it starts the page. Rules in a later stylesheet win over earlier ones.

- **Shared:** `core.js` (state, session, API calls, topbar), `connection.js` (SSE and reconnecting), `growth.js`, `dialogs.js` (rules, leave, switch game), `app.js` (URLs, which screen to show, page-wide events), `styles.css` (light and dark theme tokens with `html[data-theme="dark"]`, layout, shared screens) and `phone.css` (loaded last).
- **Hub and rooms:** `hub.js`, `hub.css` and `join.css` (Arcade Hub, join links, invites), `room.js` (screens most games share), `winner.js`.
- **Home-page news:** `news.js` supplies one dated link that the hub hides after 14 days. The current link (Hidden Artist) opens the holiday guide in `server/seo_pages.py`, where Hidden Artist is the first game and the guide points hosts to the Holiday theme in Quick Bluff and Trivia Showdown.
- **Games:** `codenames.*`, `imposter.*`, `keep-one.*`, `mind-dial.*`, `most-likely.*`, `hold-the-clock.*`, `two-thirds.*`, `tipping-point.*`, `trivia.*` (also Flag Quest and Melody Maestro), `starshot-view.js` with `starshot.css`, and `bubble-view.js` with `bubble-hop.css`.
- **Cube Count:** `cube-count.js` draws the isometric stack, phone keypad and reveal grid. `cube-count.css` styles the phone and TV layouts.
- **Other modules:** `public/starshot.js` (launch animation, also loaded on `/daily`), `public/daily.js` (the `/daily` page, served by `server/daily.py`, reusing `public/starshot.js` and `public/starshot.css` for the prompt card and animated rocket launch, with `public/daily.css` matching the Arcade’s fonts, heading scale, page gradients, and primary action colors), `public/bubble-hop.js` (unpublished on Staging), `public/audio.js` (Web Audio SFX), `public/qr.js` (offline QR generator), `public/feedback.js` (Help Me Improve drawer), `public/admin.js` (Production owner dashboard).

---

## Hard Gameplay & Privacy Invariants

All multiplayer state updates pass through `serialize_room_for_client(room, viewer_id)` in `server/game_logic.py`:

| Template | Games | Critical Invariants |
| --- | --- | --- |
| `blank-slate` | `great-minds` | Hide other players' answers during `writing`; auto spell-fix pairs typos without merging distinct valid words (`HOUSE` vs `MOUSE`); each player earns one point per other matching answer. |
| `starshot` | `starshot` | Never leak `tiers` during `writing`; host-only (`403`) override via `starshot_override_tier`; 6 altitude tiers + `scrubbed` (`0`). Spelling is never auto-corrected in multiplayer (only case, accents, punctuation, plurals and a leading article are ignored) and the host can award a misspelled answer on reveal; solo `/daily` (no host) still accepts near misses. |
| `trivia` | `trivia-showdown`, `melody-movie-maestro`, `flag-quest` | Hide `answerIndex` and `songTitle` during `writing`; `melody-movie-maestro` sends `audioUrl` **only** to Host (`viewer_id == room["hostId"]`); non-hosts get `""`. Team Blitz enforces 1 Scribe per team. |
| `prompt-vote` | `quick-bluff` | During `voting`, strip `playerId` (`""`) and `votes` (`0`); reject self-votes; `+2` per vote received. |
| `most-likely` | `most-likely-to` | A player can show their own pick on demand during voting. The host and TV show no individual picks. Individual votes are erased once counted and the room sees only totals; other players' `score` and `lastDelta` stay `0` until `finished` (a new point gives a vote away); fewer than 2 votes = no result; ties share the title and the `+1`; host-only (`403`) skip and early reveal. |
| `keep-one` | `keep-one` | Two steps: `writing` (pick two of `1..8`, `1..12` or `1..20`, by room size) and `voting` (keep one). A player's two cards go only to that player while picking; the kept card goes only to its player until the reveal. The lowest card nobody else kept gets `+1`. A player who shows no cards sits the round out. With more than 12 players, the player's own button is pinned to the bottom of the phone while they still have to tap it, and the host's pinned button waits until then, so the two never overlap. The host's buttons ignore taps for 1.5 seconds after the screen or the host's own cards change, so a second tap does not end a step or skip a result. Rules in `server/keep_one.py`. |
| `mind-dial` | `mind-dial` | Only the clue giver receives `secretTarget`, and only while the round runs; a player's dial goes to nobody else until the reveal. The timer starts with the clue. Host-only (`403`) reveal and change of clue giver; the clue giver may also swap the card before the clue. Rules in `server/mind_dial.py`. |
| `hold-the-clock` | `hold-the-clock` | During `holding` and `reveal`, a player's `remainingMs`, `isHolding`, and `currentBidMs` are sent only to that player (`null`/`false`/`0` to others and TV). Hold start/end sends only to the caller (never broadcasts to TV/others). No winning bid duration, `roundHistory`, or `finalBreakdown` is sent until `finished`. Host-only (`403`) start, end round, next round, lock scores, and reset. Rules in `server/hold_the_clock.py`. |
| `two-thirds` | `two-thirds` | A player's number goes only to that player until the reveal. Closest to two thirds of the average scores `+2` (`+3` on the rounded target), ties share it, and in the second half a number picked twice cannot win. Host-only (`403`) early reveal. Rules in `server/two_thirds.py`. |
| `tipping-point` | `tipping-point` | During `writing`, each player's `platform` and `weight` go only to `viewer_id == player.id`; others and TV get `null` (only `submitted`). Secret picks live in `tippingPoint.loads`, never `player.answer`. `total == limit` is safe (`+weight`); `total > limit` tips (`-weight`, floored at `0`). Limit is `13` for `<= 7` players, `ceil(playerCount * 1.9)` for `8–40`. Rules in `server/tipping_point.py`. |
| `cube-count` | `cube-count` | During `writing`, viewers receive projected faces and lock-in progress. A player sees only their own count. The exact total, column heights and all submission timing stay private. Reveal sends the total, height grid, counts and speed bonus. |
| `codenames` | `english-codenames`, `telugu-codenames` | 25 unique cards (`9/8/7/1`), `0/25` overlap on `next_round`; Operatives & TV Displays get `viewerCanSeeKey: false`, `hints: []`, `hintsLeft: 0`, and `role: "hidden"` for unrevealed cards; hints (max 2/game) never target the unrevealed assassin. |

Quick Bluff shows the highest-voted answers first after each round, including the last round on the game winner screen. On phones, the winners list uses the available height to show more of a tie. Large ties scroll within the list, keeping the host’s next action in reach. Players can expand the remaining answers to see each writer and vote total.

### Room Lifecycle & Zero-Downtime Handoff

- On **last player `leave_room`** with no remaining SSE subscribers, the room is immediately removed from memory and its snapshot is marked deleted.
- `GET /api/health` counts `activeRooms` strictly as non-preview rooms with at least 1 player or 1 active SSE connection (empty ghost rooms are excluded).
- An open stream sends a `ping` message after 5 seconds of silence (`SSE_PING_SECONDS`). When a phone hears nothing for 15 seconds (`STREAM_SILENT_MS` in `public/connection.js`), its connection has died without an error, so it fetches the room again and opens a new stream.
- On **`SIGTERM`**, the server flushes active room snapshots to `/data/rooms/<CODE>.json` and sends a `reconnect` SSE event so clients seamlessly hydrate on the new Green revision.
- While it has rooms, each revision asks the site's own address every 2 seconds which revision is live. When traffic has moved to another one (a release or a rollback), it saves unsaved changes, drops the rooms from memory and sends the same `reconnect` event, so open games move within seconds instead of staying on the old revision.

---

## Adding or Publishing a New Game (Blueprint)

Every new game must follow the exact same patterns and ship with automated multiplayer validation in the **same PR**:

1. **Seed in `server/store.py`:** Add to `_default_games()` with unique `id`/`slug`, `template`, `minPlayers`, `maxPlayers: 40`, default `settings`, and `content` (place large banks in `server/<game>_bank.py`).
2. **Engine & actions (`server/game_logic.py` + `server/app.py`):** Reuse `Phases`, route through `/api/action`, enforce `403` on host-only actions, and broadcast via `broadcast_room`.
3. **Privacy (`serialize_room_for_client`):** Strip secret answers, roles, tiers, or host-only media per `viewer_id`.
4. **Persistence (`server/room_persistence.py`):** Keep room state JSON-serializable (or add explicit roundtrip logic like Starshot) for Blue/Green handoff.
5. **UI (`public/`):** Pure vanilla HTML/CSS/JS with TV/Host + Phone views and light + dark contrast (`html[data-theme="dark"]`). **No 1-phone Pass-and-Play mode.**
6. **Mandatory Validation & Release Wiring** (enforced by the tests on every PR and on Staging):
   - Add an end-to-end `RoomSession` validator to `GAME_VALIDATORS` in `scripts/validate_gameplay.py` covering setup, SSE sync, `403` host guards, viewer-scoped privacy, scoring, win condition, `reset_game`, and clean `leave_room` teardown.
   - If published, add its ID to `PUBLISHED_EXPECTED_GAMES` in `scripts/validate_gameplay.py`.
   - Add focused unit tests in `tests/` and confirm `tests/test_release_pipeline.py` passes (`test_all_builtin_games_have_a_multiplayer_validator`).


## Melody Maestro song catalog

The host chooses one or more movie languages in the lobby. The room draws from
those languages and sends the current clip URL only to the host. The song
catalog lives in `server/melody_bank.py`. Only entries with a clip and a scored
question go into the game deck. To activate a catalog entry, keep its ID and
add an authorized clip, a family-friendly question, and four film choices.

The following catalog entries are awaiting clips and question review.

| Language | Song | Film | Sources |
| --- | --- | --- | --- |
| Tamil | Motta Maadi | Anjali (1990) | [Soundtrack credits](https://music.apple.com/us/song/1605091479), [MovieCrow](https://www.moviecrow.com/movie/1656/anjali/songs) |
| Tamil | Chinna Chinna Aasai | Roja (1992) | [MovieCrow](https://www.moviecrow.com/movie/361/roja/songs), [Film soundtrack](https://en.wikipedia.org/wiki/Roja_%28soundtrack%29) |
| Tamil | Vaadi Pulla Vaadi | Meesaya Murukku (2017) | [Soundtrack credits](https://music.apple.com/us/album/vaadi-pulla-vaadi-from-meesaya-murukku-single/1272218002), [Film credits](https://en.wikipedia.org/wiki/Meesaya_Murukku) |
| Kannada | Huttidare Kannada Nadalli Huttabeku | Aakasmika (1993) | [Times of India](https://timesofindia.indiatimes.com/entertainment/kannada/movies/news/bombe-helutaite-is-a-hit-in-japan-as-well/articleshow/64904557.cms), [Song history](https://en.wikipedia.org/wiki/Huttidare_Kannada) |
| Kannada | Bombe Helutaithe | Raajakumara (2017) | [Times of India](https://timesofindia.indiatimes.com/entertainment/kannada/movies/news/bombe-helutaite-is-a-hit-in-japan-as-well/articleshow/64904557.cms), [Film soundtrack](https://en.wikipedia.org/wiki/Raajakumara#Soundtrack) |
| Kannada | Appa I Love You | Chowka (2017) | [Filmfare](https://www.filmfare.com/awards/filmfare-awards-south-2018/kannada/nominations/best-playback-singer-female/anuradha-bhat), [Filmibeat](https://www.filmibeat.com/kannada/movies/chowka.html) |
| Malayalam | Thumbi Vaa | Olangal (1982) | [Onmanorama](https://www.onmanorama.com/entertainment/music/2018/05/09/ilayaraja-timeless-thumbi-vaa-song-is-hummed-in-seven-different-ways.html), [Film credits](https://www.malayalachalachithram.com/song.php?i=6318) |
| Malayalam | Puthiyoru Pathayil | Varathan (2018) | [The News Minute](https://www.thenewsminute.com/flix/thrash-metal-film-music-meet-sushin-shyam-composer-varathan-88098), [Film credits](https://www.malayalachalachithram.com/song.php?i=23620) |
| Malayalam | Onakka Munthiri | Hridayam (2022) | [Onmanorama](https://www.onmanorama.com/entertainment/music/2021/12/14/onakkkamunthiri-video-song-pranav-mhanlal-hridayam.html), [Film credits](https://www.malayalachalachithram.com/movie.php?i=6361) |
