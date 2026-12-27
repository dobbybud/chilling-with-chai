import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def read(name):
    return (WORKFLOWS / name).read_text(encoding="utf-8")


class TestReleaseWorkflows(unittest.TestCase):
    def test_prs_are_collected_before_staging_starts(self):
        text = read("collect-release.yml")
        self.assertIn("types: [synchronize, ready_for_review, reopened, closed]", text)
        self.assertIn("\n  workflow_dispatch:", text)
        self.assertIn("!github.event.pull_request.draft", text)
        self.assertIn("head.repo.full_name == github.repository", text)
        self.assertIn("cancel-in-progress: true", text)
        self.assertIn("run: sleep 300", text)
        self.assertIn("actions/workflows/stage.yml/dispatches", text)
        self.assertNotIn("actions/checkout", text)

    def test_team_actions_that_change_a_release_start_the_collection(self):
        text = read("team.yml")
        self.assertIn("inputs.command == 'open-pr' && !contains(fromJSON(inputs.args), '--draft')", text)
        self.assertIn("inputs.command == 'verify' && contains(fromJSON(inputs.args), '--failed')", text)
        self.assertIn("actions/workflows/collect-release.yml/dispatches", text)
        self.assertNotIn("stage.yml/dispatches", text)

    def test_only_a_new_release_on_staging_publishes_earlier_marks(self):
        text = read("stage.yml")
        self.assertIn("if: needs.stage.outputs.deployed == 'true'", text)
        self.assertIn(".adminApprovals", text)
        self.assertIn("publish-after-mark.yml/dispatches", text)
        self.assertNotIn("publish.yml/dispatches", text)
        login_job, other_jobs = text.split("  look-again:")
        self.assertNotIn("actions: write", login_job)
        self.assertNotIn("id-token", other_jobs)

    def test_a_run_that_could_not_finish_is_tried_again_without_the_timer(self):
        stage, publish = read("stage.yml"), read("publish.yml")
        self.assertIn('echo "retry=true" >> "$GITHUB_OUTPUT"', stage)
        self.assertIn("needs.stage.outputs.retry == 'true'", stage)
        self.assertIn("collect-release.yml/dispatches", stage)
        self.assertIn('echo "retry=true" >> "$GITHUB_OUTPUT"', publish)
        self.assertIn("publish-after-mark.yml/dispatches", publish)
        self.assertIn("workflow_dispatch:", read("publish-after-mark.yml"))

    def test_every_push_is_tested_without_write_access(self):
        text = read("tests.yml")
        self.assertIn("\non:\n  push:\n    branches-ignore: [main]\n\n", text)
        self.assertIn("\njobs:\n  tests:\n", text)  # find_failed_tests looks for this name
        self.assertNotIn(": write", text)

    def test_no_workflow_uses_the_trigger_github_blocks(self):
        for path in WORKFLOWS.glob("*.yml"):
            self.assertIsNone(re.search(r"^\s*pull_request_target:", path.read_text(encoding="utf-8"), re.M), path.name)


if __name__ == "__main__":
    unittest.main()
