"""Release rules for several teams: claims, Staging selection, deploy locks, publishing order.

GitHub and Cloud Storage are in-memory fakes, git runs for real in a temporary repository, and
the deploy scripts run with stand-ins for gcloud and curl. Nothing here can reach a real service.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import server.app as app_mod
from scripts import release_pipeline as pipeline
from scripts import release_support as support
from scripts import validate_gameplay
from server.claims import declared_issue_numbers, issue_claim, linked_issue_numbers, pr_association, pr_claim_problems, staging_verification
from server.github_feedback import GitHubFeedbackService
from server.store import ArcadeStore

REPO = "org/repo"
REPO_DIR = Path(__file__).resolve().parent.parent
SHA_A, SHA_B, SHA_C = "a" * 40, "b" * 40, "c" * 40


def make_pr(number, sha=SHA_A, body="Fixes #1", association="OWNER", author="siva", **extra):
    return {
        "number": number, "title": f"PR {number}", "body": body, "headRefName": f"fix/issue-{number}",
        "headSha": sha, "sameRepo": True, "baseRefName": "main", "author": {"login": author},
        "authorAssociation": association, "isDraft": False, "state": "open", "merged": False, "labels": [], "url": "",
        **extra,
    }


def make_issue(number, *labels, **extra):
    return {"number": number, "title": f"Issue {number}", "state": "open", "labels": [{"name": n} for n in labels],
            "assignees": [], "body": "", **extra}


class FakeServices:
    """In-memory GitHub REST API and Cloud Storage; every other command runs for real."""

    def __init__(self):
        self.issues, self.prs, self.comments, self.refs = {}, {}, {}, {"heads/main": SHA_C}
        self.objects, self.generation, self.real_run = {}, 0, support.run
        self.before_label = None
        self.check_runs = {}
        self.next_id = 100

    def gh_api(self, path, method="GET", payload=None):
        path, _, _query = path.replace(f"repos/{REPO}/", "").partition("?")
        if path == "labels":
            return {}
        if path == "git/ref/heads/main":
            return {"object": {"sha": self.refs["heads/main"]}}
        if path.startswith("commits/") and path.endswith("/check-runs"):
            return {"check_runs": self.check_runs.get(path.split("/")[1], [])}
        if path.startswith("git/refs/") and method == "DELETE":
            raise support.GitHubError("Reference does not exist", 422)
        if path.startswith("issues/comments/") and method == "DELETE":
            gone = int(path.rpartition("/")[2])
            self.comments = {n: [c for c in items if c["id"] != gone] for n, items in self.comments.items()}
            return None
        if path == "pulls":
            return [self.raw_pr(p) for p in self.prs.values() if p["state"] == "open"]
        if path == "issues":
            return [i for i in self.issues.values() if i["state"] == "open"]
        match = re.match(r"(issues|pulls)/(\d+)(?:/(\w+))?(?:/(.+))?$", path)
        kind, number, sub, rest = match.group(1), int(match.group(2)), match.group(3), match.group(4)
        if sub == "comments":
            if method == "POST":
                self.next_id += 1
                comment = {"id": self.next_id, "body": payload["body"], "author_association": "OWNER"}
                self.comments.setdefault(number, []).append(comment)
                return comment
            return self.comments.get(number, [])
        target = self.prs.get(number) if kind == "pulls" or number in self.prs else self.issues[number]
        if sub == "labels":
            if method == "DELETE":
                target["labels"] = [l for l in target["labels"] if l["name"] != rest.replace("%3A", ":")]
                return None
            target["labels"] += [{"name": n} for n in payload["labels"]]
            if self.before_label:
                self.before_label()
            return {}
        if method == "PATCH":
            target.update(payload)
        return self.raw_pr(target) if kind == "pulls" else target

    @staticmethod
    def raw_pr(p):
        return {
            "number": p["number"], "title": p["title"], "body": p["body"], "state": p["state"], "merged": p["merged"],
            "draft": p["isDraft"], "labels": p["labels"], "user": p["author"], "author_association": p["authorAssociation"],
            "head": {"ref": p["headRefName"], "sha": p["headSha"], "repo": {"full_name": REPO}}, "base": {"ref": p["baseRefName"]},
        }

    def put(self, url, data):
        self.generation += 1
        self.objects[url] = (str(self.generation), json.dumps(data))

    def get(self, url):
        return json.loads(self.objects[url][1]) if url in self.objects else None

    def run(self, cmd, **kwargs):
        if cmd[0] != "gcloud":
            return self.real_run(cmd, **kwargs)

        def done(code=0, out="", err=""):
            return subprocess.CompletedProcess(cmd, code, out, err)

        url = next(a for a in cmd if a.startswith("gs://")).partition("#")[0]
        want = next((a.split("=")[1] for a in cmd if a.startswith("--if-generation-match=")), None)
        have = self.objects.get(url, ("0", ""))[0]
        if "describe" in cmd:
            return done(0, have) if have != "0" else done(1, "", "ERROR: not found: 404")
        if "cat" in cmd:
            return done(0, self.objects[url][1])
        if want is not None and want != have:
            return done(1, "", "HTTPError 412: precondition failed")
        if "rm" in cmd:
            del self.objects[url]
        else:
            self.put(url, json.loads(kwargs["stdin"]))
        return done()


class FakeServicesCase(unittest.TestCase):
    def setUp(self):
        self.svc = FakeServices()
        for target, value in (("gh_api", self.svc.gh_api), ("run", self.svc.run), ("CLAIM_SETTLE_SECONDS", 0)):
            p = patch.object(support, target, value)
            p.start()
            self.addCleanup(p.stop)
        on_github = patch.dict(os.environ, {"GITHUB_ACTIONS": "true"})  # run team commands here, not in a workflow
        on_github.start()
        self.addCleanup(on_github.stop)

    def cli(self, *argv, team="masala"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pipeline.main(["--repo", REPO, "--team", team, *argv])
        return code, out.getvalue() + err.getvalue()

    def labels(self, number):
        source = self.svc.prs if number in self.svc.prs else self.svc.issues
        return [l["name"] for l in source[number]["labels"]]


class TestClaimRules(unittest.TestCase):
    def test_reads_every_linked_issue(self):
        self.assertEqual(declared_issue_numbers("", "Fixes #16\nCloses #17, #18 and #19"), [16, 17, 18, 19])
        self.assertEqual(declared_issue_numbers("Tidy up (Fixes #4)", "<!-- Fixes #99 -->\nSee #5"), [4])
        self.assertEqual(linked_issue_numbers("fix/issue-7", "Tidy up", ""), [7])
        self.assertEqual(declared_issue_numbers("Tidy up", ""), [])

    def test_person_beats_team_and_assignee_counts(self):
        self.assertEqual(issue_claim(["claimed:masala", "claimed:dev-a"])["owner"], "dev-a")
        self.assertEqual(issue_claim([], [{"login": "Dev-A"}])["owner"], "dev-a")
        self.assertEqual(issue_claim(["claimed:ginger", "paused"], [{"login": "x"}])["owner"], "ginger")
        self.assertTrue(issue_claim(["claimed:ginger", "paused"])["paused"])
        self.assertTrue(issue_claim(["claimed:ginger", "claimed:masala"])["conflict"])

    def test_pr_must_be_for_issues_its_opener_claimed(self):
        claims = {1: issue_claim(["claimed:masala"]), 2: issue_claim([]), 3: issue_claim(["claimed:dev-a"]),
                  4: issue_claim(["claimed:ginger"])}

        def ok(declared, author="siva", association="OWNER"):
            return pr_claim_problems(declared, claims, author, association)[1] == []

        self.assertTrue(ok([1]))
        self.assertTrue(ok([3], author="Dev-A", association="NONE"))
        self.assertFalse(ok([]))
        self.assertFalse(ok([2]))
        self.assertFalse(ok([1, 2]))
        self.assertFalse(ok([1, 4]))
        self.assertFalse(ok([99]))
        self.assertFalse(ok([1], author="stranger", association="CONTRIBUTOR"))
        self.assertFalse(ok([3]))


class TestClaiming(FakeServicesCase):
    def test_claim_is_exclusive(self):
        self.svc.issues[1] = make_issue(1)
        self.assertEqual(self.cli("claim", "--issues", "1", "--files", "server/app.py")[0], 0)
        self.assertEqual(self.labels(1), ["claimed:masala"])
        self.assertIn("server/app.py", self.svc.comments[1][0]["body"])
        code, out = self.cli("claim", "--issues", "1", team="ginger")
        self.assertEqual(code, 1)
        self.assertIn("Team Masala", out)
        self.assertEqual(self.labels(1), ["claimed:masala"])

    def test_contributor_claims_are_limited_and_cannot_use_a_team_name(self):
        self.svc.issues = {n: make_issue(n) for n in (1, 2, 3)}
        flags = ("claim", "--as-person", "--max-open", "2", "--issues")
        self.assertEqual([self.cli(*flags, n, team="Dev-A")[0] for n in "123"], [0, 0, 1])
        self.assertEqual(self.labels(1), ["claimed:dev-a"])
        self.assertEqual(self.cli(*flags, "3", team="Masala")[0], 1)
        self.assertEqual(self.labels(3), [])

    def test_team_backs_off_when_a_person_claims_at_the_same_moment(self):
        self.svc.issues[1] = make_issue(1)
        self.svc.before_label = lambda: self.svc.issues[1]["labels"].append({"name": "claimed:dev-a"})
        self.assertEqual(self.cli("claim", "--issues", "1")[0], 1)
        self.assertEqual(self.labels(1), ["claimed:dev-a"])
        self.assertEqual(self.svc.comments[1], [])

    def test_earliest_claim_wins_a_race_and_release_clears_it(self):
        self.svc.issues[1] = make_issue(1)
        rival = {"id": 5, "body": "<!-- claim:ginger -->\nClaimed by Team Ginger.", "author_association": "OWNER"}
        self.svc.comments[1] = [{**rival, "id": 4, "author_association": "NONE"}, rival]  # the first is a forgery
        code, out = self.cli("claim", "--issues", "1")
        self.assertEqual(code, 1)
        self.assertIn("Team Ginger", out)
        self.assertEqual((self.labels(1), len(self.svc.comments[1])), ([], 2))
        self.assertEqual(self.cli("release-claim", "--issues", "1", team="ginger")[0], 0)
        self.assertEqual(self.cli("claim", "--issues", "1")[0], 0)

    def test_only_the_owner_pauses_or_releases(self):
        self.svc.issues[1] = make_issue(1, "claimed:masala")
        self.assertEqual(self.cli("release-claim", "--issues", "1", team="ginger")[0], 1)
        self.assertEqual(self.cli("pause", "--issues", "1", team="ginger")[0], 1)
        self.assertEqual(self.cli("pause", "--issues", "1")[0], 0)
        self.assertIn("paused", self.labels(1))
        self.assertEqual(self.cli("release-claim", "--issues", "1")[0], 0)
        self.assertEqual(self.labels(1), [])

    def test_plan_skips_what_others_hold_and_puts_own_paused_work_first(self):
        issues = [
            make_issue(1, "P0", "claimed:ginger"), make_issue(2, "P0", assignees=[{"login": "dev-a"}]),
            make_issue(3, "P0", "help wanted"), make_issue(4, "P1"), make_issue(5, "claimed:masala", "paused"),
            make_issue(6, "P0"), make_issue(7, "P0"),
        ]
        prs = [make_pr(20, body="Fixes #6\nFixes #7")]
        chosen = pipeline.select_issues_for_parallel_fix(issues, prs, max_parallel=5, team="masala")
        self.assertEqual([i["number"] for i in chosen], [5, 4])
        self.assertEqual(pipeline.select_issues_for_parallel_fix(issues, prs, explicit_issues=[1], team="masala"), [])

    def test_a_pr_left_out_of_staging_comes_back_to_its_team_only(self):
        self.svc.issues = {1: make_issue(1, "P0", "claimed:masala")}
        self.svc.prs = {9: make_pr(9)}
        plan = lambda team: json.loads(self.cli("plan-fixes", "--json", team=team)[1])["issues"]
        with patch.object(pipeline, "_health", lambda _url: {}):
            self.assertEqual(plan("masala"), [])
            self.svc.comments[9] = [{"id": 1, "body": f"<!-- staging-hold:{SHA_A} -->", "user": {"login": "github-actions[bot]"}}]
            self.assertEqual([(i["number"], i["fixPr"]) for i in plan("masala")], [(1, 9)])
            self.assertEqual(plan("ginger"), [])
        self.svc.comments[9] = []
        with patch.object(pipeline, "_health", lambda _url: {"skippedPrs": [{"number": 9, "sha": SHA_A, "reason": "conflict"}]}):
            self.assertEqual([i["fixPr"] for i in plan("masala")], [9])

    def test_only_a_pr_proven_to_break_staging_is_held(self):
        self.svc.prs = {9: make_pr(9), 10: make_pr(10, sha=SHA_B)}
        report = Path(tempfile.mkdtemp()) / "report.json"
        report.write_text(json.dumps({"failedGames": ["flag-quest"]}))
        for found, held in (
            ({"mainPasses": False, "culprits": [], "cleared": []}, []), ({"mainPasses": True, "culprits": [], "cleared": [9, 10]}, []),
            ({"mainPasses": True, "culprits": [10], "cleared": [9]}, [10]),
        ):
            with patch.object(pipeline, "_isolate", lambda *_: found):
                pipeline._hold_culprits(REPO, str(report), list(self.svc.prs.values()))
            self.assertEqual([n for n in (9, 10) if self.svc.comments.get(n)], held)
        # The checks outside the games failed, so everything is run again for each PR.
        report.write_text(json.dumps({"ok": False, "failedGames": []}))
        with patch.object(pipeline, "_isolate", lambda games, _prs: {"mainPasses": True, "culprits": [9] if games == [] else [], "cleared": []}):
            pipeline._hold_culprits(REPO, str(report), list(self.svc.prs.values()))
        self.assertIn("site checks fail", self.svc.comments[9][0]["body"])

    def test_no_new_work_while_five_prs_wait(self):
        self.svc.issues = {1: make_issue(1, "P0")}
        self.svc.prs = {n: make_pr(n, body=f"Fixes #{n + 100}") for n in range(10, 15)}
        self.assertIn('"count": 0', self.cli("plan-fixes", "--json")[1])


class TestStagingSelection(FakeServicesCase):
    def screen(self, pr, issues=None, comments=()):
        issues = issues or {1: make_issue(1, "claimed:masala")}
        ready, left_out = support.screen_prs([pr], issues, {pr["number"]: list(comments)})
        return "ready" if ready else left_out[0]["reason"]

    def test_reasons_for_leaving_a_pr_out(self):
        self.assertEqual(self.screen(make_pr(9)), "ready")
        self.assertEqual(self.screen(make_pr(9, body="")), "claim")
        self.assertEqual(self.screen(make_pr(9), {1: make_issue(1)}), "claim")
        self.assertEqual(self.screen(make_pr(9, isDraft=True)), "draft")
        self.assertEqual(self.screen(make_pr(9, baseRefName="dev")), "base")
        self.assertEqual(self.screen(make_pr(9, labels=[{"name": "release-rejected"}])), "label")

    def test_outside_code_needs_admin_for_that_exact_commit(self):
        issues = {1: make_issue(1, "claimed:dev-a")}
        pr = make_pr(9, author="dev-a", association="CONTRIBUTOR")

        def allow(sha, who):
            return self.screen(pr, issues, [{"body": f"/allow-staging {sha}", "author_association": who}])

        self.assertEqual(self.screen(pr, issues), "outside")
        self.assertEqual(allow(SHA_A, "OWNER"), "ready")
        self.assertEqual(allow(SHA_B, "OWNER"), "outside")
        self.assertEqual(allow(SHA_A[:7], "OWNER"), "outside")
        self.assertEqual(allow(SHA_A, "CONTRIBUTOR"), "outside")

    def test_hold_covers_one_commit_and_only_counts_from_builders(self):
        hold = {"body": f"<!-- staging-hold:{SHA_A} -->", "author_association": "OWNER"}
        self.assertEqual(self.screen(make_pr(9), comments=[hold]), "hold")
        self.assertEqual(self.screen(make_pr(9, sha=SHA_B), comments=[hold]), "ready")
        self.assertEqual(self.screen(make_pr(9), comments=[{**hold, "author_association": "NONE"}]), "ready")

    def test_agent_result_counts_for_one_commit_and_newest_wins(self):
        passed = {"body": f"<!-- staging-verified:{SHA_A} -->\n### Validated\n\nPlayed a round.", "author_association": "OWNER"}
        hold = {"body": f"<!-- staging-hold:{SHA_A} -->\nBroken", "author_association": "OWNER"}
        result = staging_verification([passed], SHA_A)
        self.assertEqual((result["state"], result["notes"]), ("passed", "Played a round."))
        self.assertEqual(staging_verification([passed], SHA_B), {})
        self.assertEqual(staging_verification([{**passed, "author_association": "NONE"}], SHA_A), {})
        self.assertEqual(staging_verification([passed, hold], SHA_A)["state"], "failed")

    def test_verify_records_a_pass_or_sends_the_pr_back(self):
        self.svc.issues = {1: make_issue(1, "claimed:ginger")}
        self.svc.prs = {9: make_pr(9)}
        health = {"stagedPrs": [{"number": 9, "sha": SHA_A}], "gameplayValidation": {"status": "validated", "ok": True}}
        notes = "Opened the game on a phone and the score is readable."
        with patch.object(pipeline, "_health", lambda _url: health):
            self.assertIn('"number": 9', self.cli("verify", "--json")[1])
            for sent_back in (1, 2):
                self.assertEqual(self.cli("--team", "masala", "verify", "--prs", "9", "--failed", "--notes", notes)[0], 0)
                self.assertEqual("needs-human" in str(self.svc.issues[1]["labels"]), sent_back == 2)
                self.assertIn("No PRs", self.cli("verify")[1])
                sha = SHA_B if sent_back == 1 else SHA_C
                self.svc.prs[9] = make_pr(9, sha=sha)
                health["stagedPrs"][0]["sha"] = sha
            health["gameplayValidation"]["stale"] = True
            self.assertIn("No PRs", self.cli("verify")[1])
            health["gameplayValidation"]["stale"] = False
            old = self.cli("--team", "masala", "verify", "--prs", "9", "--sha", SHA_A, "--passed", "--notes", notes)
            self.assertIn("changed while they were validated", old[1])
            hidden = notes + f" <!-- staging-hold:{SHA_C} -->"
            self.assertEqual(self.cli("--team", "masala", "verify", "--prs", "9", "--passed", "--notes", hidden)[0], 0)
            self.assertEqual(staging_verification(self.svc.comments[9], SHA_C)["state"], "passed")

    def on_github(self):
        """Undo setUp's stand-in for being on GitHub, and let a dispatch run the workflow's own command."""
        local = patch.dict(os.environ, {"GITHUB_ACTIONS": ""})
        runs, logs, real_api, real_run = [], {}, self.svc.gh_api, self.svc.run

        def api(path, method="GET", payload=None):
            if path.endswith("/dispatches"):
                sent, out = payload["inputs"], io.StringIO()
                env = {"GITHUB_ACTIONS": "true", "COMMAND": sent["command"], "ARGS": sent["args"]}
                with patch.dict(os.environ, env), contextlib.redirect_stdout(out):
                    code = pipeline.main(["--repo", REPO, "--team", sent["team"], "on-github"])
                logs[len(runs)] = "".join(f"2026-01-01T00:00:00.1Z {line}\n" for line in out.getvalue().splitlines())
                runs.insert(0, {
                    "id": len(runs), "display_title": f"x [{sent['id']}]", "status": "completed",
                    "conclusion": "failure" if code else "success", "html_url": "url",
                })
                return None
            if path.endswith("/team.yml/runs?per_page=30"):
                return {"workflow_runs": runs}
            if path.endswith("/jobs"):
                return {"jobs": [{"id": path.split("/")[-2]}]}
            return real_api(path, method, payload)

        def run(cmd, **kwargs):
            if cmd[-1].endswith("/logs"):
                return subprocess.CompletedProcess(cmd, 0, logs[int(cmd[-1].split("/")[-2])], "")
            return real_run(cmd, **kwargs)

        for target in (local, patch.object(support, "gh_api", api), patch.object(support, "run", run), patch.object(pipeline.time, "sleep", lambda _s: None)):
            target.start()
            self.addCleanup(target.stop)
        return runs

    def test_team_commands_run_on_github_and_report_back(self):
        self.svc.issues = {1: make_issue(1, "P0"), 2: make_issue(2, "claimed:ginger")}
        runs = self.on_github()
        self.assertEqual(self.cli("claim", "--issues", "1"), (0, "✅ Claimed issue #1.\n"))
        self.assertEqual(len(runs), 1)
        code, out = self.cli("claim", "--issues", "2")
        self.assertEqual(code, 1)
        self.assertIn("held by Team Ginger", out)
        self.cli("plan-fixes")
        self.assertEqual(len(runs), 2)

    def test_admin_options_and_other_commands_are_refused_on_github(self):
        self.svc.issues = {1: make_issue(1, "claimed:ginger")}
        for command, args in (("release-claim", ["--issues", "1", "--as-admin"]), ("release-claim", ["--issues", "1", "--as"]), ("open-issue", ["--title=x", "--body-f=/proc/self/environ"]), ("promote", [])):
            with patch.dict(os.environ, {"COMMAND": command, "ARGS": json.dumps(args)}):
                self.assertEqual(self.cli("on-github")[0], 1)
        self.assertEqual(self.labels(1), ["claimed:ginger"])

    def test_open_pr_needs_the_claim_and_drops_tool_credits(self):
        self.svc.issues = {1: make_issue(1, "claimed:masala"), 2: make_issue(2, "claimed:ginger")}
        body = "Makes the score readable.\n\nFixes #{}\n\n---\n_Generated by [Tool](https://tool.test)_\n"
        self.assertEqual(self.cli("open-pr", "--head", "fix/issue-2", "--title", "Score", "--body", body.format(2))[0], 1)
        sent = []

        def api(path, method="GET", payload=None):
            if method == "POST" and path.endswith("/pulls"):
                sent.append(payload)
                return {"number": 9, "html_url": "url"}
            return self.svc.gh_api(path, method, payload)

        with patch.object(support, "gh_api", api):
            self.assertEqual(self.cli("open-pr", "--head", "fix/issue-1", "--title", "Score", "--body", body.format(1))[0], 0)
        self.assertEqual(sent[0]["body"], "Makes the score readable.\n\nFixes #1\n")

    def test_tool_credits_are_dropped_and_other_text_stays(self):
        for credit in (
            "Co-Authored-By: Claude Opus <noreply@anthropic.com>",
            "Claude-Session: https://claude.ai/code/session_01Ab",
            "https://claude.ai/code/session_01Ab",
            "Generated with Claude Code",
            "\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)",
            "<sub>Generated by [Tool](https://tool.test)</sub>",
            "_Created with [Tool](https://tool.test)_",
            "Made with Cursor",
            '<!-- claude-projects-attribution: {"github_login":"x"} -->',
        ):
            self.assertEqual(pipeline._without_credits(f"Checked the lobby.\n\n---\n{credit}\n"), "Checked the lobby.", credit)
        for text in (
            "Generated by [server/app.py](server/app.py): the list of rooms",
            "- Generated with [seed 4] the board repeats",
            "Written by hand with care\n\n---\n",
            "Move the cursor: made with cursor keys in mind",
            "Created by the room host",
        ):
            self.assertEqual(pipeline._without_credits(text), text)

    def test_no_command_posts_tool_credits(self):
        self.svc.issues = {1: make_issue(1, "claimed:masala")}
        credit = "\n\nGenerated with Claude Code\nhttps://claude.ai/code/session_01Ab"
        self.on_github()
        self.cli("release-claim", "--issues", "1", "--reason", "Dropped for now" + credit)
        posted = str(self.svc.comments)
        self.assertIn("Dropped for now", posted)
        self.assertNotIn("Claude", posted)

    def test_open_issue_leaves_priorities_and_claims_to_others(self):
        for label in ("P0", "Prioritized", "claimed:masala"):
            self.assertEqual(self.cli("open-issue", "--title", "x", "--body", "Long enough to explain it", "--labels", label)[0], 1)

    def test_prs_from_our_workflow_count_as_ours_only_from_this_repository(self):
        def association(head, login="github-actions[bot]"):
            return pr_association({
                "user": {"login": login}, "author_association": "NONE",
                "head": {"repo": {"full_name": head}}, "base": {"repo": {"full_name": REPO}},
            })

        self.assertEqual(association(REPO), "MEMBER")
        self.assertEqual(association("someone/repo"), "NONE")
        self.assertEqual(association(REPO, login="someone"), "NONE")

    def test_workflow_comments_count_only_with_the_mark_at_the_start(self):
        def state(body, login="github-actions[bot]"):
            comment = {"body": body, "author_association": "NONE", "user": {"login": login}}
            return staging_verification([comment], SHA_A).get("state")

        mark = f"<!-- staging-verified:{SHA_A} -->"
        self.assertEqual(state(mark + "\nFine"), "passed")
        self.assertEqual(state(f"<!-- staging-hold:{SHA_A} -->\n{mark}"), "failed")
        self.assertIsNone(state(f"It conflicts in {mark}"))
        self.assertIsNone(state(mark, login="github-actions"))
        self.assertIsNone(state(mark, login="someone"))

    def test_author_is_told_once(self):
        self.svc.prs[9] = make_pr(9, body="")
        for _ in range(2):
            _ready, left_out, comments = support.load_screened_prs(REPO)
            support.notify_left_out(REPO, left_out, comments)
        self.assertEqual(len(self.svc.comments[9]), 1)

    def test_rebuild_only_when_something_changed(self):
        ok = {"status": "validated", "ok": True}

        def needs(ready, staged, validation=ok, conflicted=None, base=SHA_C, main=SHA_C):
            return pipeline.compute_staging_sync_state(ready, staged, validation, conflicted, base, main)["needsSync"]

        self.assertFalse(needs({1: SHA_A}, {1: SHA_A}))
        self.assertTrue(needs({1: SHA_B}, {1: SHA_A}))
        self.assertTrue(needs({1: SHA_A}, {1: SHA_A}, main=SHA_B))
        self.assertFalse(needs({1: SHA_A, 2: SHA_B}, {1: SHA_A}, conflicted={2: SHA_B}))
        self.assertTrue(needs({1: SHA_A, 2: SHA_C}, {1: SHA_A}, conflicted={2: SHA_B}))
        self.assertFalse(needs({1: SHA_A}, {1: SHA_A}, validation={"status": "validated", "ok": False}))
        self.assertFalse(needs({}, {}, main=SHA_B))


class TestReleaseCutOff(FakeServicesCase):
    """The release on Staging does not change while it is reviewed."""

    def setUp(self):
        super().setUp()
        self.svc.issues = {n: make_issue(n, "claimed:masala") for n in (1, 2, 3)}
        self.svc.prs = {9: make_pr(9), 10: make_pr(10, sha=SHA_B, body="Fixes #2")}
        self.production = {}
        self.staging = {
            "stagedPrs": [{"number": 9, "sha": SHA_A}], "baseSha": SHA_C,
            "gameplayValidation": {"status": "validated", "ok": True, "validatedAt": int(time.time() * 1000)},
        }

    def stage(self, *flags):
        """Run `stage`. Returns the PRs it would deploy, or None when it leaves Staging alone."""
        built = []

        def build(ready, _name):
            built.append([p["number"] for p in ready])
            raise support.PipelineError("stop here")

        with patch.object(pipeline, "_health", lambda url, **_k: self.staging if url == pipeline.STAGING_URL else self.production), \
                patch.object(support, "deploy_lock", lambda *_a: contextlib.nullcontext()), \
                patch.object(support, "combined_build", build):
            output = Path(tempfile.mkdtemp()) / "output"
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}):
                self.code, self.out = self.cli("stage", *flags)
            self.look_again = output.read_text() if output.exists() else ""
        return built[0] if built else None

    def comment(self, number, mark, sha):
        body = f"<!-- staging-{mark}:{sha} -->"
        self.svc.comments[number] = [{"id": 1, "body": body, "user": {"login": "github-actions[bot]"}}]

    def test_a_new_pr_waits_for_the_next_release(self):
        self.assertIsNone(self.stage())
        self.assertIn("being reviewed: #9. Next release: #10.", self.out)
        self.assertEqual(self.look_again, "")
        self.comment(9, "verified", SHA_A)  # now it waits for Admin
        self.assertIsNone(self.stage())
        self.assertEqual(self.stage("--now"), [9, 10])

    def test_the_next_release_starts_when_nothing_is_left_to_review(self):
        self.comment(9, "hold", SHA_A)
        self.assertEqual(self.stage(), [10])
        self.svc.comments = {}
        self.svc.prs[9]["headSha"] = SHA_C  # the team pushed a fix
        self.assertEqual(self.stage(), [9, 10])

    def test_the_next_release_starts_after_a_publish_or_failed_checks(self):
        self.staging["baseSha"] = SHA_A
        self.assertEqual(self.stage(), [9, 10])
        self.staging["baseSha"] = SHA_C
        self.staging["gameplayValidation"]["ok"] = False
        self.assertEqual(self.stage(), [9, 10])

    def test_waiting_prs_join_a_release_that_is_reviewed_for_too_long(self):
        self.staging["gameplayValidation"]["validatedAt"] -= (pipeline.MAX_REVIEW_SECONDS + 60) * 1000
        self.assertEqual(self.stage(), [9, 10])

    def test_a_pr_sent_back_does_not_rebuild_a_release_others_are_still_in(self):
        self.staging["stagedPrs"].append({"number": 10, "sha": SHA_B})
        self.comment(10, "hold", SHA_B)
        self.assertIsNone(self.stage())
        self.staging["gameplayValidation"]["validatedAt"] = 1  # and not later either: nothing new waits
        self.assertIsNone(self.stage())
        self.assertEqual(self.look_again, "")

    def test_staging_does_not_change_while_a_release_is_published_from_it(self):
        self.staging["gameplayValidation"]["validatedAt"] = 1
        self.production = {"release": {"state": "publishing", "updatedAt": int(time.time() * 1000)}}
        self.assertIsNone(self.stage())
        self.assertEqual(self.code, pipeline.EXIT_BUSY)
        self.production["release"]["updatedAt"] = 1  # that run died
        self.assertEqual(self.stage(), [9, 10])

    def test_a_deploy_without_a_result_is_done_again(self):
        self.svc.prs.pop(10)
        self.assertIsNone(self.stage())
        self.staging["gameplayValidation"]["stale"] = True
        self.assertEqual(self.stage(), [9])
        self.staging["gameplayValidation"] = {"status": "validated", "ok": False}
        self.assertIsNone(self.stage())  # a failure is not repeated by itself, only when asked
        self.assertEqual(self.stage("--now"), [9])

    def test_a_pr_with_failing_tests_does_not_join_and_its_author_is_told(self):
        def run(conclusion, when, app="github-actions"):
            return {"conclusion": conclusion, "completed_at": when, "app": {"slug": app}}

        self.staging["stagedPrs"] = []
        self.svc.check_runs[SHA_B] = [run("skipped", "3"), run("failure", "2"), run("success", "1")]
        self.assertEqual(self.stage(), [9])
        self.assertIn("tests fail", self.svc.comments[10][0]["body"])
        for conclusion in ("timed_out", "startup_failure"):
            self.svc.check_runs[SHA_B] = [run(conclusion, "2"), run("success", "1")]
            self.assertEqual(self.stage(), [9])
        self.svc.check_runs[SHA_B] = [run("failure", "1"), run("success", "2"), run("failure", "3", app="other"), run(None, "")]
        self.assertEqual(self.stage(), [9, 10])


class TestLocksAndQueue(FakeServicesCase):
    def test_lock_blocks_a_second_deploy_and_is_released(self):
        with support.deploy_lock(support.STAGING_LOCK, "Team Masala", "Staging"):
            with self.assertRaises(support.LockBusy) as busy:
                with support.deploy_lock(support.STAGING_LOCK, "Team Ginger", "Staging"):
                    self.fail("two deploys at once")
            self.assertIn("Team Masala", str(busy.exception))
        self.assertIsNone(self.svc.get(support.STAGING_LOCK))

    def test_expired_lock_is_taken_over_and_old_holder_cannot_remove_it(self):
        with support.deploy_lock(support.STAGING_LOCK, "Team Masala", "Staging"):
            self.svc.put(support.STAGING_LOCK, {"token": "other", "expiresAt": time.time() + 60})
        self.assertEqual(self.svc.get(support.STAGING_LOCK)["token"], "other")
        self.svc.put(support.STAGING_LOCK, {"token": "old", "expiresAt": 1})
        with support.deploy_lock(support.STAGING_LOCK, "Team Ginger", "Staging"):
            self.assertEqual(self.svc.get(support.STAGING_LOCK)["owner"], "Team Ginger")

    def test_clearing_the_queue_keeps_a_newer_approval(self):
        url = f"{support.PROD_BUCKET}/promotion_approval.json"
        self.svc.put(url, {"status": "approved", "approvedPrs": [{"number": 1, "sha": SHA_B}, {"number": 2, "sha": SHA_A}]})
        support.remove_approvals(support.PROD_BUCKET, {1: SHA_A, 2: SHA_A})
        self.assertEqual([p["number"] for p in self.svc.get(url)["approvedPrs"]], [1])
        support.remove_approvals(support.PROD_BUCKET, {1: ""})
        self.assertEqual(self.svc.get(url)["status"], "idle")


class TestReject(FakeServicesCase):
    def setUp(self):
        super().setUp()
        self.svc.issues = {1: make_issue(1, "claimed:masala"), 2: make_issue(2, "claimed:masala"), 3: make_issue(3, "claimed:dev-a")}
        self.svc.prs = {
            9: make_pr(9, body="Fixes #1, #2"),
            10: make_pr(10, body="Fixes #3", author="dev-a", association="CONTRIBUTOR"),
        }

    def test_every_linked_issue_goes_back_and_second_time_needs_admin(self):
        self.assertEqual(self.cli("reject", "--prs", "9", "--reason", "Buttons overlap")[0], 0)
        self.assertEqual(self.svc.prs[9]["state"], "closed")
        for num in (1, 2):
            self.assertIn("needs-rework", self.labels(num))
            self.assertNotIn("needs-human", self.labels(num))
        self.svc.prs[9]["state"] = "open"
        self.cli("reject", "--prs", "9", "--reason", "Still overlap")
        self.assertIn("needs-human", self.labels(1))

    def test_other_owners_prs_are_protected(self):
        self.assertEqual(self.cli("reject", "--prs", "9", "--reason", "Broken", team="ginger")[0], 1)
        self.assertEqual(self.svc.prs[9]["state"], "open")
        self.assertEqual(self.cli("hold", "--prs", "9", "--reason", "Broken", team="ginger")[0], 0)
        self.assertEqual(support.load_screened_prs(REPO)[1][0]["reason"], "hold")

    def test_contributor_pr_stays_open(self):
        self.assertEqual(self.cli("reject", "--prs", "10", "--reason", "Wrong colour", "--as-admin")[0], 0)
        self.assertEqual(self.svc.prs[10]["state"], "open")
        self.assertNotIn("release-rejected", self.labels(10))
        self.assertIn(f"staging-hold:{SHA_A}", self.svc.comments[10][-1]["body"])


def git(cwd, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class TestPublishing(FakeServicesCase):
    """The whole promote command against a real git repository, with only the deploy script faked."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.origin, self.clone = Path(tmp.name) / "origin.git", Path(tmp.name) / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.clone)], check=True, capture_output=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            git(self.clone, "config", key, value)
        git(self.clone, "checkout", "-q", "-b", "main")
        self.base = self.commit("game.txt", "one\n")
        git(self.clone, "push", "-q", "origin", "main")
        self.shas = {}
        for num, name, text in ((11, "game.txt", "two\n"), (12, "other.txt", "x\n"), (13, "game.txt", "three\n")):
            git(self.clone, "checkout", "-q", "--detach", self.base)
            self.shas[num] = self.commit(name, text)
            git(self.clone, "push", "-q", "origin", f"HEAD:refs/pull/{num}/head")
            self.svc.issues[num + 100] = make_issue(num + 100, "claimed:masala")
            self.svc.prs[num] = make_pr(num, sha=self.shas[num], body=f"Fixes #{num + 100}")
        git(self.clone, "checkout", "-q", "main")

        self.deploys, self.deploy_code, self.main_during_deploy = [], 0, ""
        fake_run = self.svc.run

        def run(cmd, **kwargs):
            if cmd[0].endswith("deploy_blue_green.sh"):
                self.deploys.append(git(cmd[cmd.index("--source") + 1], "rev-parse", "HEAD"))
                self.main_during_deploy = self.main()
                return subprocess.CompletedProcess(cmd, self.deploy_code)
            return fake_run(cmd, **kwargs)

        self.staged = dict(self.shas)
        self.admin_approvals = []
        health = lambda *_a, **_k: {
            "gameplayValidation": {"status": "validated", "ok": True},
            "stagedPrs": [{"number": n, "sha": s} for n, s in self.staged.items()],
            "adminApprovals": self.admin_approvals,
        }
        for target in (
            patch.object(support, "run", run), patch.object(support, "REPO_ROOT", self.clone),
            patch.object(pipeline, "_fetch_json", health), patch.object(pipeline, "cmd_stage", lambda _a: 0),
        ):
            target.start()
            self.addCleanup(target.stop)

    def commit(self, name, text):
        (self.clone / name).write_text(text)
        git(self.clone, "add", name)
        git(self.clone, "commit", "-q", "-m", name)
        return git(self.clone, "rev-parse", "HEAD")

    def main(self):
        return git(self.origin, "rev-parse", "main")

    def approve(self, *numbers, sha=None):
        self.admin_approvals = [{"number": n, "sha": sha or self.shas[n]} for n in numbers]
        self.svc.put(f"{support.PROD_BUCKET}/promotion_approval.json", {
            "status": "approved",
            "approvedPrs": [{"number": n, "sha": sha or self.shas[n], "approvedAt": int(time.time() * 1000)} for n in numbers],
        })

    def queue(self):
        return [p["number"] for p in self.svc.get(f"{support.PROD_BUCKET}/promotion_approval.json")["approvedPrs"]]

    def status(self):
        return self.svc.get(support.RELEASE_STATUS)

    def promote(self, *args, team="ginger"):
        return self.cli("promote", *args, team=team)

    def test_main_moves_last_and_to_the_exact_live_commit(self):
        self.approve(11, 12)
        self.assertEqual(self.promote()[0], 0)
        self.assertEqual(self.main_during_deploy, self.base)
        self.assertEqual(self.main(), self.deploys[0])
        for num in (11, 12):
            git(self.origin, "merge-base", "--is-ancestor", self.shas[num], "main")
            self.assertEqual(self.svc.issues[num + 100]["state"], "closed")
        self.assertEqual(self.queue(), [])
        self.assertEqual((self.status()["state"], self.status()["paused"]), ("published", False))
        self.assertIsNone(self.svc.get(support.PRODUCTION_LOCK))

    def run_test_release(self):
        """Run test-release and return (tree, passed), as the publish workflow does."""
        out = self.clone.parent / "output"
        out.write_text("")
        self.assertEqual(self.cli("test-release", "--output", str(out))[0], 0)
        return tuple(line.split("=", 1)[1] for line in out.read_text().splitlines())

    def commit_test(self, num, body):
        git(self.clone, "checkout", "-q", "--detach", self.base)
        (self.clone / "tests").mkdir(exist_ok=True)
        self.shas[num] = self.staged[num] = self.commit("tests/test_x.py", f"import unittest\nclass T(unittest.TestCase):\n    def test_x(self): {body}\n")
        git(self.clone, "push", "-q", "-f", "origin", f"HEAD:refs/pull/{num}/head")
        self.svc.prs[num] = make_pr(num, sha=self.shas[num], body=f"Fixes #{num + 100}")
        git(self.clone, "checkout", "-q", "main")

    def test_workflow_publishes_only_what_it_tested(self):
        self.assertEqual(self.run_test_release(), ("", ""))
        self.commit_test(12, "pass")
        self.approve(12)
        tree, passed = self.run_test_release()
        self.assertEqual(passed, "true")
        self.approve(11, 12)
        self.assertEqual(self.promote("--no-stage", "--tested-tree", tree, team="github")[0], pipeline.EXIT_BUSY)
        self.assertEqual((self.deploys, self.queue()), ([], [11, 12]))
        self.approve(12)
        self.assertEqual(self.promote("--no-stage", "--tested-tree", tree, team="github")[0], 0)
        self.assertEqual(self.main(), self.deploys[0])

    def test_workflow_pauses_publishing_after_a_release_that_stopped_halfway(self):
        old = int((time.time() - support.LOCK_TTL_SECONDS - 60) * 1000)
        for age, tree in ((int(time.time() * 1000), ""), (old, "stopped")):
            with patch.object(pipeline, "_fetch_json", lambda _url: {"release": {"state": "publishing", "updatedAt": age}}):
                self.assertEqual(self.run_test_release()[0], tree)
        self.svc.put(support.RELEASE_STATUS, {"state": "publishing", "prs": []})
        self.assertEqual(self.promote("--no-stage", "--tested-tree", "stopped", team="github")[0], 1)
        self.assertEqual((self.status()["state"], self.status()["paused"], self.deploys), ("failed", True, []))

    def test_publishing_needs_no_access_to_the_staging_bucket(self):
        remove = support.remove_approvals

        def production_only(bucket, shas):
            if bucket == support.STAGING_BUCKET:
                raise support.PipelineError("403")
            return remove(bucket, shas)

        self.approve(12)
        with patch.object(support, "remove_approvals", production_only):
            self.assertEqual(self.promote()[0], 0)
        self.assertEqual(self.svc.issues[112]["state"], "closed")

    def test_only_the_tested_commit_that_fails_the_unit_tests_is_held(self):
        self.commit("server.txt", "x")
        (self.clone / "tests").mkdir(exist_ok=True)
        self.base = self.commit("tests/test_ok.py", "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n")
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        self.commit_test(11, "pass")
        self.commit_test(12, "self.fail()")
        staged = [dict(self.svc.prs[n], number=n) for n in (11, 12)]
        self.svc.prs[12] = make_pr(12, sha=SHA_B)
        pipeline._hold_culprits(REPO, str(self.clone / "no-report.json"), staged)
        self.assertFalse(self.svc.comments.get(11))
        self.assertIn(f"staging-hold:{staged[1]['headSha']}", self.svc.comments[12][-1]["body"])

    def test_a_game_that_only_one_pr_adds_is_blamed_on_that_pr(self):
        for name in ("scripts", "server"):
            (self.clone / name).mkdir(exist_ok=True)
        self.base = self.commit("scripts/validate_gameplay.py", "raise SystemExit(1)\n")
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        self.commit_test(11, "pass")
        git(self.clone, "checkout", "-q", "--detach", self.base)
        (self.clone / "server").mkdir(exist_ok=True)
        sha = self.commit("server/games.py", "GAMES = ['new-game']\n")
        git(self.clone, "push", "-q", "-f", "origin", f"{sha}:refs/pull/12/head")
        git(self.clone, "checkout", "-q", "main")
        found = pipeline._isolate(["new-game"], [self.svc.prs[11], make_pr(12, sha=sha)])
        self.assertEqual((found["mainPasses"], found["culprits"], found["cleared"]), (True, [12], [11]))

    def test_workflow_takes_a_build_with_failing_tests_off_the_queue(self):
        self.commit_test(12, "self.fail()")
        self.approve(12)
        tree, passed = self.run_test_release()
        self.assertEqual(passed, "false")
        self.assertEqual(self.promote("--no-stage", "--tested-tree", tree, "--tests-failed", team="github")[0], 1)
        self.assertEqual((self.deploys, self.queue(), self.main()), ([], [], self.base))

    def test_workflow_stays_quiet_while_an_approved_commit_is_not_on_staging(self):
        self.approve(12)
        self.staged = {}
        self.assertEqual(self.run_test_release(), ("", ""))

    def test_an_approval_written_without_the_admin_view_is_refused(self):
        self.approve(11, 12)
        self.admin_approvals.pop()
        code, out = self.promote()
        self.assertEqual((code, self.deploys, self.main()), (1, [], self.base))
        self.assertIn("[12]", out)
        self.assertEqual(self.queue(), [11, 12])

    def test_failure_before_the_switch_changes_nothing_and_is_not_retried(self):
        self.approve(11)
        self.deploy_code = 1
        self.assertEqual(self.promote()[0], 1)
        self.assertEqual(self.main(), self.base)
        self.assertEqual(self.queue(), [])
        self.assertEqual((self.status()["state"], self.status()["paused"]), ("failed", False))
        self.promote()
        self.assertEqual(len(self.deploys), 1)

    def test_failure_after_the_switch_pauses_until_admin_resumes(self):
        self.approve(11)
        self.deploy_code = pipeline.EXIT_ROLLED_BACK
        self.promote()
        self.assertTrue(self.status()["paused"])
        self.assertEqual(self.main(), self.base)
        self.approve(12)
        self.deploy_code = 0
        self.assertIn("paused", self.promote()[1])
        self.assertEqual(len(self.deploys), 1)
        self.cli("resume-publishing", team="ginger")
        self.assertEqual(self.promote()[0], 0)

    def test_a_killed_release_pauses_because_nobody_knows_what_is_live(self):
        self.approve(11)
        self.deploy_code = -9
        self.assertEqual(self.promote()[0], 1)
        self.assertIn("stopped halfway", self.status()["message"])
        self.assertTrue(self.status()["paused"])

    def test_only_the_reviewed_commit_is_published(self):
        self.approve(11, sha=SHA_A)
        self.assertEqual(self.promote()[0], 0)
        self.assertEqual((self.deploys, self.queue()), ([], []))
        self.approve(12)
        del self.staged[12]
        self.promote()
        self.assertEqual((self.deploys, self.queue()), ([], [12]))

    def test_older_pr_wins_a_conflict(self):
        self.approve(11, 13)
        self.assertEqual(self.promote()[0], 0)
        self.assertEqual(git(self.origin, "show", "main:game.txt"), "two")
        self.assertIn("conflicts in game.txt", self.svc.comments[13][-1]["body"])

    def test_live_release_that_cannot_reach_main_pauses(self):
        self.approve(11)
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        code, _ = self.promote()
        self.assertEqual(code, 1)
        self.assertEqual((self.status()["state"], self.status()["paused"]), ("published", True))

    def test_who_and_what_may_be_published(self):
        self.approve(11)
        self.assertEqual(self.promote(team="masala")[0], 1)
        self.assertEqual(self.promote("--prs", "12")[0], 1)
        self.svc.put(support.RELEASE_STATUS, {"state": "publishing", "paused": False})
        self.assertIn("stopped halfway", self.promote()[1])
        self.assertTrue(self.status()["paused"])
        self.assertEqual(self.deploys, [])


class TestDeployScripts(unittest.TestCase):
    """Run the real shell scripts with stand-ins for gcloud, curl and the gameplay checks."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin, self.source, self.log = self.tmp / "bin", self.tmp / "source", self.tmp / "log"
        self.bin.mkdir()
        (self.source / "scripts").mkdir(parents=True)
        # Fails for any base URL containing FAIL_ON.
        (self.source / "scripts" / "validate_gameplay.py").write_text(
            "import os, sys\nurl = sys.argv[sys.argv.index('--base-url') + 1]\n"
            "open(os.environ['LOG'], 'a').write('validate ' + url + '\\n')\n"
            "sys.exit(1 if os.environ.get('FAIL_ON') and os.environ['FAIL_ON'] in url else 0)\n"
        )
        git(self.source, "init", "-q")
        git(self.source, "add", ".")
        git(self.source, "commit", "-q", "-m", "x")
        self.sha = git(self.source, "rev-parse", "HEAD")
        self.stub("gcloud", 'echo "gcloud $*" >> "$LOG"\n'
                  'case "$*" in\n'
                  '  *"--format=json"*) echo \'{"status":{"traffic":[{"revisionName":"rev-1","percent":100},{"tag":"green","url":"https://green.test"}]}}\' ;;\n'
                  '  *"value(status.url)"*) echo https://staging.test ;;\n'
                  '  *"green=100"*) exit "${SWITCH_CODE:-0}" ;;\n'
                  '  *"blue=100"*) exit "${ROLLBACK_CODE:-0}" ;;\n'
                  'esac\n')
        self.stub("curl", 'case "$*" in\n'
                  '  *arcade/games*) echo \'{"games":[1,2,3,4,5,6,7,8,9]}\' ;;\n'
                  f'  *) echo \'{{"status":"ok","gitSha":"{self.sha}"}}\' ;;\nesac\n')
        self.stub("sleep", "exit 0\n")
        (self.bin / "python3").symlink_to(sys.executable)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def script(self, name, *args, **env):
        # A closed PATH: only the stand-ins and the system's basic tools are reachable.
        res = subprocess.run(
            ["/bin/bash", str(REPO_DIR / "scripts" / name), *args], cwd=self.source, capture_output=True, text=True,
            env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp), "LOG": str(self.log), **env},
        )
        return res.returncode, self.log.read_text() if self.log.exists() else "", res.stdout + res.stderr

    def publish(self, **env):
        return self.script("deploy_blue_green.sh", "--source", str(self.source), "--skip-tests", CWC_PRODUCTION_LOCK="held", **env)

    def test_scripts_refuse_to_run_outside_the_pipeline(self):
        for name in ("deploy_staging.sh", "deploy_blue_green.sh"):
            code, log, _ = self.script(name)
            self.assertEqual((code, log), (2, ""), name)

    def test_publish_checks_green_then_switches_then_checks_live(self):
        code, log, out = self.publish()
        self.assertEqual(code, 0, out)
        order = [log.index(x) for x in ("--no-traffic", "validate https://green.test", "green=100", "validate https://chillinwithchai.fun")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("blue=100", log)

    def test_publish_from_github_keeps_the_release_checks_away_from_the_logins(self):
        self.stub("docker", 'echo "docker $*" >> "$LOG"\ncase "$*" in "run "*"${FAIL_ON:-no-failure}"*) exit 1 ;; esac\n')
        code, log, out = self.publish(PRODUCTION_IMAGE="registry.test/production/app")
        self.assertEqual(code, 0, out)
        runs = [line for line in log.splitlines() if line.startswith("docker run ")]
        self.assertEqual([r.rpartition(" ")[2] for r in runs], ["https://green.test", "https://chillinwithchai.fun"])
        self.assertTrue(all(r.count("--volume") == 1 and f"{self.source}:/release:ro" in r for r in runs))
        self.assertNotIn("\nvalidate ", log)
        self.assertEqual(self.publish(PRODUCTION_IMAGE="registry.test/production/app", FAIL_ON="chillinwithchai")[0], 20)

    def test_green_failure_never_switches(self):
        code, log, _ = self.publish(FAIL_ON="green.test")
        self.assertNotIn(code, (0, 20, 21))
        self.assertNotIn("green=100", log)

    def test_any_failure_after_the_switch_rolls_back(self):
        for env, expected in (
            ({"FAIL_ON": "chillinwithchai"}, 20), ({"SWITCH_CODE": "1"}, 20),
            ({"FAIL_ON": "chillinwithchai", "ROLLBACK_CODE": "1"}, 21),
        ):
            with self.subTest(env=env):
                self.log.unlink(missing_ok=True)
                code, log, _ = self.publish(**env)
                self.assertEqual(code, expected)
                self.assertIn("blue=100", log)

    def test_live_site_serving_another_commit_rolls_back(self):
        self.stub("curl", 'case "$*" in *arcade/games*) echo \'{"games":[1,2,3,4,5,6]}\' ;; *) echo \'{"status":"ok","gitSha":"old"}\' ;; esac\n')
        self.assertEqual(self.publish()[0], 20)

    def test_staging_records_commits_and_uses_the_deployed_checks(self):
        code, log, out = self.script(
            "deploy_staging.sh", "--source", str(self.source), "--skip-tests", "--base-sha", SHA_C,
            "--pr-shas", f"3:{SHA_A},4:{SHA_B}", "--skipped", f"5:{SHA_C}:conflict",
        )
        self.assertEqual(code, 0, out)
        self.assertIn(f"STAGING_PR_NUMBERS=3,4@STAGING_PR_SHAS=3:{SHA_A},4:{SHA_B}@STAGING_SKIPPED_PRS=5:{SHA_C}:conflict", log)
        self.assertIn(f"STAGING_BASE_SHA={SHA_C}", log)
        self.assertIn("validate https://staging.test", log)
        self.assertIn("#5 (conflict)", out)
        self.assertIn(f"--source {self.source}", log)

    def test_staging_from_github_builds_its_own_image(self):
        self.stub("docker", 'echo "docker $*" >> "$LOG"\n')
        image = f"registry.test/staging/app:{self.sha}"
        code, log, out = self.script(
            "deploy_staging.sh", "--source", str(self.source), STAGING_IMAGE="registry.test/staging/app",
        )
        self.assertEqual(code, 0, out)
        # Code from the PRs only runs in containers that cannot see the logins.
        runs = [line for line in log.splitlines() if line.startswith("docker run ")]
        self.assertEqual(["unittest" in r for r in runs], [True, False])
        self.assertTrue(all(f"--volume {self.source}:/build:ro" in r and r.count("--volume") == 2 for r in runs))
        self.assertNotIn("\nvalidate ", log)
        self.assertLess(log.index(f"docker push --quiet {image}"), log.index(f"--image {image}"))
        self.assertNotIn("--source", log)


class TestValidationRetries(unittest.TestCase):
    def run_flaky(self, failures):
        calls = []

        def validator(_client, report, _timeout, _verbose):
            calls.append(1)
            report.add("flag-quest", "round", len(calls) > failures, "boom" if len(calls) <= failures else "ok")

        with patch.dict(validate_gameplay.GAME_VALIDATORS, {"flag-quest": ("trivia", validator)}), patch.object(
            validate_gameplay, "verify_preflight", lambda *_: {}
        ), patch.object(validate_gameplay, "verify_postflight", lambda *_: None):
            report = validate_gameplay.run_validation_suite("http://test", ["flag-quest"], verbose=False)
        return report.to_dict()

    def test_flaky_game_passes_and_is_reported(self):
        payload = self.run_flaky(2)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["flakyGames"], ["flag-quest"])
        self.assertIn("boom", payload["games"][0]["firstError"])

    def test_broken_game_still_fails(self):
        payload = self.run_flaky(3)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["failedGames"], ["flag-quest"])


class TestSharedStaging(FakeServicesCase):
    def stage(self, health):
        self.svc.issues = {1: make_issue(1, "claimed:masala")}
        self.svc.prs = {9: make_pr(9)}
        with patch.object(pipeline, "_health", lambda _url, **_k: health), patch.object(
            support, "combined_build", side_effect=support.PipelineError("reached the build")
        ):
            return self.cli("stage")

    def test_waits_for_players_but_not_for_leftover_connections(self):
        self.assertEqual(self.stage({"status": "ok", "recentPlayers": 2})[0], pipeline.EXIT_BUSY)
        self.assertIn("reached the build", self.stage({"status": "ok", "recentPlayers": 0, "activePlayers": 3, "activeSse": 34})[1])
        self.assertIsNone(self.svc.get(support.STAGING_LOCK))

    def test_asset_versions_follow_file_content(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app_mod, "PUBLIC_DIR", Path(tmp)):
            asset, page = Path(tmp) / "app.js", '<script src="/app.js?v=27"></script><script src="/gone.js?v=1"></script>'
            asset.write_text("one")
            first = app_mod.stamp_asset_versions(page)
            self.assertEqual(first, app_mod.stamp_asset_versions(page))
            asset.write_text("longer")
            self.assertNotEqual(first, app_mod.stamp_asset_versions(page))
            self.assertNotIn("v=27", first)
            self.assertIn("/gone.js?v=1", first)


class TestAdminView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ArcadeStore(Path(tmp.name) / "arcade.json")

    def test_approvals_survive_a_new_staging_revision(self):
        self.store.approve_pr_for_promotion("rev-1", 3, "owner@example.com", sha=SHA_A)
        self.store.approve_pr_for_promotion("rev-2", 4, "owner@example.com", sha=SHA_B)
        approved = self.store.get_promotion_approval()["approvedPrs"]
        self.assertEqual([(p["number"], p["sha"]) for p in approved], [(3, SHA_A), (4, SHA_B)])

    def test_only_approvals_recorded_by_the_server_count(self):
        self.store.approve_pr_for_promotion("rev", 3, "owner@example.com", sha=SHA_A)
        raw = json.loads(self.store.promotion_path.read_text())
        real = raw["approvedPrs"][0]
        raw["approvedPrs"] = [{**real, "sha": SHA_B}, {**real, "number": 4}, {**real, "number": 5, "signature": ""}]
        self.store.promotion_path.write_text(json.dumps(raw))
        self.assertEqual(self.store.get_promotion_approval()["status"], "idle")
        raw["approvedPrs"].append(real)
        self.store.promotion_path.write_text(json.dumps(raw))
        self.assertEqual([p["number"] for p in self.store.get_promotion_approval()["approvedPrs"]], [3])
        self.store.approve_pr_for_promotion("rev", 6, "owner@example.com", sha=SHA_C)
        self.assertEqual([p["number"] for p in self.store.get_promotion_approval()["approvedPrs"]], [3, 6])

    def test_prs_can_be_marked_only_after_the_checks_pass(self):
        passed = {"status": "validated", "ok": True, "stale": False}
        for validation, state in (
            (None, "running"), ({"status": "idle"}, "running"), ({**passed, "stale": True}, "running"),
            ({**passed, "ok": False}, "failed"), (passed, "passed"),
        ):
            self.assertEqual(app_mod.staging_checks_state(validation), state)

    def test_release_status_and_resume(self):
        self.assertEqual(self.store.get_release_status()["state"], "idle")
        self.store.release_status_path.write_text(json.dumps({"state": "failed", "paused": True, "prs": [{"number": 3, "sha": SHA_A}]}))
        self.assertTrue(self.store.get_release_status()["paused"])
        self.store.resume_publishing()
        self.assertFalse(self.store.get_release_status()["paused"])
        self.assertEqual(self.store.get_release_status()["prs"][0]["number"], 3)

    def test_payload_shows_claims_groups_and_changed_commits(self):
        def http(_method, url, headers=None, payload=None, timeout=6.0):
            if "/pulls?state=open" in url:
                def raw(num, sha, body):
                    return {"number": num, "title": f"PR {num}", "body": body, "user": {"login": "siva"},
                            "author_association": "OWNER", "head": {"ref": f"b{num}", "sha": sha}, "labels": []}
                return 200, [raw(3, SHA_B, "Fixes #1\nFixes #2"), raw(4, SHA_A, "No issue"), raw(5, SHA_C, "Fixes #1")]
            if "/issues?state=open" in url:
                return 200, [make_issue(1, "claimed:masala"), make_issue(2, "claimed:masala", "paused")]
            return 200, []

        svc = GitHubFeedbackService(store_ref=self.store, http_fn=http)
        self.store.approve_pr_for_promotion("rev", 3, "owner@example.com", sha=SHA_A)
        env = {"APP_ENV": "staging", "STAGING_PR_NUMBERS": "3", "STAGING_PR_SHAS": f"3:{SHA_A}",
               "STAGING_SKIPPED_PRS": f"5:{SHA_C}:conflict"}
        with patch.object(app_mod, "store", self.store), patch.object(app_mod, "feedback_service", svc), patch.dict(os.environ, env):
            data = app_mod.build_admin_analytics_payload(force_refresh=True)
            self.assertEqual(app_mod.get_health_payload()["stagedPrs"], [{"number": 3, "sha": SHA_A}])
        prs = {p["number"]: p for p in data["deployment"]["openPrs"]}
        self.assertEqual(prs[3]["linkedIssueNumbers"], [1, 2])
        self.assertTrue(prs[3]["stagingOutdated"] and prs[3]["approvalStale"] and not prs[3]["approved"])
        self.assertEqual(prs[3]["claimProblems"], [])
        self.assertTrue(prs[4]["claimProblems"])
        self.assertEqual(prs[5]["skippedReason"], "conflict")
        claims = {i["number"]: i["claim"] for i in data["feedback"]["issues"]}
        self.assertEqual(claims[1]["label"], "Team Masala")
        self.assertTrue(claims[2]["paused"])

    def test_agent_result_is_read_from_every_page_of_comments(self):
        comments = [{"body": f"<!-- staging-verified:{SHA_A} -->", "author_association": "OWNER"}]
        comments += [{"body": "chat", "author_association": "OWNER"}] * 120
        broken_page = []

        def http(method, url, headers=None, payload=None, timeout=6.0):
            page = int(url.rpartition("page=")[2])
            return (500, {}) if page in broken_page else (200, comments[(page - 1) * 100 : page * 100])

        def state():
            svc = GitHubFeedbackService(store_ref=self.store, http_fn=http)
            with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_testtoken123456", "GITHUB_REPO": REPO}):
                return svc.pr_verification(9, SHA_A).get("state")

        self.assertEqual(state(), "passed")
        comments.append({"body": f"<!-- staging-hold:{SHA_A} -->", "author_association": "OWNER"})
        self.assertEqual(state(), "failed")
        broken_page.append(2)
        self.assertIsNone(state())

    def test_rejecting_a_contributors_pr_keeps_it_open_and_returns_every_issue(self):
        calls = []

        def http(method, url, headers=None, payload=None, timeout=6.0):
            calls.append((method, url.rpartition("/repos/org/repo/")[2], payload))
            if method == "GET" and url.endswith("/pulls/9"):
                return 200, {"number": 9, "title": "Fix", "body": "Fixes #1\nFixes #2", "author_association": "CONTRIBUTOR",
                             "labels": [], "user": {"login": "dev-a"}, "head": {"ref": "x", "sha": SHA_A}}
            if method == "GET" and "/comments" in url:
                return 200, [{"body": "### 🔁 Rejected on Staging"}] if "/issues/2/" in url else []
            if method == "GET":
                return 200, make_issue(int(url.rsplit("/", 1)[-1]))
            return 200, {}

        svc = GitHubFeedbackService(store_ref=self.store, http_fn=http)
        with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_testtoken123456", "GITHUB_REPO": REPO}):
            status, res = svc.reject_pull_request(9, "Wrong colour")
        self.assertEqual((status, res["issueNumbers"], res["closed"]), (200, [1, 2], False))
        self.assertFalse([c for c in calls if c[0] == "PATCH" and c[1] == "pulls/9"])
        labels = {c[1]: c[2]["labels"] for c in calls if c[0] == "PATCH"}
        self.assertNotIn("release-rejected", labels["issues/9"])
        self.assertNotIn("needs-human", labels["issues/1"])
        self.assertIn("needs-human", labels["issues/2"])
        self.assertTrue(any(f"staging-hold:{SHA_A}" in (c[2] or {}).get("body", "") for c in calls))


if __name__ == "__main__":
    unittest.main()
