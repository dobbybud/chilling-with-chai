"""Today's Shooting Stars: the same prompts for everyone, no answers given away, nothing stored."""

import http.client
import json
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from server import app as app_mod, daily
from server.starshot_bank import STARSHOT_QUESTIONS
from tests.frontend import PUBLIC

DAY = date(2026, 12, 27)


class TestDailyPrompts(unittest.TestCase):
    def test_same_for_everyone_and_new_every_day(self):
        self.assertEqual(daily.prompts_for_day(DAY), daily.prompts_for_day(DAY))
        tomorrow = daily.prompts_for_day(DAY + timedelta(days=1))
        self.assertFalse({q["id"] for q in daily.prompts_for_day(DAY)} & {q["id"] for q in tomorrow})

    def test_every_prompt_gets_its_day(self):
        days = len(STARSHOT_QUESTIONS) // daily.PROMPTS_PER_DAY
        start = date.fromordinal(DAY.toordinal() // days * days)
        shown = [q["id"] for i in range(days) for q in daily.prompts_for_day(start + timedelta(days=i))]
        self.assertEqual(len(shown), len(set(shown)))
        self.assertEqual(len(shown), days * daily.PROMPTS_PER_DAY)

    def test_only_a_day_that_is_today_somewhere(self):
        now = datetime(2026, 12, 27, 23, 0, tzinfo=timezone.utc)
        for raw, allowed in (("2026-12-26", 1), ("2026-12-27", 1), ("2026-12-28", 1), ("2026-12-29", 0), ("2026-12-25", 0), ("x", 0), (None, 0)):
            self.assertEqual(bool(daily.parse_day(raw, now)), bool(allowed), raw)

    def test_prompts_do_not_carry_the_answers(self):
        for prompt in daily.public_prompts(DAY):
            self.assertEqual(set(prompt), {"category", "text", "hint"})


class TestDailyScore(unittest.TestCase):
    def test_rarity_decides(self):
        prompt = daily.prompts_for_day(DAY)[1]
        for tier, stars, points, altitude, zone in (
            ("liftoff", 1, 10, 100, "Troposphere"),
            ("supernova", 6, 100, 1000, "Deep Space"),
        ):
            name = prompt["tiers"][tier][0]["name"]
            got = daily.score_answer(DAY, 1, f"  {name.lower()} ")
            self.assertEqual((got["checked"], got["stars"], got["points"], got["answer"]), (True, stars, points, name))
            self.assertEqual((got["tier"], got["altitude"], got["zone"], got["matched"]), (tier, altitude, zone, True))
            self.assertFalse(got["spellCorrected"])
            self.assertFalse(got["liveVerified"])
            self.assertEqual(bool(got["rarer"]), tier != "supernova")

    def test_misspelled_right_answer_is_accepted_on_daily(self):
        mammal_prompt = next(q for q in STARSHOT_QUESTIONS if q["id"] == "ss-114")
        with mock.patch.object(daily, "prompts_for_day", return_value=[mammal_prompt]):
            got = daily.score_answer(DAY, 0, "Squrrel")
        self.assertEqual((got["checked"], got["stars"], got["points"], got["answer"]), (True, 1, 10, "Squirrel"))

    def test_unlisted_answers_are_looked_up_as_in_the_game(self):
        def lookup(**found):
            base = {"status": "verified", "canonical": "", "tier": "scrubbed"}
            with mock.patch.object(daily, "validate_new_answer_realtime", return_value={**base, **found}) as patched:
                result = daily.score_answer(DAY, 0, "zzqx unknown")
                patched.assert_called_once()
                self.assertTrue(patched.call_args.kwargs.get("allow_spell_fix"))
                return result

        verified = lookup(canonical="Zzqx", tier="lunar")
        self.assertEqual((verified["points"], verified["tier"], verified["altitude"], verified["zone"]), (60, "lunar", 600, "Lunar Space"))
        self.assertEqual((verified["matched"], verified["liveVerified"], verified["rawAnswer"]), (True, True, "zzqx unknown"))
        wrong = lookup(status="rejected")
        self.assertEqual((wrong["checked"], wrong["stars"], wrong["points"], wrong["answer"]), (True, 0, 0, "zzqx unknown"))
        self.assertEqual((wrong["tier"], wrong["altitude"], wrong["zone"], wrong["matched"], wrong["liveVerified"]), ("scrubbed", 0, "Launchpad", False, False))
        self.assertEqual(lookup(status="offline"), {"checked": False})

    def test_a_busy_server_asks_to_try_again(self):
        taken = [daily._lookups.acquire(blocking=False) for _ in range(4)]
        try:
            self.assertTrue(all(taken))
            self.assertEqual(daily.score_answer(DAY, 0, "zzqx unknown"), {"checked": False})
        finally:
            for _ in taken:
                daily._lookups.release()


class TestDailyAssets(unittest.TestCase):
    def test_daily_page_reuses_starshot_launch_assets(self):
        html = daily.render_daily_page("https://chillinwithchai.fun")
        self.assertIn('<link rel="stylesheet" href="/starshot.css" />', html)
        self.assertIn('<link rel="stylesheet" href="/daily.css" />', html)
        self.assertLess(html.index("/starshot.css"), html.index("/daily.css"))
        self.assertIn('<script src="/starshot.js" defer></script>', html)
        self.assertIn('<script src="/daily.js" defer></script>', html)
        self.assertLess(html.index("/starshot.js"), html.index("/daily.js"))

        js = (PUBLIC / "daily.js").read_text(encoding="utf-8")
        self.assertIn('id: "starshot-canvas"', js)
        self.assertIn("new window.StarshotLaunch(", js)
        self.assertIn("ss-prompt-card", js)
        self.assertIn("ss-tier-strip", js)
        self.assertIn("activeLaunch.replay()", js)
        self.assertIn("stopLaunch()", js)
        self.assertIn("prefers-reduced-motion: reduce", js)

        starshot_js = (PUBLIC / "starshot.js").read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion: reduce", starshot_js)
        self.assertIn("function playerInitials(", starshot_js)

    def test_spell_corrected_daily_score_reports_raw_and_canonical(self):
        water_bird = next(q for q in STARSHOT_QUESTIONS if q["id"] == "ss-1")
        with mock.patch.object(daily, "prompts_for_day", return_value=[water_bird, water_bird, water_bird]):
            got = daily.score_answer(DAY, 0, "flamengo")
        self.assertTrue(got["checked"])
        self.assertTrue(got["matched"])
        self.assertTrue(got["spellCorrected"])
        self.assertFalse(got["liveVerified"])
        self.assertEqual((got["rawAnswer"], got["answer"]), ("flamengo", "Flamingo"))
        self.assertEqual((got["tier"], got["altitude"], got["zone"], got["points"]), ("liftoff", 100, "Troposphere", 10))


class TestDailyPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = app_mod.ArcadeHTTPServer(("127.0.0.1", 0), app_mod.GreatMindsHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            conn.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"})
            res = conn.getresponse()
            return res.status, res.read().decode("utf-8")
        finally:
            conn.close()

    def test_page_prompts_and_answers(self):
        today = datetime.now(timezone.utc).date()
        status, html = self._request("GET", "/daily")
        self.assertEqual(status, 200)
        for part in ("Shooting Stars", "/starshot.js?v=", "/starshot.css?v=", "/daily.js?v=", "/daily.css?v=", 'data-start-game="starshot"', "/daily?utm_source=daily"):
            self.assertIn(part, html)
        head, _, _ = html.partition("</head>")
        home_status, home = self._request("GET", "/")
        self.assertEqual(home_status, 200)
        font_url = next(line.strip().split('"')[1] for line in home.splitlines() if "fonts.googleapis.com/css2" in line)
        self.assertIn(font_url.replace("&", "&amp;"), head)
        self.assertIn("/daily.css?v=", head)
        status, raw = self._request("GET", f"/api/daily?date={today}")
        self.assertEqual((status, len(json.loads(raw)["prompts"])), (200, 3))
        self.assertNotIn("tiers", raw)
        self.assertEqual(self._request("GET", "/api/daily?date=2020-01-01")[0], 400)

        name = daily.prompts_for_day(today)[0]["tiers"]["lunar"][0]["name"]
        good = {"date": today.isoformat(), "index": 0, "answer": name}
        status, raw = self._request("POST", "/api/daily/answer", good)
        payload = json.loads(raw)
        self.assertEqual((status, payload["points"], payload["tier"], payload["altitude"], payload["zone"], payload["matched"]), (200, 60, "lunar", 600, "Lunar Space", True))
        for bad in ({"index": 3}, {"index": -1}, {"index": True}, {"index": "0"}, {"answer": " "}, {"date": "2020-01-01"}):
            self.assertEqual(self._request("POST", "/api/daily/answer", {**good, **bad})[0], 400, bad)

    def test_the_browser_keeps_and_shares_no_answers(self):
        js = (PUBLIC / "daily.js").read_text(encoding="utf-8")
        self.assertIn("results.push({ stars: result.stars, points: result.points });", js)
        share = js.split("function shareText()", 1)[1].split("\n  }", 1)[0]
        self.assertNotIn("answer", share)


if __name__ == "__main__":
    unittest.main()
