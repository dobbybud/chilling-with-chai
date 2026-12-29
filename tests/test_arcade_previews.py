import json
import shutil
import subprocess
import textwrap
import unittest

from server.store import _default_games
from tests.frontend import PUBLIC


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestArcadePreviews(unittest.TestCase):
    def test_published_cards_have_decorative_previews_and_unknown_games_keep_icons(self):
        games = [game["id"] for game in _default_games() if game.get("published")]
        self.assertTrue(games)
        harness = textwrap.dedent(r"""
            const assert = require("node:assert/strict");
            const fs = require("node:fs");
            const vm = require("node:vm");
            const context = vm.createContext({
                state: {arcadeGames: JSON.parse(process.argv[2]).map(id => ({id, icon: "🎮"}))},
                loadSession: () => ({}),
                esc: value => String(value ?? ""),
            });
            vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
            const html = vm.runInContext("renderArcadeHub()", context);
            const cards = html.split('<article class="game-card"').slice(1);
            assert.equal(cards.length, context.state.arcadeGames.length);
            const drawings = new Set();
            for (const card of cards) {
                const preview = card.match(/<span class="game-icon" aria-hidden="true">(<svg class="game-preview"[^>]*focusable="false">[\s\S]*?<\/svg>)<\/span>/);
                assert.ok(preview, card);
                assert.match(preview[1], /class="preview-motion/);
                drawings.add(preview[1]);
            }
            assert.equal(drawings.size, cards.length);
            assert.equal(
                vm.runInContext('renderHubGameIcon({id: "constructor", icon: "🎮"})', context),
                '<span class="game-icon" aria-hidden="true">🎮</span>',
            );
        """)
        result = subprocess.run(
            ["node", "-e", harness, str(PUBLIC / "hub.js"), json.dumps(games)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
