import shutil
import subprocess
import textwrap
import unittest

from tests.frontend import PUBLIC


class TestArcadeRecommendation(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_starter_card_moves_first_without_changing_popularity_ranks(self):
        harness = textwrap.dedent(r"""
            const assert = require("node:assert/strict");
            const fs = require("node:fs");
            const vm = require("node:vm");
            const state = { arcadeGames: [
                { id: "starshot", rank: 1 },
                { id: "great-minds" },
                { id: "flag-quest", rank: 3 },
            ] };
            const context = vm.createContext({
                state, loadSession: () => ({}), esc: value => String(value ?? ""),
                templateLabel: () => "",
            });
            vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
            const renderCards = () => {
                const html = vm.runInContext("renderArcadeHub()", context);
                return html.split('<article class="game-card"').slice(1).map(card => ({
                    game: card.match(/data-play-game="([^"]+)"/)[1],
                    rank: card.match(/Daily popularity rank #(\d+)/)[1],
                    recommended: card.includes('>Start here</span>'),
                }));
            };
            assert.deepEqual(renderCards(), [
                { game: "great-minds", rank: "2", recommended: true },
                { game: "starshot", rank: "1", recommended: false },
                { game: "flag-quest", rank: "3", recommended: false },
            ]);
            assert.deepEqual(state.arcadeGames.map(game => game.id),
                ["starshot", "great-minds", "flag-quest"]);
            state.arcadeGames = state.arcadeGames.filter(game => game.id !== "great-minds");
            assert.deepEqual(renderCards(), [
                { game: "starshot", rank: "1", recommended: false },
                { game: "flag-quest", rank: "3", recommended: false },
            ]);
        """)
        result = subprocess.run(
            ["node", "-e", harness, str(PUBLIC / "hub.js")],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
