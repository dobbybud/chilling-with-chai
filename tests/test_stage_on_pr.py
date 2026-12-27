import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEAM_WORKFLOW = ROOT / ".github" / "workflows" / "team.yml"
UPDATE_WORKFLOW = ROOT / ".github" / "workflows" / "stage-after-update.yml"


class TestStageOnPr(unittest.TestCase):
    def test_team_workflow_dispatches_stage_on_open_pr(self):
        text = TEAM_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("actions: write", text)
        self.assertIn("inputs.command == 'open-pr'", text)
        self.assertIn("!contains(fromJSON(inputs.args), '--draft')", text)
        self.assertIn("actions/workflows/stage.yml/dispatches", text)
        self.assertIn("-f ref=main", text)
        self.assertNotIn("pull_request_target", text)

    def test_updates_and_ready_drafts_start_stage_without_running_pr_code(self):
        text = UPDATE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "\non:\n  pull_request:\n    branches: [main]\n"
            "    types: [synchronize, ready_for_review, reopened]\n", text
        )
        self.assertIn("!github.event.pull_request.draft", text)
        self.assertIn("head.repo.full_name == github.repository", text)
        self.assertIn("cancel-in-progress: true", text)
        self.assertIn("actions/workflows/stage.yml/dispatches", text)
        self.assertIn("-f ref=main", text)
        self.assertNotIn("actions/checkout", text)

    def test_no_workflow_uses_the_trigger_github_blocks(self):
        for path in (ROOT / ".github" / "workflows").glob("stage*.yml"):
            self.assertNotIn("\n  pull_request_target:", path.read_text(encoding="utf-8"), path.name)


if __name__ == "__main__":
    unittest.main()
