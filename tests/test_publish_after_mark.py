import os
import unittest
from pathlib import Path
from unittest import mock

from server.github_feedback import PUBLISH_SOON_LABEL, GitHubFeedbackService

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-after-mark.yml"


class TestPublishAfterMark(unittest.TestCase):
    def _start(self, post_status, token="test-token", linked=9):
        calls = []

        def http(method, url, _headers, payload):
            calls.append((method, url.split("/issues/")[1], payload))
            return (404, {"message": "Label does not exist"}) if method == "DELETE" else (post_status, {})

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": token, "GH_TOKEN": ""}):
            service = GitHubFeedbackService(http_fn=http)
            prs = {"pullRequests": [{"number": 11, "linkedIssueNumber": 8}, {"number": 12, "linkedIssueNumber": linked}]}
            with mock.patch.object(service, "list_open_pull_requests", return_value=prs):
                return service.start_publishing(12), calls

    def test_issue_label_is_added_again_so_every_mark_restarts_the_wait(self):
        ok, calls = self._start(200)
        self.assertTrue(ok)
        self.assertEqual(
            calls,
            [
                ("DELETE", f"9/labels/{PUBLISH_SOON_LABEL}", None),
                ("POST", "9/labels", {"labels": [PUBLISH_SOON_LABEL]}),
            ],
        )

    def test_reports_when_github_refuses_or_is_not_set_up(self):
        self.assertFalse(self._start(403)[0])
        self.assertEqual(self._start(200, token=""), (False, []))
        self.assertEqual(self._start(200, linked=0), (False, []))

    def test_workflow_waits_for_this_label_and_never_runs_pr_code(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(f"github.event.label.name == '{PUBLISH_SOON_LABEL}'", text)
        self.assertIn("sleep 300", text)
        self.assertIn("cancel-in-progress: true", text)
        self.assertNotIn("actions/checkout", text)
        self.assertIn("\non:\n  issues:\n    types: [labeled]\n", text)


if __name__ == "__main__":
    unittest.main()
