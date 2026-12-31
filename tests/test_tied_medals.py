import json
import shutil
import subprocess
import unittest
from pathlib import Path

WINNER_JS = Path(__file__).resolve().parent.parent / "public" / "winner.js"


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TiedMedalTests(unittest.TestCase):
    def medals(self, scores):
        harness = """
            const code = require("fs").readFileSync(0, "utf8");
            eval(code);
            const podium = %s.map((score) => ({ name: "P", score }));
            console.log(JSON.stringify(podium.map((_, i) => podiumMedal(podium, i))));
        """ % json.dumps(scores)
        result = subprocess.run(
            ["node", "-e", harness],
            input=WINNER_JS.read_text(encoding="utf-8"),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_equal_scores_share_a_medal(self):
        self.assertEqual(self.medals([10, 10, 10]), ["🥇", "🥇", "🥇"])
        self.assertEqual(self.medals([10, 10, 7]), ["🥇", "🥇", "🥉"])
        self.assertEqual(self.medals([10, 7, 7]), ["🥇", "🥈", "🥈"])
        self.assertEqual(self.medals([10, 7, 5]), ["🥇", "🥈", "🥉"])

    def test_no_medals_when_nobody_scored(self):
        self.assertEqual(self.medals([0, 0, 0]), ["", "", ""])

    def test_screen_and_shared_copies_use_the_same_medals(self):
        source = WINNER_JS.read_text(encoding="utf-8")
        self.assertEqual(source.count("podiumMedal(info.podium, idx)"), 3)


if __name__ == "__main__":
    unittest.main()
