"""Unit tests for Issue #192: Privacy-safe device, TV screen, retention, peak-hour & connection insights."""

import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import server.app as app_mod
from server import insights as insights_mod
from server.store import STATS_RETENTION_DAYS, ArcadeStore
from tests.frontend import PUBLIC


class TestInsightsNormalization(unittest.TestCase):
    def test_device_and_tv_classification_discards_raw_ua(self):
        cases = [
            ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1", "", "ios"),
            ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 CriOS/122.0", "", "ios"),
            ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/123.0.0.0 Mobile Safari/537.36", "", "android"),
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/123.0.0.0 Safari/537.36", "", "desktop"),
            ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/123.0.0.0", "", "desktop"),
            ("Mozilla/5.0 (SMART-TV; Linux; Tizen 6.5) AppleWebKit/537.36", "", "tv"),
            ("Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36", "", "tv"),
            ("Mozilla/5.0 (Linux; Android 11; AFTMM Build/NS6281) AppleWebKit/537.36", "", "tv"),
            ("Mozilla/5.0 (Linux; Android 12; Chromecast) CrKey/1.56", "", "tv"),
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/123.0", "tv", "tv"),
            ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)", "host_display", "tv"),
        ]
        for ua, vm, expected in cases:
            self.assertEqual(insights_mod.classify_device_bucket(ua, vm), expected, (ua, vm))

    def test_bot_and_automation_detection(self):
        bot_uas = [
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 HeadlessChrome/123.0.0.0 Safari/537.36",
            "ChillingWithChai-GameplayValidator/1.0",
            "curl/8.4.0",
            "python-requests/2.31.0",
            "Mozilla/5.0 AppleWebKit/537.36 (compatible; GPTBot/1.0)",
            "Twitterbot/1.0",
            "Playwright/1.42",
        ]
        for ua in bot_uas:
            self.assertTrue(insights_mod.is_bot_or_automated(ua), ua)

        human_uas = [
            "Mozilla/5.0",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/123.0.0.0 Mobile Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/123.0.0.0 Safari/537.36",
        ]
        for ua in human_uas:
            self.assertFalse(insights_mod.is_bot_or_automated(ua), ua)

        self.assertTrue(insights_mod.is_bot_or_automated("Mozilla/5.0", headers={"X-Chai-Automation": "1"}))
        self.assertTrue(insights_mod.is_bot_or_automated("Mozilla/5.0", body={"testRoom": True}))
        self.assertTrue(insights_mod.is_bot_or_automated("Mozilla/5.0", body={"isPreview": True}))

    def test_language_normalization(self):
        self.assertEqual(insights_mod.normalize_language("en-us"), "en-US")
        self.assertEqual(insights_mod.normalize_language("en_IN"), "en-IN")
        self.assertEqual(insights_mod.normalize_language("te"), "te")
        self.assertEqual(insights_mod.normalize_language("hi"), "hi")
        self.assertEqual(insights_mod.normalize_language("zh-Hans-CN"), "zh-CN")
        self.assertEqual(insights_mod.normalize_language("", "te-IN,te;q=0.9,en;q=0.8"), "te-IN")
        self.assertEqual(insights_mod.normalize_language("<script>alert(1)</script>"), "")
        self.assertEqual(insights_mod.normalize_language(""), "")

    def test_timezone_region_mapping(self):
        self.assertEqual(insights_mod.normalize_timezone_region("America/Los_Angeles"), "North America")
        self.assertEqual(insights_mod.normalize_timezone_region("America/Toronto"), "North America")
        self.assertEqual(insights_mod.normalize_timezone_region("Pacific/Honolulu"), "North America")
        self.assertEqual(insights_mod.normalize_timezone_region("America/Sao_Paulo"), "Latin America")
        self.assertEqual(insights_mod.normalize_timezone_region("Asia/Kolkata"), "India / South Asia")
        self.assertEqual(insights_mod.normalize_timezone_region("Europe/London"), "Europe")
        self.assertEqual(insights_mod.normalize_timezone_region("Asia/Dubai"), "Middle East & Africa")
        self.assertEqual(insights_mod.normalize_timezone_region("Africa/Nairobi"), "Middle East & Africa")
        self.assertEqual(insights_mod.normalize_timezone_region("Asia/Tokyo"), "East & SE Asia")
        self.assertEqual(insights_mod.normalize_timezone_region("Australia/Sydney"), "Oceania")
        self.assertEqual(insights_mod.normalize_timezone_region("UTC"), "UTC")
        self.assertEqual(insights_mod.normalize_timezone_region("Mars/Olympus_Mons"), "Other")
        self.assertEqual(insights_mod.normalize_timezone_region(""), "")

    def test_landing_path_strips_room_codes_and_query_strings(self):
        self.assertEqual(insights_mod.normalize_landing_path("/"), "/")
        self.assertEqual(insights_mod.normalize_landing_path("/?room=WXYZ&utm_source=wa"), "/")
        self.assertEqual(insights_mod.normalize_landing_path("/daily?utm_source=daily&secret=1"), "/daily")
        self.assertEqual(insights_mod.normalize_landing_path("/play/WXYZ?token=abc"), "/play")
        self.assertEqual(insights_mod.normalize_landing_path("/room/ABCD?name=Alice"), "/play")
        self.assertEqual(insights_mod.normalize_landing_path("/tv"), "/play")
        self.assertEqual(insights_mod.normalize_landing_path("/game/starshot?ref=123"), "/game/starshot")
        self.assertEqual(insights_mod.normalize_landing_path("/games/shooting-stars?utm=x"), "/game/shooting-stars")
        # Unknown slugs or room codes under /game/ must map to Other
        self.assertEqual(insights_mod.normalize_landing_path("/game/WXYZ"), "Other")
        self.assertEqual(insights_mod.normalize_landing_path("/admin?secret=yes"), "Other")
        self.assertEqual(insights_mod.normalize_landing_path("/private/email@example.com"), "Other")


class TestInsightsStoreAggregation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "arcade.json"
        self.store = ArcadeStore(self.path)

    def test_small_language_and_tz_buckets_rolled_into_other(self):
        today = date(2026, 12, 27)
        # 5 distinct devices for en-IN / India / South Asia -> kept distinct
        for i in range(5):
            self.store.record_insight_visit(
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)",
                language="en-IN",
                time_zone="Asia/Kolkata",
                landing_path="/",
                device_id=f"device-india-{i:04d}",
                today=today,
            )
        # 4 distinct devices for fr-FR / Oceania (even with 3 visits each -> 12 visits, 4 unique < 5) -> rolled into Other
        for i in range(4):
            for _ in range(3):
                self.store.record_insight_visit(
                    user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8)",
                    language="fr-FR",
                    time_zone="Australia/Sydney",
                    landing_path="/daily",
                    device_id=f"device-small-{i:04d}",
                    today=today,
                )

        ins = self.store.get_insights_analytics(days=30, today=today)["last30d"]
        lang_map = {b["label"]: b for b in ins["languages"]["buckets"]}
        tz_map = {b["label"]: b for b in ins["timeZoneRegions"]["buckets"]}

        self.assertIn("en-IN", lang_map)
        self.assertEqual(lang_map["en-IN"]["uniqueDevices"], 5)
        self.assertNotIn("fr-FR", lang_map)
        self.assertIn("Other", lang_map)
        self.assertEqual(lang_map["Other"]["uniqueDevices"], 4)
        self.assertEqual(lang_map["Other"]["count"], 12)

        self.assertIn("India / South Asia", tz_map)
        self.assertEqual(tz_map["India / South Asia"]["uniqueDevices"], 5)
        self.assertNotIn("Oceania", tz_map)
        self.assertIn("Other", tz_map)
        self.assertEqual(tz_map["Other"]["uniqueDevices"], 4)

    def test_returning_devices_and_repeat_hosts_7d_and_30d(self):
        today = date(2026, 12, 27)
        day_minus_12 = today - timedelta(days=12)
        day_minus_2 = today - timedelta(days=2)

        # Device A: active on day -12 and today -> returning in both 7d and 30d
        self.store.record_device("device-alpha-0001", today=day_minus_12)
        self.store.record_device("device-alpha-0001", today=today)
        # Device B: active only today -> new
        self.store.record_device("device-beta-0002", today=today)
        # Device C: active only on day -12 (outside 7d) -> only in 30d as new
        self.store.record_device("device-gamma-0003", today=day_minus_12)

        # Host H1: hosts on day -2 and today -> repeat host in 7d and 30d
        self.store.record_insight_room_start(
            host_id="host-repeat-0001",
            now_utc=datetime(day_minus_2.year, day_minus_2.month, day_minus_2.day, 20, 0, tzinfo=timezone.utc),
        )
        self.store.record_insight_room_start(
            host_id="host-repeat-0001",
            now_utc=datetime(today.year, today.month, today.day, 21, 0, tzinfo=timezone.utc),
        )
        # Host H2: hosts twice on the same day only -> NOT a repeat host
        self.store.record_insight_room_start(
            host_id="host-single-0002",
            now_utc=datetime(today.year, today.month, today.day, 21, 30, tzinfo=timezone.utc),
        )
        self.store.record_insight_room_start(
            host_id="host-single-0002",
            now_utc=datetime(today.year, today.month, today.day, 22, 0, tzinfo=timezone.utc),
        )

        ins = self.store.get_insights_analytics(days=30, today=today)
        r7 = ins["last7d"]["retention"]
        r30 = ins["last30d"]["retention"]

        self.assertEqual(r7["uniqueDevices"], 2)
        self.assertEqual(r7["returningDevices"], 1)
        self.assertEqual(r7["newDevices"], 1)
        self.assertEqual(r7["returningDevicePct"], 50.0)

        self.assertEqual(r30["uniqueDevices"], 3)
        self.assertEqual(r30["returningDevices"], 1)
        self.assertEqual(r30["returningDevicePct"], 33.3)

        self.assertEqual(r7["uniqueHosts"], 2)
        self.assertEqual(r7["repeatHosts"], 1)
        self.assertEqual(r7["repeatHostPct"], 50.0)

        # Peak play hours: today (2026-12-27 is Sunday, weekday=6) hour 21 has 2 rooms
        peak = ins["last7d"]["peakPlayHours"]
        self.assertEqual(peak["totalRooms"], 4)
        self.assertEqual(peak["peak"], {"day": "Sun", "dayIndex": 6, "hour": 21, "count": 2})

    def test_zero_denominators_and_retention_window_pruning(self):
        today = date(2026, 12, 27)
        empty = self.store.get_insights_analytics(days=30, today=today)["last30d"]
        self.assertIsNone(empty["retention"]["returningDevicePct"])
        self.assertIsNone(empty["retention"]["repeatHostPct"])
        self.assertIsNone(empty["sse"]["reconnectRatePerRoom"])
        self.assertIsNone(empty["dailyChallenge"]["completionRatePct"])
        self.assertIsNone(empty["peakPlayHours"]["peak"])

        # Write a record older than STATS_RETENTION_DAYS, then write today -> old day pruned
        old_day = today - timedelta(days=STATS_RETENTION_DAYS + 5)
        self.store.record_insight_visit(landing_path="/daily", device_id="device-old-1234", today=old_day)
        self.store.record_insight_visit(landing_path="/", device_id="device-new-1234", today=today)
        daily_insights = self.store.data["growthAnalytics"]["dailyInsights"]
        self.assertNotIn(old_day.isoformat(), daily_insights)
        self.assertIn(today.isoformat(), daily_insights)


class TestInsightsEndpointsAndPrivacy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store_path = Path(self._tmp.name) / "arcade.json"
        self.test_store = ArcadeStore(self.store_path)
        self._orig_store = app_mod.store
        self._orig_invite = app_mod.ADMIN_INVITE_CODE
        self._orig_google_id = app_mod.GOOGLE_CLIENT_ID
        self._orig_limiter = app_mod.rate_limiter
        app_mod.store = self.test_store
        app_mod.rate_limiter = type(self._orig_limiter)()
        app_mod.ADMIN_INVITE_CODE = "CHAI-INSIGHTS-192"
        app_mod.GOOGLE_CLIENT_ID = ""
        with app_mod.state_lock:
            app_mod.sse_seen_clients.clear()

    def tearDown(self):
        app_mod.store = self._orig_store
        app_mod.rate_limiter = self._orig_limiter
        app_mod.ADMIN_INVITE_CODE = self._orig_invite
        app_mod.GOOGLE_CLIENT_ID = self._orig_google_id

    def _invoke(self, method: str, path: str, body=None, headers=None, client_ip: str = "127.0.0.1"):
        h = app_mod.GreatMindsHandler.__new__(app_mod.GreatMindsHandler)
        h.path = path
        h.headers = {
            "Host": "localhost:3000",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/123.0.0.0",
        }
        if headers:
            h.headers.update(headers)
        h.client_address = (client_ip, 54321)
        h._status = None
        h._resp_headers = {}
        h.wfile = io.BytesIO()
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            h.headers["Content-Length"] = str(len(raw))
            h.rfile = io.BytesIO(raw)
        else:
            h.rfile = io.BytesIO(b"")
        h.send_response = lambda code: setattr(h, "_status", code)
        h.send_header = lambda k, v: h._resp_headers.__setitem__(k, v)
        h.end_headers = lambda: None
        if method == "GET":
            h.do_GET()
        else:
            h.do_POST()
        return h._status, h.wfile.getvalue().decode("utf-8"), h._resp_headers

    def test_admin_auth_required_for_overview_insights(self):
        st, _, _ = self._invoke("GET", "/api/analytics/overview?days=30")
        self.assertEqual(st, 401)

        st_l, raw_l, _ = self._invoke("POST", "/api/analytics/login", body={"code": "CHAI-INSIGHTS-192"})
        self.assertEqual(st_l, 200)
        token = json.loads(raw_l)["token"]

        st_o, raw_o, _ = self._invoke(
            "GET",
            "/api/analytics/overview?days=30",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(st_o, 200)
        payload = json.loads(raw_o)
        self.assertIn("insights", payload)
        self.assertIn("last7d", payload["insights"])
        self.assertIn("last30d", payload["insights"])

    def test_end_to_end_tracking_bot_exclusion_and_zero_pii_persistence(self):
        secret_ua_canary = "UniqueSecretBrowserToken999"
        secret_ip = "203.0.113.77"
        secret_client = "client-secret-uuid-999"
        secret_query = "secretToken=abc123&email=player@example.com"

        # 1. Bot & automated visits/events/rooms must be completely excluded
        self._invoke(
            "POST",
            "/api/track",
            body={"event": "visit", "visitorId": "bot-device-12345", "landingPath": "/daily", "language": "en-US", "timeZone": "America/New_York"},
            headers={"User-Agent": "Googlebot/2.1 (+http://www.google.com/bot.html)"},
        )
        self._invoke(
            "POST",
            "/api/track",
            body={"event": "daily_start"},
            headers={"User-Agent": "HeadlessChrome/123.0"},
        )
        self._invoke(
            "POST",
            "/api/track",
            body={"event": "visit", "visitorId": "auto-device-12345", "landingPath": "/"},
            headers={"X-Chai-Automation": "1"},
        )
        st_tr, raw_tr, _ = self._invoke(
            "POST",
            "/api/action",
            body={"type": "create_room", "clientId": "test-host-12345", "gameId": "great-minds", "testRoom": True, "fromDaily": True},
            headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)"},
        )
        self.assertEqual(st_tr, 200)
        test_code = json.loads(raw_tr)["code"]
        self.addCleanup(app_mod.rooms.pop, test_code, None)

        # Join the test room -> also excluded
        self._invoke(
            "POST",
            "/api/action",
            body={"type": "join_room", "code": test_code, "clientId": "test-player-12345", "name": "Tester"},
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8)"},
        )

        # Verify everything above produced ZERO insights counters
        empty_ins = self.test_store.get_insights_analytics(days=30)["last30d"]
        self.assertEqual(empty_ins["deviceMix"]["totalEvents"], 0)
        self.assertEqual(empty_ins["landingPaths"]["totalVisits"], 0)
        self.assertEqual(empty_ins["dailyChallenge"]["started"], 0)
        self.assertEqual(empty_ins["dailyChallenge"]["toMultiplayer"], 0)
        self.assertEqual(empty_ins["peakPlayHours"]["totalRooms"], 0)

        # 2. Real human visit with canary strings in UA, IP, clientId, query string, timezone
        st_v, _, _ = self._invoke(
            "POST",
            "/api/track",
            body={
                "event": "visit",
                "visitorId": secret_client,
                "landingPath": f"/game/starshot?{secret_query}",
                "language": "en-US",
                "timeZone": "America/Los_Angeles",
            },
            headers={
                "User-Agent": f"Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) {secret_ua_canary}",
                "X-Forwarded-For": secret_ip,
            },
            client_ip=secret_ip,
        )
        self.assertEqual(st_v, 200)

        # Daily Challenge funnel: start -> complete -> multiplayer room
        self.assertEqual(self._invoke("POST", "/api/track", body={"event": "daily_start"})[0], 200)
        self.assertEqual(self._invoke("POST", "/api/track", body={"event": "daily_complete"})[0], 200)

        st_cr, raw_cr, _ = self._invoke(
            "POST",
            "/api/action",
            body={
                "type": "create_room",
                "clientId": secret_client,
                "gameId": "starshot",
                "viewMode": "tv",
                "fromDaily": True,
                "language": "en-US",
                "timeZone": "America/Los_Angeles",
            },
            headers={
                "User-Agent": f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) {secret_ua_canary}",
                "X-Forwarded-For": secret_ip,
            },
            client_ip=secret_ip,
        )
        self.assertEqual(st_cr, 200)
        real_code = json.loads(raw_cr)["code"]
        self.addCleanup(app_mod.rooms.pop, real_code, None)

        # Android player joins & TV display joins
        self._invoke(
            "POST",
            "/api/action",
            body={"type": "join_room", "code": real_code, "clientId": "android-player-0001", "name": "Asha"},
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) Chrome/123.0"},
        )
        self._invoke(
            "POST",
            "/api/action",
            body={"type": "join_room", "code": real_code, "clientId": "tv-screen-0001", "asDisplay": True},
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
        )

        # Login as admin and inspect overview payload + raw arcade.json on disk
        _, login_raw, _ = self._invoke("POST", "/api/analytics/login", body={"code": "CHAI-INSIGHTS-192"})
        token = json.loads(login_raw)["token"]
        st_ov, raw_ov, _ = self._invoke(
            "GET",
            "/api/analytics/overview?days=30",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(st_ov, 200)
        overview = json.loads(raw_ov)
        ins30 = overview["insights"]["last30d"]

        dev_by_key = {b["key"]: b for b in ins30["deviceMix"]["buckets"]}
        self.assertEqual(dev_by_key["ios"]["visits"], 1)
        self.assertEqual(dev_by_key["android"]["joins"], 1)
        self.assertEqual(dev_by_key["tv"]["joins"], 2)  # host TV create_room + asDisplay join_room

        self.assertEqual(ins30["landingPaths"]["rows"], [{"path": "/game/starshot", "visits": 1, "sharePct": 100.0}])
        self.assertEqual(ins30["dailyChallenge"]["started"], 1)
        self.assertEqual(ins30["dailyChallenge"]["completed"], 1)
        self.assertEqual(ins30["dailyChallenge"]["toMultiplayer"], 1)
        self.assertEqual(ins30["dailyChallenge"]["completionRatePct"], 100.0)
        self.assertEqual(ins30["peakPlayHours"]["totalRooms"], 1)

        # Verify ZERO PII, raw UA, IP, room code, query string, or raw timezone in arcade.json & insights API payload
        disk_text = self.store_path.read_text(encoding="utf-8")
        insights_json = json.dumps(overview["insights"])
        for forbidden in (
            secret_ua_canary,
            secret_ip,
            secret_client,
            secret_query,
            "player@example.com",
            "America/Los_Angeles",
            real_code,
            test_code,
        ):
            self.assertNotIn(forbidden, disk_text, f"Found forbidden value {forbidden!r} in arcade.json")
            self.assertNotIn(forbidden, insights_json, f"Found forbidden value {forbidden!r} in insights API")

    def test_sse_reconnect_rate_and_test_room_exclusion(self):
        server = app_mod.ArcadeHTTPServer(("127.0.0.1", 0), app_mod.GreatMindsHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def open_and_read_first_sse(url: str, headers=None):
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)", **(headers or {})},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                line = resp.readline().decode("utf-8")
                self.assertTrue(line.startswith("data: "))

        # Real room
        _, cr = app_mod.handle_action({"type": "create_room", "clientId": "sse-host-0001", "gameId": "great-minds"})
        code = cr["code"]
        self.addCleanup(app_mod.rooms.pop, code, None)

        # Test room (must be excluded)
        _, tr = app_mod.handle_action({"type": "create_room", "clientId": "sse-test-0001", "gameId": "great-minds", "testRoom": True})
        tcode = tr["code"]
        self.addCleanup(app_mod.rooms.pop, tcode, None)

        # 1. Initial SSE connect -> 1 active room, 0 reconnects
        open_and_read_first_sse(f"{base}/api/events?room={code}&clientId=sse-host-0001")
        # 2. Reconnect by same client -> 1 active room, 1 reconnect
        open_and_read_first_sse(f"{base}/api/events?room={code}&clientId=sse-host-0001")
        # 3. Graceful Blue/Green handoff -> NOT counted as a drop reconnect
        open_and_read_first_sse(f"{base}/api/events?room={code}&clientId=sse-host-0001&handoff=1")
        # 4. Explicit reconnect hint by another client -> 2nd reconnect
        open_and_read_first_sse(f"{base}/api/events?room={code}&clientId=sse-player-0002&reconnect=1")
        # 5. Bot & test room SSE -> excluded
        open_and_read_first_sse(f"{base}/api/events?room={tcode}&clientId=sse-test-0001")
        open_and_read_first_sse(f"{base}/api/events?room={tcode}&clientId=sse-test-0001")
        open_and_read_first_sse(
            f"{base}/api/events?room={code}&clientId=sse-bot-0003&reconnect=1",
            headers={"User-Agent": "ChillingWithChai-GameplayValidator/1.0"},
        )

        sse = self.test_store.get_insights_analytics(days=30)["last30d"]["sse"]
        self.assertEqual(sse["rooms"], 1)
        self.assertEqual(sse["reconnects"], 2)
        self.assertEqual(sse["reconnectRatePerRoom"], 2.0)


class TestInsightsFrontendRendering(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_admin_ui_renders_insights_range_toggle_and_zero_denominators(self):
        admin_js = PUBLIC / "admin.js"
        admin_css = PUBLIC / "admin.css"
        css_text = admin_css.read_text(encoding="utf-8")

        # Verify dark mode and accessible touch/focus CSS rules exist
        self.assertIn('html[data-theme="dark"] .admin-heat-cell.is-lvl-4', css_text)
        self.assertIn(".admin-insights-section .admin-seg-btn:focus-visible", css_text)
        self.assertIn("min-height: 44px;", css_text)

        harness = r"""
            const assert = require("node:assert/strict");
            const fs = require("node:fs");
            const vm = require("node:vm");
            const source = fs.readFileSync(process.argv[1], "utf8");
            const flush = () => new Promise(setImmediate);

            const makeWindow = (retPct, repPct, sseRate, dcPct, peakCount, iosTotal) => ({
              retention: {
                uniqueDevices: retPct === null ? 0 : 10,
                returningDevices: retPct === null ? 0 : 4,
                newDevices: retPct === null ? 0 : 6,
                returningDevicePct: retPct,
                uniqueHosts: repPct === null ? 0 : 5,
                repeatHosts: repPct === null ? 0 : 2,
                repeatHostPct: repPct,
              },
              sse: {
                rooms: sseRate === null ? 0 : 4,
                reconnects: sseRate === null ? 0 : 3,
                reconnectRatePerRoom: sseRate,
              },
              dailyChallenge: {
                started: dcPct === null ? 0 : 10,
                completed: dcPct === null ? 0 : 7,
                toMultiplayer: dcPct === null ? 0 : 3,
                completionRatePct: dcPct,
                toMultiplayerFromStartedPct: dcPct === null ? null : 30.0,
                toMultiplayerFromCompletedPct: dcPct === null ? null : 42.9,
              },
              deviceMix: {
                totalEvents: iosTotal,
                buckets: [
                  { key: "ios", label: "iOS", visits: iosTotal, joins: 0, total: iosTotal, sharePct: iosTotal ? 100.0 : null },
                  { key: "android", label: "Android", visits: 0, joins: 0, total: 0, sharePct: iosTotal ? 0.0 : null },
                  { key: "desktop", label: "Desktop", visits: 0, joins: 0, total: 0, sharePct: iosTotal ? 0.0 : null },
                  { key: "tv", label: "TV / Host Display", visits: 0, joins: 0, total: 0, sharePct: iosTotal ? 0.0 : null },
                ],
              },
              landingPaths: {
                totalVisits: iosTotal,
                rows: iosTotal ? [{ path: "/daily", visits: iosTotal, sharePct: 100.0 }] : [],
              },
              languages: { totalEvents: iosTotal, minCohortUniqueDevices: 5, buckets: iosTotal ? [{ key: "en-IN", label: "en-IN", count: iosTotal, uniqueDevices: 5, sharePct: 100.0 }] : [] },
              timeZoneRegions: { totalEvents: iosTotal, minCohortUniqueDevices: 5, buckets: iosTotal ? [{ key: "North America", label: "North America", count: iosTotal, uniqueDevices: 5, sharePct: 100.0 }] : [] },
              peakPlayHours: {
                timezone: "UTC",
                totalRooms: peakCount,
                maxCount: peakCount,
                peak: peakCount ? { day: "Sat", dayIndex: 5, hour: 20, count: peakCount } : null,
                days: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((day, idx) => ({
                  day,
                  dayIndex: idx,
                  hours: Array.from({ length: 24 }, (_, h) => (idx === 5 && h === 20 ? peakCount : 0)),
                  total: idx === 5 ? peakCount : 0,
                })),
              },
            });

            const overviewPayload = {
              generatedAt: Date.now(),
              health: { activeRooms: 0, activeSse: 0 },
              summary: { today: {}, last7d: {}, last30d: {} },
              limits: {},
              liveRooms: [],
              games: [],
              timeline: [],
              growth: { today: {}, last7d: {}, last30d: {}, rates7d: {}, rates30d: {} },
              insights: {
                minCohortUniqueDevices: 5,
                last7d: makeWindow(null, null, null, null, 0, 0),
                last30d: makeWindow(40.0, 40.0, 0.75, 70.0, 6, 12),
              },
              feedback: { recent: [] },
              deployment: {},
            };

            const container = {};
            const rangeButtons = [];
            const context = vm.createContext({
              window: { location: { pathname: "/admin", hash: "", search: "" } },
              document: {
                getElementById: (id) => (id === "admin-analytics-root" ? container : null),
                querySelectorAll: (sel) => {
                  if (sel === "[data-insights-range]") {
                    rangeButtons.length = 0;
                    for (const val of ["7", "30"]) {
                      const btn = { dataset: { insightsRange: val }, addEventListener: (_, fn) => { btn.click = fn; } };
                      rangeButtons.push(btn);
                    }
                    return rangeButtons;
                  }
                  return [];
                },
              },
              URLSearchParams,
              setInterval: () => 1,
              clearInterval: () => {},
              fetch: async (url) => ({
                ok: true,
                status: 200,
                json: async () => (url === "/api/analytics/config" ? { authenticated: true } : overviewPayload),
              }),
            });
            vm.runInContext(source, context);
            const admin = context.window.ChaiAdmin;
            admin.setActiveTab("analytics", { silent: true });
            admin.mountFullView();
            (async () => {
              await flush();
              await flush();
              const html30 = container.innerHTML;
              // Placement: directly below Game Performance and above Recent Player Feedback
              const idxGame = html30.indexOf("Game Performance");
              const idxInsights = html30.indexOf("Audience, Retention &amp; Connection Insights");
              const idxFeedback = html30.indexOf("Recent Player Feedback");
              assert.ok(idxGame > 0 && idxInsights > idxGame && idxFeedback > idxInsights, "Section placement mismatch");
              // Default 30d active
              assert.ok(html30.includes('data-insights-range="30" aria-pressed="true"'));
              assert.ok(html30.includes('data-insights-range="7" aria-pressed="false"'));
              assert.ok(html30.includes("40.0%"));
              assert.ok(html30.includes("0.75"));
              assert.ok(html30.includes("70.0%"));
              assert.ok(html30.includes("TV / Host Display"));
              assert.ok(html30.includes("Buckets with fewer than 5 unique devices are rolled into Other."));
              assert.ok(html30.includes("Peak window: Sat 20:00 UTC (6 rooms)"));
              assert.ok(!html30.includes("NaN") && !html30.includes("Infinity"));

              // Toggle to 7d (all zero denominators -> must render em-dash, never NaN/Infinity)
              rangeButtons[0].click();
              const html7 = container.innerHTML;
              const insights7 = html7.slice(html7.indexOf("admin-insights-section"));
              assert.ok(insights7.includes('data-insights-range="7" aria-pressed="true"'));
              assert.ok(insights7.includes('data-insights-range="30" aria-pressed="false"'));
              assert.ok(insights7.includes(">—<"));
              assert.ok(!insights7.includes("NaN") && !insights7.includes("Infinity"));
              assert.ok(!insights7.includes("— / room"));
            })().catch((e) => { console.error(e); process.exit(1); });
        """
        out = subprocess.run(["node", "-e", harness, str(admin_js)], capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
