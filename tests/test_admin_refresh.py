"""The Admin Issues & Releases page stays current without pressing Refresh (issue #214)."""

import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from server import github_feedback

ROOT = Path(__file__).resolve().parent.parent


class TestAdminRefresh(unittest.TestCase):
    def test_server_cache_has_expired_by_the_next_releases_page_refresh(self):
        # The page asks again every 60 seconds; a 60 second cache would answer with the old lists.
        service = github_feedback.GitHubFeedbackService()
        calls = []

        def github(method, path, **_):
            calls.append(path)
            return 200, {"workflow_runs": []} if "/actions/" in path else []

        lists = (service.list_merged_pull_requests, service.list_release_runs, service.list_closed_issues)
        with mock.patch.object(service, "_github_request", side_effect=github), \
                mock.patch.object(github_feedback.time, "time", return_value=1000.0) as clock:
            for load in lists:
                load()
            first = len(calls)
            clock.return_value = 1059.0
            for load in lists:
                load()
        self.assertEqual(len(calls), first * 2)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_returning_to_the_page_refreshes_it_at_once(self):
        harness = r"""
            const assert = require("node:assert/strict");
            const vm = require("node:vm");
            const source = require("node:fs").readFileSync(process.argv[1], "utf8");
            const flush = async () => { for (let i = 0; i < 5; i++) await new Promise(setImmediate); };
            let overviews = 0;
            let onVisibility;
            const document = {
              visibilityState: "visible",
              getElementById: () => null,
              querySelectorAll: () => [],
              addEventListener: (type, listener) => { if (type === "visibilitychange") onVisibility = listener; },
            };
            const context = vm.createContext({
              window: { location: {} },
              document,
              setInterval: () => 1,
              clearInterval: () => {},
              fetch: async (url) => {
                if (url.startsWith("/api/analytics/overview?")) overviews++;
                return { ok: true, status: 200, json: async () => ({ authenticated: true }) };
              },
            });
            vm.runInContext(source, context);
            const admin = context.window.ChaiAdmin;
            (async () => {
              admin.setActiveTab("releases", { silent: true });
              admin.mountFullView();
              await flush();
              const loaded = overviews;

              document.visibilityState = "hidden";
              onVisibility();
              await flush();
              assert.equal(overviews, loaded);

              document.visibilityState = "visible";
              onVisibility();
              await flush();
              assert.equal(overviews, loaded + 1);

              admin.unmount();
              onVisibility();
              await flush();
              assert.equal(overviews, loaded + 1);
            })().catch(error => { console.error(error); process.exitCode = 1; });
        """
        result = subprocess.run(
            ["node", "-e", harness, str(ROOT / "public" / "admin.js")], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
