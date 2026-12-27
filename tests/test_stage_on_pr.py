import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEAM_WORKFLOW = ROOT / ".github" / "workflows" / "team.yml"
OLD_WORKFLOW = ROOT / ".github" / "workflows" / "stage-on-pr.yml"


class TestStageOnPr(unittest.TestCase):
    def test_team_workflow_dispatches_stage_on_open_pr(self):
        text = TEAM_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("actions: write", text)
        self.assertIn("inputs.command == 'open-pr'", text)
        self.assertIn("!contains(fromJSON(inputs.args), '--draft')", text)
        self.assertIn("actions/workflows/stage.yml/dispatches", text)
        self.assertIn("-f ref=main", text)
        self.assertNotIn("pull_request_target", text)

    def test_no_pull_request_target_stage_workflow(self):
        self.assertFalse(OLD_WORKFLOW.exists())


if __name__ == "__main__":
    unittest.main()
