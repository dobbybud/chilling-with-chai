"""Regression tests for Issue #381: shared live timer state across re-renders."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.frontend import CSS, JS, PUBLIC

TIMED_TEMPLATE_FILES = (
    "room.js",
    "most-likely.js",
    "imposter.js",
    "mind-dial.js",
    "hidden-artist.js",
    "hold-the-clock.js",
    "tipping-point.js",
)


class TestTimerSync(unittest.TestCase):
    def test_no_hardcoded_full_timer_markup_in_game_views(self):
        for name in TIMED_TEMPLATE_FILES:
            src = (PUBLIC / name).read_text(encoding="utf-8")
            self.assertNotIn('style="width:100%"', src, f"{name} must not hardcode width:100% on timer-fill")
            if name != "hidden-artist.js":
                self.assertNotIn('id="timer-fill"', src, f"{name} should use renderTimerMarkup")
                self.assertNotIn('id="timer-num"', src, f"{name} should use renderTimerMarkup")
                self.assertIn("renderTimerMarkup(", src, f"{name} must use shared renderTimerMarkup")
            else:
                self.assertIn("getTimerState(", src, "hidden-artist.js must use shared getTimerState")

    def test_reduced_motion_disables_timer_fill_transition(self):
        self.assertRegex(
            CSS,
            re.compile(
                r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.timer-fill\s*\{\s*transition:\s*none",
                re.DOTALL,
            ),
        )
        self.assertIn(".ha-timer-num.urgent", CSS)

    def test_app_render_syncs_timer_display(self):
        app_js = (PUBLIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("syncTimerDisplay();", app_js)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_shared_timer_helpers_and_all_templates_render_real_remaining_time(self):
        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const publicDir = process.argv[1];
const elements = {};
const makeClassList = () => {
  const set = new Set();
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) set.delete(c);
        else set.add(c);
      } else if (force) set.add(c);
      else set.delete(c);
    },
    contains: (c) => set.has(c),
  };
};
  const ctx = {
    assert,
    elements,
    makeClassList,
    window: {
    addEventListener: () => {},
    location: { origin: "http://localhost" },
    matchMedia: () => ({ matches: false }),
    soundFX: { tick: () => {} },
  },
  document: {
    getElementById: (id) => elements[id] || null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    documentElement: { dataset: {} },
  },
  localStorage: { getItem: () => null, setItem: () => {} },
  navigator: {},
  console,
  Date, Math, Array, Object, String, Number, Boolean, JSON, Set, Map,
  setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
  requestAnimationFrame: () => {},
  renderFlagHtml: () => "",
  renderHostAudioCard: () => "",
  renderCueCard: () => "",
  renderBubbleMultiplayer: () => "",
};
vm.createContext(ctx);
for (const file of ["core.js", "trivia.js", "room.js", "most-likely.js", "imposter.js", "mind-dial.js", "hidden-artist.js", "hold-the-clock.js", "tipping-point.js"]) {
  vm.runInContext(fs.readFileSync(path.join(publicDir, file), "utf8"), ctx);
}

vm.runInContext(`
const FIXED_NOW = 1700000000000;
const realNow = Date.now;
Date.now = () => FIXED_NOW;
try {
  // 1. Timer off / non-timed phases return null / empty string
  assert.equal(getTimerState(null), null);
  assert.equal(renderTimerMarkup({ phase: "reveal", roundEndsAt: FIXED_NOW + 10000, settings: { timerSeconds: 20 } }), "");
  assert.equal(renderTimerMarkup({ phase: "writing", roundEndsAt: null, settings: { timerSeconds: 0 } }), "");

  // 2. Clock offset + mid-round percentage + non-urgent vs urgent
  state.clockOffsetMs = 1000; // server is 1s ahead of client
  const fqRoom = {
    code: "LGDA",
    template: "trivia",
    gameId: "flag-quest",
    gameTitle: "Flag Quest",
    phase: "writing",
    round: 3,
    isHost: false,
    roundEndsAt: FIXED_NOW + 1000 + 13000, // 13s left on server of 20s
    settings: { timerSeconds: 20 },
    currentPrompt: { text: "Which country?", options: ["A", "B", "C", "D"] },
    players: [
      { id: "p1", name: "Alice", color: "#3b82f6", locked: true, connected: true },
      { id: "p2", name: "Bob", color: "#ef4444", locked: false, connected: true },
    ],
  };
  state.room = fqRoom;
  state.clientId = "p2";
  const fqHtml = renderWriting(fqRoom);
  assert.ok(fqHtml.includes('id="timer-fill" class="timer-fill" style="width:65%"'), fqHtml);
  assert.ok(fqHtml.includes('id="timer-num" class="timer-num">13s</div>'), fqHtml);
  assert.ok(!fqHtml.includes("width:100%"));
  assert.ok(!fqHtml.includes(">20s<"));

  // Urgent threshold (<= 10s)
  fqRoom.roundEndsAt = FIXED_NOW + 1000 + 8000; // 8s left of 20s (40%)
  const fqUrgent = renderWriting(fqRoom);
  assert.ok(fqUrgent.includes('class="timer-fill urgent" style="width:40%"'), fqUrgent);
  assert.ok(fqUrgent.includes('class="timer-num urgent">8s</div>'), fqUrgent);

  // 3. Team Blitz (trivia lightningMode)
  const blitzRoom = {
    ...fqRoom,
    gameId: "trivia-showdown",
    activeTurnTeam: "red",
    teamScores: { red: 4, blue: 2 },
    settings: { teamMode: true, lightningMode: true, scribeMode: true, timerSeconds: 30 },
    roundEndsAt: FIXED_NOW + 1000 + 15000, // 15s left of 30s -> 50%
    players: [
      { id: "p1", name: "Alice", team: "red", teamRole: "scribe", color: "#ef4444", locked: false, connected: true },
    ],
    lightningLog: [],
  };
  state.room = blitzRoom;
  state.clientId = "p1";
  const blitzHtml = renderWriting(blitzRoom);
  assert.ok(blitzHtml.includes('class="blitz-timer"'), blitzHtml);
  assert.ok(blitzHtml.includes('style="width:50%"'), blitzHtml);
  assert.ok(blitzHtml.includes(">15s</div>"), blitzHtml);

  // 4. Quick Bluff voting (capped at min(30, timerSeconds))
  const qbVoteRoom = {
    code: "QBLF",
    template: "prompt-vote",
    gameId: "quick-bluff",
    gameTitle: "Quick Bluff",
    phase: "voting",
    round: 1,
    isHost: false,
    roundEndsAt: FIXED_NOW + 1000 + 9000, // 9s left of 30s voting window -> 30%, urgent
    settings: { timerSeconds: 50 },
    currentPrompt: { text: "Bluff!" },
    voteEntries: [],
    players: [{ id: "p1", name: "Alice", color: "#3b82f6", voted: false, connected: true }],
  };
  state.room = qbVoteRoom;
  const qbHtml = renderVoting(qbVoteRoom);
  assert.ok(qbHtml.includes('class="timer-fill urgent" style="width:30%"'), qbHtml);
  assert.ok(qbHtml.includes('class="timer-num urgent">9s</div>'), qbHtml);

  // 5. Most Likely To
  const mlRoom = {
    code: "LIKE",
    template: "most-likely",
    gameId: "most-likely-to",
    gameTitle: "Most Likely To",
    phase: "writing",
    round: 2,
    isHost: false,
    roundEndsAt: FIXED_NOW + 1000 + 18000, // 18s left of 30s -> 60%
    settings: { timerSeconds: 30, roundCount: 10 },
    currentPrompt: { id: "ml1", text: "Most likely to sleep through an alarm" },
    mostLikely: { totalRounds: 10, myVote: "" },
    players: [
      { id: "p1", name: "Alice", color: "#3b82f6", locked: true, connected: true },
      { id: "p2", name: "Bob", color: "#ef4444", locked: false, connected: true },
    ],
  };
  state.room = mlRoom;
  state.clientId = "p2";
  const mlHtml = renderMostLikelyVote(mlRoom);
  assert.ok(mlHtml.includes('style="width:60%"'), mlHtml);
  assert.ok(mlHtml.includes(">18s</div>"), mlHtml);
  assert.ok(!mlHtml.includes(">30s<"));

  // 6. Imposter clues (timerSeconds) + voting (votingTimerSeconds)
  const impRoom = {
    code: "IMPS",
    template: "imposter",
    gameId: "imposter-word",
    gameTitle: "Imposter",
    phase: "writing",
    round: 1,
    isHost: true,
    roundEndsAt: FIXED_NOW + 1000 + 60000, // 60s left of 120s -> 50%
    settings: { timerSeconds: 120, votingTimerSeconds: 45 },
    players: [
      { id: "p1", name: "Alice", color: "#3b82f6", locked: false, connected: true },
      { id: "p2", name: "Bob", color: "#ef4444", locked: false, connected: true },
      { id: "p3", name: "Cara", color: "#10b981", locked: false, connected: true },
    ],
    imposter: {
      subPhase: "clues",
      speakingOrder: ["p1", "p2", "p3"],
      speakerIndex: 0,
      clues: {},
      viewerRole: "crew",
      secretWord: "Chai",
      imposterCount: 1,
    },
  };
  state.room = impRoom;
  state.clientId = "p1";
  const impCluesHtml = renderImposterPlay(impRoom);
  assert.ok(impCluesHtml.includes('style="width:50%"'), impCluesHtml);
  assert.ok(impCluesHtml.includes(">60s</div>"), impCluesHtml);

  impRoom.phase = "voting";
  impRoom.imposter.subPhase = "voting";
  impRoom.roundEndsAt = FIXED_NOW + 1000 + 9000; // 9s left of 45s -> 20%, urgent
  const impVoteHtml = renderImposterPlay(impRoom);
  assert.ok(impVoteHtml.includes('class="timer-fill urgent" style="width:20%"'), impVoteHtml);
  assert.ok(impVoteHtml.includes('class="timer-num urgent">9s</div>'), impVoteHtml);

  // 7. Mind Dial
  const mdRoom = {
    code: "MIND",
    template: "mind-dial",
    gameId: "mind-dial",
    gameTitle: "Mind Dial",
    phase: "writing",
    round: 1,
    isHost: false,
    roundEndsAt: FIXED_NOW + 1000 + 27000, // 27s left of 45s -> 60%
    settings: { timerSeconds: 45 },
    currentPrompt: { left: "Cold", right: "Hot" },
    mindDial: { step: "dial", clueGiverId: "p1", clue: "Espresso" },
    players: [
      { id: "p1", name: "Alice", color: "#3b82f6", locked: true, connected: true },
      { id: "p2", name: "Bob", color: "#ef4444", locked: false, connected: true },
    ],
  };
  state.room = mdRoom;
  state.clientId = "p2";
  const mdHtml = renderMindDialWriting(mdRoom);
  assert.ok(mdHtml.includes('style="width:60%"'), mdHtml);
  assert.ok(mdHtml.includes(">27s</div>"), mdHtml);

  // 8. Hidden Artist draw step
  const haRoom = {
    code: "ARTZ",
    template: "hidden-artist",
    gameId: "hidden-artist",
    gameTitle: "Hidden Artist",
    phase: "writing",
    round: 1,
    isHost: false,
    roundEndsAt: FIXED_NOW + 1000 + 15000, // 15s left of 60s -> 25%
    settings: { timerSeconds: 60 },
    hiddenArtist: { step: "draw", totalRounds: 3, artistId: "p1", secretWord: "MANGO", maskedWord: "_ _ _ _ _", wordPattern: "5" },
    players: [{ id: "p1", name: "Alice" }, { id: "p2", name: "Bob" }],
  };
  state.room = haRoom;
  state.clientId = "p1";
  const haHtml = renderHiddenArtistTopRow(haRoom, "artist");
  assert.ok(haHtml.includes('class="ha-timer-num">15s</span>'), haHtml);
  assert.ok(haHtml.includes('class="timer-fill" style="width:25%"'), haHtml);

  // 9. Hold the Clock TV holding view uses shared renderTimerMarkup
  const htcRoom = {
    code: "CLCK",
    template: "hold-the-clock",
    gameId: "hold-the-clock",
    gameTitle: "Hold the Clock",
    phase: "writing",
    round: 3,
    isHost: true,
    roundEndsAt: FIXED_NOW + 1000 + 27000, // 27s left of 45s -> 60%
    settings: { roundCount: 7, timeBankSeconds: 120, timerSeconds: 45 },
    holdTheClock: { totalRounds: 7, phase: "holding", myState: { remainingMs: null, isHolding: false, currentBidMs: 0 } },
    players: [{ id: "p1", name: "Maya" }, { id: "p2", name: "Ravi" }, { id: "p3", name: "Asha" }],
  };
  state.room = htcRoom;
  state.clientId = "host";
  const htcHtml = renderHoldTheClockTvHolding(htcRoom);
  assert.ok(htcHtml.includes('style="width:60%"'), htcHtml);
  assert.ok(htcHtml.includes(">27s</div>"), htcHtml);

  // 10. syncTimerDisplay updates DOM immediately
  state.room = haRoom;
  const fillEl = { style: { width: "100%" }, classList: makeClassList() };
  const numEl = { textContent: "60s", classList: makeClassList() };
  elements["timer-fill"] = fillEl;
  elements["timer-num"] = numEl;
  haRoom.roundEndsAt = FIXED_NOW + 1000 + 6000; // 6s of 60s -> 10%, urgent
  syncTimerDisplay();
  assert.equal(fillEl.style.width, "10%");
  assert.equal(fillEl.classList.contains("urgent"), true);
  assert.equal(numEl.textContent, "6s");
  assert.equal(numEl.classList.contains("urgent"), true);
} finally {
  Date.now = realNow;
}
`, ctx);
"""
        proc = subprocess.run(
            ["node", "-e", harness, str(PUBLIC)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
