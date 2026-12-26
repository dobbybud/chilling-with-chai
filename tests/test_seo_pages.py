"""Unit and handler tests for server-rendered SEO game & occasion landing pages (Issue #28)."""

import io
import json
import re
import unittest
import xml.etree.ElementTree as ET

import server.app as app_mod
from server.seo_pages import (
    GAME_LANDING_PAGES,
    OCCASION_PAGES,
    list_seo_sitemap_paths,
    render_game_landing_page,
    render_occasion_landing_page,
    render_seo_landing_page,
)


REQUIRED_GAME_SLUGS = [
    "great-minds",
    "english-codenames",
    "telugu-codenames",
    "shooting-stars",
    "melody-maestro",
    "trivia-showdown",
    "flag-quest",
    "quick-bluff",
]

REQUIRED_OCCASION_PATHS = [
    "/holiday-party-games",
    "/family-game-night",
    "/indian-family-party-games",
]


class TestSeoLandingPages(unittest.TestCase):
    def _get(self, path: str, headers=None):
        h = app_mod.GreatMindsHandler.__new__(app_mod.GreatMindsHandler)
        h.path = path
        h.headers = {"Host": "chillinwithchai.fun", "User-Agent": "Googlebot/2.1"}
        if headers:
            h.headers.update(headers)
        h.client_address = ("127.0.0.1", 12345)
        h._status = None
        h._resp_headers = {}
        h.wfile = io.BytesIO()
        h.rfile = io.BytesIO(b"")
        h.send_response = lambda code: setattr(h, "_status", code)
        h.send_header = lambda k, v: h._resp_headers.__setitem__(k, v)
        h.end_headers = lambda: None
        h.send_error = lambda code, msg="": setattr(h, "_status", code)
        h.do_GET()
        return h._status, h._resp_headers, h.wfile.getvalue()

    def test_all_required_game_landing_pages_render_full_seo_html(self):
        for slug in REQUIRED_GAME_SLUGS:
            with self.subTest(slug=slug):
                status, headers, raw = self._get(f"/games/{slug}")
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Type"), "text/html; charset=utf-8")
                text = raw.decode("utf-8")

                # Semantic H1, rules, FAQ, CTA, canonical, meta tags
                self.assertIn("<main>", text)
                self.assertIn("<h1>", text)
                self.assertIn("How to Play &amp; Rules", text)
                self.assertIn("Frequently Asked Questions", text)
                self.assertIn("Start Free Room Now", text)
                self.assertIn(f'rel="canonical" href="https://chillinwithchai.fun/games/{slug}"', text)
                self.assertIn('name="description"', text)
                self.assertIn('property="og:title"', text)
                self.assertIn('property="og:description"', text)
                self.assertIn('name="twitter:card" content="summary_large_image"', text)
                self.assertNotIn('name="robots" content="noindex', text)

                # Dark mode CSS support
                self.assertIn('html[data-theme="dark"]', text)

                # Valid JSON-LD with FAQPage + VideoGame
                m = re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
                self.assertIsNotNone(m)
                ld = json.loads(m.group(1))
                types = {node.get("@type") for node in ld.get("@graph", [])}
                self.assertIn("FAQPage", types)
                self.assertIn("VideoGame", types)

                # Footer cross-links occasion hubs
                for occ_path in REQUIRED_OCCASION_PATHS:
                    self.assertIn(f'href="{occ_path}"', text)

                # Game ID wired to CTA button
                gid = GAME_LANDING_PAGES[slug]["gameId"]
                self.assertIn(f'data-start-game="{gid}"', text)

    def test_game_slug_aliases_resolve_to_canonical_url(self):
        for alias, canonical in (("starshot", "shooting-stars"), ("melody-movie-maestro", "melody-maestro")):
            status, _headers, raw = self._get(f"/games/{alias}")
            self.assertEqual(status, 200)
            text = raw.decode("utf-8")
            self.assertIn(f'rel="canonical" href="https://chillinwithchai.fun/games/{canonical}"', text)

    def test_all_occasion_hub_pages_render_full_seo_html(self):
        for path in REQUIRED_OCCASION_PATHS:
            with self.subTest(path=path):
                status, headers, raw = self._get(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Type"), "text/html; charset=utf-8")
                text = raw.decode("utf-8")

                self.assertIn("<main>", text)
                self.assertIn("<h1>", text)
                self.assertIn("Start Free Room Now", text)
                self.assertIn(f'rel="canonical" href="https://chillinwithchai.fun{path}"', text)
                self.assertIn('html[data-theme="dark"]', text)
                self.assertNotIn('name="robots" content="noindex', text)

                m = re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
                self.assertIsNotNone(m)
                ld = json.loads(m.group(1))
                types = {node.get("@type") for node in ld.get("@graph", [])}
                self.assertIn("FAQPage", types)
                self.assertIn("CollectionPage", types)

    def test_unknown_game_slug_returns_404(self):
        status, _headers, _raw = self._get("/games/does-not-exist")
        self.assertEqual(status, 404)

    def test_xss_safety_in_unknown_slug_and_json_ld(self):
        status, _headers, _raw = self._get('/games/%3Cscript%3Ealert(1)%3C/script%3E')
        self.assertEqual(status, 404)

        self.assertIsNone(render_game_landing_page("<script>alert(1)</script>"))
        self.assertIsNone(render_occasion_landing_page("holiday-party-games<script>"))
        self.assertIsNone(render_seo_landing_page("/games/bad/nested"))

    def test_sitemap_includes_all_seo_landing_pages(self):
        status, _headers, raw = self._get("/sitemap.xml")
        self.assertEqual(status, 200)
        root = ET.fromstring(raw.decode("utf-8"))
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = {el.text for el in root.findall("sm:url/sm:loc", ns)}

        for slug in REQUIRED_GAME_SLUGS:
            self.assertIn(f"https://chillinwithchai.fun/games/{slug}", locs)
        for path in REQUIRED_OCCASION_PATHS:
            self.assertIn(f"https://chillinwithchai.fun{path}", locs)
        for path, _cf, _pr in list_seo_sitemap_paths():
            self.assertIn(f"https://chillinwithchai.fun{path}", locs)


if __name__ == "__main__":
    unittest.main()
