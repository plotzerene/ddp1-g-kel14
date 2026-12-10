"""Tes pre-landing bioskop SVG 2.5D di GET / dan pemisahannya dari katalog di /home."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from app import create_app

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app/static"
TEMPLATE = ROOT / "app/templates/welcome/cinema_landing.html"
REGIONS = ("betawi", "batak", "dayak", "toraja", "maluku", "papua", "bali")


class CinemaLandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(cls._tmp.name, "cinema_landing.db"),
        })

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.client = self.app.test_client()

    def get_text(self, path: str, client=None) -> str:
        response = (client or self.client).get(path)
        try:
            self.assertEqual(response.status_code, 200, path)
            return response.get_data(as_text=True)
        finally:
            response.close()

    def login(self):
        self.client.post(
            "/auth/register",
            json={"email": "penguji@example.com", "password": "password123", "full_name": "Penguji"},
        )
        resp = self.client.post("/auth/login", json={"email": "penguji@example.com", "password": "password123"})
        self.assertEqual(resp.status_code, 200)

    def test_root_serves_cinema_landing_with_auth_contract_intact(self):
        html = self.get_text("/")
        for token in (
            'id="cinema-landing"',
            'id="cinema-stage"',
            'id="cinema-crowd"',
            'class="cinema-wordmark"',
            "css/cinema_landing.css",
            "js/cinema_landing.js",
            'id="auth-modal"',
            'data-auth-open="login"',
            'data-auth-open="register"',
            'data-auth-open="forgot"',
            "liquid-glass-switch",
            'id="catalog-search"',
            'id="city-selector"',
            "Masuk sebagai tamu",
            'class="cinema-hero__light"',
            'class="cinema-hero__ambient"',
        ):
            self.assertIn(token, html)
        self.assertIn('body class="cinema-landing" data-step="cinema-landing"', html)
        self.assertIn('data-authenticated="0"', html)
        guest_link = re.search(r'<a class="cinema-guest-link" href="([^"]+)"', html)
        self.assertEqual(guest_link.group(1), "/home")
        cta = html.split('data-cinema-cta="guest"', 1)[1].split("</div>", 1)[0]
        self.assertIn('data-auth-open="login">Masuk<', cta)
        self.assertIn('data-auth-open="register">Daftar<', cta)
        self.assertNotIn('<footer class="site-footer', html)
        self.assertNotIn("poster-card", html)

    def test_no_threejs_on_landing(self):
        html = self.get_text("/")
        js = (STATIC / "js/cinema_landing.js").read_text(encoding="utf-8")
        self.assertNotIn("three", html.lower())
        self.assertNotIn("importmap", html)
        self.assertNotIn("<canvas", html)
        for token in ("three", "THREE", "WebGL", "webgl", "GLTFLoader", ".glb"):
            self.assertNotIn(token, js)

    def test_audience_is_fourteen_svg_characters_all_in_traditional_dress(self):
        html = self.get_text("/")
        people = re.findall(r'<g class="aud" data-region="(\w+)" data-gender="(\w)"', html)
        self.assertEqual(len(people), 14)
        self.assertEqual(sorted(set(people)), sorted((r, g) for r in REGIONS for g in ("m", "f")))
        for layer in ("back-layer", "torso", "head-base", "face-features", "eye-pupils", "front-headgear"):
            self.assertEqual(html.count(f'class="{layer}"'), 14, layer)
        self.assertEqual(html.count('class="cinema-row cinema-row--'), 3)

    def test_pairs_never_sit_side_by_side(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        for row in ("back_row", "mid_row", "front_row"):
            block = source.split("{% set " + row + " = [", 1)[1].split("] %}", 1)[0]
            regions = re.findall(r'"r": "(\w+)"', block)
            for left, right in zip(regions, regions[1:]):
                self.assertNotEqual(left, right, row)

    def test_home_keeps_catalog_and_landing_index_points_to_home(self):
        html = self.get_text("/home")
        self.assertIn('id="catalog-section"', html)
        self.assertIn("poster-card", html)
        self.assertNotIn('id="cinema-stage"', html)
        with self.app.test_request_context():
            from flask import url_for
            self.assertEqual(url_for("landing.index"), "/home")
            self.assertEqual(url_for("welcome.index"), "/")
        # Logout biasa (bukan JSON) milik auth mendarat di katalog, bukan di pre-landing.
        resp = self.client.get("/auth/logout")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith("/home"))

    def test_guest_gets_200_also_with_preview(self):
        self.get_text("/")
        self.get_text("/?preview=1")

    def test_authenticated_root_redirects_to_home(self):
        self.login()
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith("/home"))
        resp = self.client.get("/?preview=0")
        self.assertEqual(resp.status_code, 302)

    def test_preview_shows_single_catalog_cta_and_keeps_guest_block_for_logout(self):
        self.login()
        html = self.get_text("/?preview=1")
        self.assertIn('data-authenticated="1"', html)
        member = html.split('data-cinema-cta="member"', 1)[1].split("</div>", 1)[0]
        self.assertIn('href="/home"', member)
        self.assertIn("Masuk ke Katalog", member)
        self.assertNotIn("Profil Saya", html.split('id="cinema-landing"', 1)[1])
        # Blok tamu tetap dirender supaya Logout di halaman ini langsung memunculkannya.
        self.assertIn('data-cinema-cta="guest"', html)
        self.assertIn("data-cinema-guest", html)

    def test_script_contract_register_flow_and_motion_guardrails(self):
        js = (STATIC / "js/cinema_landing.js").read_text(encoding="utf-8")
        for token in (
            '"/auth/register"',
            '"/auth/logout"',
            "openLogin",
            "stopImmediatePropagation",
            "auth-login-email",
            "prefers-reduced-motion",
            "requestAnimationFrame",
            ".eye-pupils",
            ".back-layer",
            ".front-headgear",
            "rotate(",
            "pageshow",
        ):
            self.assertIn(token, js)
        self.assertNotIn("console.log", js)
        self.assertNotIn("__dbg", js)

    def test_stylesheet_scoped_theme_aware_and_light_rules(self):
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        self.assertIn("body.cinema-landing .nav-search-wrap", css)
        self.assertIn("body.cinema-landing .nav-location-wrap", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("100svh", css)
        # CTA tamu/member reaktif terhadap body[data-authenticated] yang diubah auth_modal.js.
        self.assertIn('body[data-authenticated="1"] .cinema-auth--guest', css)
        self.assertIn('body:not([data-authenticated="1"]) .cinema-auth--member', css)
        # Desktop: glow kursor saja; layar sentuh: ambient dari atas.
        self.assertIn("@media (hover: hover) and (pointer: fine)", css)
        self.assertIn("@media (hover: none), (pointer: coarse)", css)
        self.assertNotIn("conic-gradient", css)

    def test_seats_and_rows_are_fully_opaque_back_to_front(self):
        html = self.get_text("/")
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        crowd = html.split('id="cinema-crowd"', 1)[1].split("</svg>", 1)[0]
        seat = crowd.split('<g id="seat">', 1)[1].split("</g>", 1)[0]
        self.assertNotIn("opacity", seat)
        rows = re.findall(r'class="cinema-row cinema-row--(\w+)"', crowd)
        self.assertEqual(rows, ["back", "mid", "front"])
        self.assertIsNone(re.search(r"\.cinema-row[^{]*\{[^}]*opacity", css))
        self.assertIn("filter: url(#fx-dim-back)", css)

    def test_mobile_reflows_same_fourteen_into_four_tight_solid_rows(self):
        js = (STATIC / "js/cinema_landing.js").read_text(encoding="utf-8")
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        html = self.get_text("/")
        spec = js.split("const MOBILE_ROWS = [", 1)[1].split("];", 1)[0]
        rows = re.findall(r'\["(\w+)", ([\d.]+), \[([^\]]*)\]\]', spec)
        self.assertEqual([tier for tier, _, _ in rows], ["far", "back", "mid", "front"])
        scales = [float(k) for _, k, _ in rows]
        self.assertEqual(scales, sorted(scales))
        seated = [re.findall(r'"(\w+)-(\w)"', who) for _, _, who in rows]
        self.assertEqual([len(r) for r in seated], [4, 3, 4, 3])
        everyone = [p for r in seated for p in r]
        self.assertEqual(sorted(everyone), sorted((r, g) for r in REGIONS for g in ("m", "f")))
        for row in seated:
            for (left, _), (right, _) in zip(row, row[1:]):
                self.assertNotEqual(left, right)
        # Jarak antarbaris tetap di mobile (tanpa rake mengikuti tinggi layar) dan kursi bersentuhan.
        mobile = js.split("function layoutMobile(", 1)[1].split("\n  }\n", 1)[0]
        self.assertNotIn("rake", mobile)
        self.assertIn("seat-riser", js)
        self.assertIn("seat-arm", js)
        pitch = float(re.search(r"const M_PITCH = ([\d.]+)", js).group(1))
        seat = float(re.search(r"const M_SEAT = ([\d.]+)", js).group(1))
        self.assertGreaterEqual(256 * seat, pitch)
        # Baris terjauh: palet hex solid + filter RGB (alpha tetap 1).
        self.assertIn("filter: url(#fx-dim-far)", css)
        self.assertIn('id="fx-dim-far"', html)
        self.assertNotIn("feFuncA", html)

    def test_root_is_always_dark_cinema_without_touching_saved_theme(self):
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        js = (STATIC / "js/cinema_landing.js").read_text(encoding="utf-8")
        html = self.get_text("/")
        # Token yang ditimpa tema terang dikembalikan ke nilai gelap, khusus halaman /.
        lock = css.split('html[data-theme="light"]:has(> body.cinema-landing) {', 1)[1].split("}", 1)[0]
        for decl in ("color-scheme: dark", "--color-background: #0B0F17", "--color-foreground: #F8FAFC", "--glass-2-bg: rgba(15, 23, 42, 0.68)"):
            self.assertIn(decl, lock)
        body = css.split('html[data-theme="light"] body.cinema-landing {', 1)[1].split("}", 1)[0]
        for decl in ("--lg-fill: rgba(15, 23, 42, 0.65)", "background: var(--color-background)"):
            self.assertIn(decl, body)
        # Tidak ada lagi gaya terang untuk elemen bioskop; setiap aturan tema terang di sini dibatasi ke halaman /.
        self.assertIsNone(re.search(r'html\[data-theme="light"\] \.cinema-', css))
        for selector in re.findall(r'(html\[data-theme="light"\][^{,]*)[{,]', css):
            self.assertIn("cinema-landing", selector)
        # Tombol tema hanya disembunyikan lewat CSS: tetap ada di DOM.
        self.assertIn("body.cinema-landing .site-header .theme-toggle {\n  display: none;", css)
        self.assertIn('id="theme-toggle"', html)
        # Pilihan tema pengunjung tidak pernah ditulis dari halaman ini.
        for token in ("localStorage", "data-theme", "dataset.theme", "titiket-theme"):
            self.assertNotIn(token, js)
        self.assertIn('content="#0B0F17"', html)
        # Filter SVG terang sudah tidak terpakai; bilah browser HP dikunci gelap di JS.
        self.assertIsNone(re.search(r"fx-dim-[\w-]+-light", html))
        for token in ('meta[name="theme-color"]', "#0B0F17", "titiket:themechange"):
            self.assertIn(token, js)

    def test_mobile_hero_sits_centered_between_header_and_crowns(self):
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        js = (STATIC / "js/cinema_landing.js").read_text(encoding="utf-8")
        mobile = css.split("@media (max-width: 767px) {", 1)[1].split("\n}\n", 1)[0]
        for decl in ("position: absolute", "height: var(--hero-space", "justify-content: safe center", "inset: var(--hero-top"):
            self.assertIn(decl, mobile)
        for token in ('"--hero-top"', '"--hero-space"', "M_AIR_BOTTOM", "heroContentHeight"):
            self.assertIn(token, js)
        air = int(re.search(r"const M_AIR_BOTTOM = (\d+)", js).group(1))
        self.assertGreaterEqual(air, 32)
        self.assertLessEqual(air, 48)
        # Desktop memakai alur lama; variabel mobile dilepas di sana.
        self.assertIn('hero.style.removeProperty("--hero-space")', js)

    def test_hero_wordmark_mirrors_header_brand_logo(self):
        tokens = (STATIC / "css/tokens.css").read_text(encoding="utf-8")
        css = (STATIC / "css/cinema_landing.css").read_text(encoding="utf-8")
        header = tokens.split(".brand-logo {", 1)[1].split("}", 1)[0]
        header_dot = tokens.split(".brand-logo__dot {", 1)[1].split("}", 1)[0]
        hero = css.split(".cinema-wordmark {", 1)[1].split("}", 1)[0]
        hero_dot = css.split(".cinema-wordmark__dot {", 1)[1].split("}", 1)[0]
        for rule in ("align-items: center", "font-weight: 700", "line-height: 1", "letter-spacing: -0.02em"):
            self.assertIn(rule, header)
            self.assertIn(rule, hero)
        self.assertIn("font-size: 21px", header)
        self.assertIn("width: 8px", header_dot)
        self.assertIn("margin: 0 2px 2px 2px", header_dot)
        self.assertIn("width: calc(8em / 21)", hero_dot)
        self.assertIn("margin: 0 calc(2em / 21) calc(2em / 21) calc(2em / 21)", hero_dot)
        self.assertIn("#FACC15", hero_dot)


if __name__ == "__main__":
    unittest.main()
