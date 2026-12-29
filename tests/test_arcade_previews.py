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
        games = [
            {"id": game["id"], "template": game["live"]["template"]}
            for game in _default_games()
            if game.get("published")
        ]
        self.assertTrue(games)
        harness = textwrap.dedent(r"""
            const assert = require("node:assert/strict");
            const fs = require("node:fs");
            const vm = require("node:vm");
            const context = vm.createContext({
                window: {location: {origin: "http://localhost"}, addEventListener() {}},
            });
            for (const script of process.argv.slice(1, 3)) {
                vm.runInContext(fs.readFileSync(script, "utf8"), context);
            }
            const games = JSON.parse(process.argv[3]).map(({id, template}) => ({
                id, template, icon: "🎮",
            }));
            vm.runInContext("state", context).arcadeGames = games;
            const html = vm.runInContext("renderArcadeHub()", context);
            const cards = html.split('<article class="game-card"').slice(1);
            assert.equal(cards.length, games.length);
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
            [
                "node", "-e", harness, str(PUBLIC / "core.js"),
                str(PUBLIC / "hub.js"), json.dumps(games),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
