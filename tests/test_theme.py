"""Tes tombol ganti tema terang atau gelap (Langkah 2)."""

from __future__ import annotations

import unittest
from pathlib import Path

from app import create_app

ROOT = Path(__file__).resolve().parents[1]
# Dipisah dari literal agar pemeriksaan teks tidak memuat tanda hubung ganda sendiri.
DOUBLE_HYPHEN = "-" + "-"


class ThemeToggleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = create_app().test_client()

    def test_toggle_is_on_every_main_page(self):
        venue_id = self.client.get("/visualizer/api/venues").get_json()["venues"][0]["venue_id"]
        for path in ("/home", f"/visualizer/studio/{venue_id}", "/cart"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn('id="theme-toggle"', response.get_data(as_text=True))
                response.close()

    def test_saved_theme_is_applied_before_stylesheet(self):
        html = self.client.get("/home").get_data(as_text=True)
        self.assertIn('localStorage.getItem("titiket-theme")', html)
        self.assertLess(html.index("localStorage.getItem"), html.index("tokens.css"))

    def test_theme_script_is_served_with_storage_key(self):
        response = self.client.get("/static/js/theme.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("titiket-theme", response.get_data(as_text=True))
        response.close()

    def test_light_and_dark_tokens_are_defined(self):
        css = (ROOT / "app/static/css/tokens.css").read_text(encoding="utf-8")
        self.assertIn('html[data-theme="light"]', css)
        self.assertIn("--color-background: #FFFFFF", css)
        self.assertIn("--color-background: #0B0F17", css)
        self.assertIn("--color-card: #161F30", css)

    def test_new_theme_text_has_no_double_hyphen(self):
        partial = (ROOT / "app/templates/_theme_toggle.html").read_text(encoding="utf-8")
        script = (ROOT / "app/static/js/theme.js").read_text(encoding="utf-8")
        self.assertNotIn(DOUBLE_HYPHEN, partial)
        self.assertNotIn(DOUBLE_HYPHEN, script)

    def test_circular_crescent_toggle_everywhere(self):
        tokens = (ROOT / "app/static/css/tokens.css").read_text(encoding="utf-8")
        partial = (ROOT / "app/templates/_theme_toggle.html").read_text(encoding="utf-8")
        script = (ROOT / "app/static/js/theme.js").read_text(encoding="utf-8")

        self.assertIn(".theme-toggle__moon", tokens)
        self.assertIn("display: none !important;", tokens)
        self.assertIn("border-radius: 9999px;", tokens)
        self.assertIn("theme-toggle__moon", partial)
        self.assertNotIn("theme-toggle__sun", partial)
        self.assertIn('step === "promo"', script)

        for path in ("/home", "/promo", "/visualizer/studio/xxi-regular", "/cart"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            html = response.get_data(as_text=True)
            response.close()
            self.assertIn('id="theme-toggle"', html, path)
            self.assertIn("theme-toggle__moon", html, path)
            self.assertNotIn("theme-toggle__sun", html, path)

    def test_prepaint_script_syncs_color_scheme_meta(self):
        html = self.client.get("/home").get_data(as_text=True)
        head_section = html.split("</head>", 1)[0]
        self.assertIn('querySelector(\'meta[name="color-scheme"]\')', head_section)

    def test_dark_liquid_glass_tokens_are_complete_on_body(self):
        lg = (ROOT / "app/static/css/liquid_glass.css").read_text(encoding="utf-8")
        body_block = lg.split("body {", 1)[1].split("}", 1)[0]
        for token in (
            "--lg-rim:",
            "--lg-rim-flat:",
            "--lg-inset:",
            "--lg-shadow:",
            "--lg-text:",
            "--lg-text-muted:",
            "--lg-scrim:",
        ):
            self.assertIn(token, body_block, f"Missing dark-mode token {token} on body")
        self.assertIn('html[data-theme="dark"] .liquid-glass-badge', lg)

    def test_light_and_dark_overrides_for_shared_ui_controls(self):
        tokens = (ROOT / "app/static/css/tokens.css").read_text(encoding="utf-8")
        for selector in (
            'html[data-theme="light"] .input',
            'html[data-theme="light"] .select',
            'html[data-theme="light"] .field__error',
            'html[data-theme="light"] .chip--warning',
            'html[data-theme="light"] .segmented',
            'html[data-theme="dark"] .top-toast',
            'html[data-theme="dark"] .resv-expired-card',
        ):
            self.assertIn(selector, tokens, f"Missing {selector} in tokens.css")

    def test_checkout_and_profile_dark_mode_parity(self):
        chk = (ROOT / "app/static/css/checkout.css").read_text(encoding="utf-8")
        for selector in (
            'html[data-theme="dark"] .pay-channel.is-selected-locked .pay-channel__face',
            'html[data-theme="dark"] .pay-error-banner',
            'html[data-theme="dark"] .cancel-dialog',
            'html[data-theme="dark"] .eticket-modal:not(.liquid-glass-modal)',
            'html[data-theme="dark"] .btn--outline-danger',
            'html[data-theme="dark"] .cancel-reason-btn',
            'html[data-theme="dark"] .profile-avatar',
            'html[data-theme="dark"] .profile-tab',
            'html[data-theme="dark"] .order-status-pill--paid',
            'html[data-theme="dark"] .order-status-pill--cancelled',
            'html[data-theme="dark"] .profile-alert--danger',
            'html[data-theme="dark"] .toggle-pwd-btn',
        ):
            self.assertIn(selector, chk, f"Missing {selector} in checkout.css")

        profile_tpl = (
            ROOT / "app/blueprints/checkout/templates/checkout/profile.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn("<style>", profile_tpl)

    def test_assistant_and_auth_light_dark_contrast(self):
        assistant = (ROOT / "app/static/css/assistant.css").read_text(encoding="utf-8")
        auth = (ROOT / "app/static/css/auth.css").read_text(encoding="utf-8")
        self.assertIn('html[data-theme="light"] .ai-panel', assistant)
        self.assertIn('html[data-theme="light"] .ai-avatar', assistant)
        self.assertIn('html[data-theme="light"] .ai-msg--bot::before', assistant)
        self.assertIn('html[data-theme="light"] .auth-feedback', auth)
        self.assertIn('html[data-theme="dark"] .profile-popover__item--danger', auth)
        for token in (".auth-oauth-btn {", ".auth-oauth-btn--block {", ".auth-oauth-svg {"):
            self.assertIn(token, auth)
        intro_css = (ROOT / "app/static/css/intro.css").read_text(encoding="utf-8")
        self.assertIn(".intro__oauth-svg {", intro_css)

    def test_instant_theme_snap_preserves_moon_animation(self):
        script = (ROOT / "app/static/js/theme.js").read_text(encoding="utf-8")
        css = (ROOT / "app/static/css/liquid_glass.css").read_text(encoding="utf-8")

        self.assertIn("theme-instant-switch", script)
        self.assertIn("offsetHeight", script)
        self.assertIn("requestAnimationFrame", script)
        self.assertNotIn("is-theme-switching", script)

        self.assertIn("html.theme-instant-switch *", css)
        self.assertIn("transition: none !important;", css)
        self.assertIn("html.theme-instant-switch .theme-toggle__moon", css)
        self.assertIn("transition: transform 420ms cubic-bezier(0.34, 1.56, 0.64, 1) !important;", css)
        self.assertNotIn("is-theme-switching", css)


if __name__ == "__main__":
    unittest.main()
