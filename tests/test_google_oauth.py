"""Tests for PKCE-hardened Google OAuth 2.0 / OIDC login and conflict-free SSO/local account linking."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from app import create_app
from app.blueprints.visualizer.models import get_venue
from engines import cas_sso, google_oauth
from engines.auth_engine import AuthError, AuthManager, EmailTakenError
from werkzeug.security import generate_password_hash


def _make_jwt(claims: dict) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{header}.{payload}.fake-signature"


def _mock_token_response(status_code: int, payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = json.dumps(payload).encode("utf-8")
    return resp


class GoogleOAuthEngineTests(unittest.TestCase):
    def test_pkce_pair_matches_rfc7636_s256(self):
        verifier, challenge = google_oauth.generate_pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, expected)

    def test_authorization_url_requests_openid_email_profile_and_pkce(self):
        url = google_oauth.authorization_url(
            "client-123.apps.googleusercontent.com",
            "http://localhost:5000/auth/callback/google",
            state="st-abc",
            nonce="nc-xyz",
            code_challenge="ch-123",
        )
        parts = urlsplit(url)
        self.assertEqual(parts.scheme, "https")
        self.assertEqual(parts.netloc, "accounts.google.com")
        qs = parse_qs(parts.query)
        self.assertEqual(qs["scope"], ["openid email profile"])
        self.assertEqual(qs["response_type"], ["code"])
        self.assertEqual(qs["code_challenge_method"], ["S256"])
        self.assertEqual(qs["state"], ["st-abc"])
        self.assertEqual(qs["nonce"], ["nc-xyz"])
        self.assertEqual(qs["code_challenge"], ["ch-123"])

    def test_redirect_uri_policy(self):
        self.assertEqual(
            google_oauth.validate_redirect_uri("http://localhost:5000/auth/callback/google"),
            "http://localhost:5000/auth/callback/google",
        )
        self.assertEqual(
            google_oauth.validate_redirect_uri("https://titiket.com/auth/callback/google"),
            "https://titiket.com/auth/callback/google",
        )
        with self.assertRaises(google_oauth.GoogleConfigError):
            google_oauth.validate_redirect_uri("http://titiket.com/auth/callback/google")
        with self.assertRaises(google_oauth.GoogleConfigError):
            google_oauth.validate_redirect_uri("https://titiket.com/auth/callback/google#frag")

    def test_id_token_validation_extracts_sub_verified_email_name_and_rejects_bad_claims(self):
        now = time.time()
        valid_jwt = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "110169484474386276334",
            "exp": int(now + 300),
            "iat": int(now - 5),
            "nonce": "nonce-ok",
            "email": "Budi.Santoso@Gmail.com",
            "email_verified": True,
            "name": "Budi   Santoso",
            # Extra claims remain ignored
            "picture": "https://lh3.googleusercontent.com/ignored",
            "hd": "ui.ac.id",
        })
        ident = google_oauth.validate_id_token_claims(valid_jwt, client_id="cid-1", expected_nonce="nonce-ok", now=now)
        self.assertEqual(
            ident,
            google_oauth.GoogleIdentity(
                sub="110169484474386276334",
                email="budi.santoso@gmail.com",
                name="Budi Santoso",
            ),
        )

        # Fallback name from given_name + family_name, and from email prefix
        given_family_jwt = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "sub-2",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email": "sari@gmail.com",
            "email_verified": True,
            "given_name": "Sari",
            "family_name": "Dewi",
        })
        self.assertEqual(
            google_oauth.validate_id_token_claims(given_family_jwt, client_id="cid-1", expected_nonce="nonce-ok", now=now).name,
            "Sari Dewi",
        )

        email_only_jwt = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "sub-3",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email": "andi.pratama@gmail.com",
            "email_verified": True,
        })
        self.assertEqual(
            google_oauth.validate_id_token_claims(email_only_jwt, client_id="cid-1", expected_nonce="nonce-ok", now=now).name,
            "Andi Pratama",
        )

        # Unverified email must be rejected
        unverified_email = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "123",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email": "spoof@ui.ac.id",
            "email_verified": False,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(unverified_email, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Missing email must be rejected
        missing_email = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "123",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email_verified": True,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(missing_email, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Wrong issuer
        bad_iss = _make_jwt({
            "iss": "https://evil.example",
            "aud": "cid-1",
            "sub": "123",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email": "a@gmail.com",
            "email_verified": True,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_iss, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Wrong audience
        bad_aud = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "other-client",
            "sub": "123",
            "exp": int(now + 300),
            "nonce": "nonce-ok",
            "email": "a@gmail.com",
            "email_verified": True,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_aud, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Expired
        expired = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "123",
            "exp": int(now - 120),
            "nonce": "nonce-ok",
            "email": "a@gmail.com",
            "email_verified": True,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(expired, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Wrong nonce
        bad_nonce = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "123",
            "exp": int(now + 300),
            "nonce": "wrong",
            "email": "a@gmail.com",
            "email_verified": True,
        })
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_nonce, client_id="cid-1", expected_nonce="nonce-ok", now=now)


class GoogleAccountLinkingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "linking.db")

    def test_google_only_user_stores_real_email_name_and_blocks_password_ops(self):
        am = AuthManager(self.db_path)
        u1 = am.login_with_google("sub-987654321", email="Andi@Gmail.com", name="Andi Pratama")
        u2 = am.login_with_google("sub-987654321", email="andi@gmail.com", name="Andi Pratama")
        self.assertEqual(u1.user_id, u2.user_id)
        self.assertEqual(u1.email, "andi@gmail.com")
        self.assertEqual(u1.name, "Andi Pratama")
        self.assertFalse(u1.is_ui_student)
        self.assertFalse(u1.has_local_password)

        with self.assertRaises(EmailTakenError):
            am.register_user("andi@gmail.com", "password123")
        with self.assertRaises(AuthError):
            am.login_user("andi@gmail.com", "password123")
        with self.assertRaises(AuthError):
            am.generate_reset_token("andi@gmail.com")
        with self.assertRaises(AuthError):
            am.change_password(u1.user_id, "anything", "newpassword123")

    def test_manual_login_with_ui_email_is_always_blocked_even_with_legacy_password_row(self):
        am = AuthManager(self.db_path)
        # Even if a legacy DB row exists for @ui.ac.id with a known password and is_ui_student=1,
        # manual email+password login MUST reject it and NEVER grant the 15% UI student discount.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, is_ui_student, has_local_password) "
                "VALUES (?, ?, ?, 1, 1)",
                ("legacy.mhs@ui.ac.id", generate_password_hash("secret1234"), "Legacy Mhs"),
            )
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, is_ui_student, has_local_password) "
                "VALUES (?, ?, ?, 1, 1)",
                ("tampered@gmail.com", generate_password_hash("secret1234"), "Tampered"),
            )
            conn.commit()

        with self.assertRaises(AuthError):
            am.register_user("baru@ui.ac.id", "secret1234", name="Baru")
        with self.assertRaises(AuthError):
            am.login_user("legacy.mhs@ui.ac.id", "secret1234")

        # Even if a non-UI row had is_ui_student=1 tampered in DB, manual login never grants is_ui_student.
        tampered = am.login_user("tampered@gmail.com", "secret1234")
        self.assertFalse(tampered.is_ui_student)

    def test_ui_email_google_first_then_sso_ui_grants_discount_and_links_without_conflict(self):
        am = AuthManager(self.db_path)

        # 1. User logs in via Google Workspace UI first: verified @ui.ac.id grants is_ui_student=True!
        g_user = am.login_with_google("sub-budi-ui", email="budi.santoso@ui.ac.id", name="Budi Santoso")
        self.assertEqual(g_user.email, "budi.santoso@ui.ac.id")
        self.assertEqual(g_user.name, "Budi Santoso")
        self.assertTrue(g_user.is_ui_student)
        self.assertFalse(g_user.has_local_password)

        # 2. User later logs in via CAS SSO UI: shares the exact same row with zero conflict.
        sso_user = am.login_with_cas("budi.santoso")
        self.assertEqual(sso_user.user_id, g_user.user_id)
        self.assertEqual(sso_user.email, "budi.santoso@ui.ac.id")
        self.assertTrue(sso_user.is_ui_student)
        self.assertFalse(sso_user.has_local_password)

        # 3. Logging in via Google again still uses the same row with is_ui_student=True.
        g_again = am.login_with_google("sub-budi-ui", email="budi.santoso@ui.ac.id", name="Budi Santoso")
        self.assertEqual(g_again.user_id, g_user.user_id)
        self.assertTrue(g_again.is_ui_student)

    def test_ui_email_sso_first_then_google_links_without_conflict_and_keeps_ui_student(self):
        am = AuthManager(self.db_path)

        # 1. User logs in via CAS SSO UI first.
        sso_user = am.login_with_cas("citra.dewi")
        self.assertEqual(sso_user.email, "citra.dewi@ui.ac.id")
        self.assertTrue(sso_user.is_ui_student)

        # 2. User later logs in via Google Workspace UI with same email: zero UNIQUE crash, stays UI student.
        g_user = am.login_with_google("sub-citra-ui", email="citra.dewi@ui.ac.id", name="Citra Dewi")
        self.assertEqual(g_user.user_id, sso_user.user_id)
        self.assertEqual(g_user.email, "citra.dewi@ui.ac.id")
        self.assertEqual(g_user.name, "Citra Dewi")
        self.assertTrue(g_user.is_ui_student)
        self.assertFalse(g_user.has_local_password)

        # 3. DB row retains is_ui_student=1 and google_sub, and CAS login still works.
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT is_ui_student, google_sub FROM users WHERE id = ?", (sso_user.user_id,)).fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], "sub-citra-ui")
        self.assertTrue(am.login_with_cas("citra.dewi").is_ui_student)

    def test_local_account_links_google_while_preserving_local_password(self):
        am = AuthManager(self.db_path)
        local_user = am.register_user("sari@gmail.com", "secret1234", name="Sari")
        self.assertTrue(local_user.has_local_password)

        linked = am.login_with_google("sub-sari", email="sari@gmail.com", name="Sari Dewi")
        self.assertEqual(linked.user_id, local_user.user_id)
        self.assertEqual(linked.name, "Sari Dewi")
        self.assertFalse(linked.is_ui_student)
        self.assertTrue(linked.has_local_password)

        # Local password login, reset token, and password change all keep working.
        pw_user = am.login_user("sari@gmail.com", "secret1234")
        self.assertEqual(pw_user.user_id, local_user.user_id)
        self.assertTrue(am.generate_reset_token("sari@gmail.com"))
        am.change_password(local_user.user_id, "secret1234", "newsecret5678")
        self.assertEqual(am.login_user("sari@gmail.com", "newsecret5678").user_id, local_user.user_id)

    def test_different_google_sub_cannot_hijack_already_linked_email(self):
        am = AuthManager(self.db_path)
        am.login_with_google("sub-owner-1", email="shared@ui.ac.id", name="Owner One")
        with self.assertRaises(AuthError):
            am.login_with_google("sub-attacker-2", email="shared@ui.ac.id", name="Owner Two")

    def test_legacy_database_migrates_google_sub_and_has_local_password_safely(self):
        # Create an old-schema users table without google_sub or has_local_password.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    npm TEXT,
                    is_ui_student BOOLEAN DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, is_ui_student) VALUES (?, ?, ?, ?)",
                ("legacy.sso@ui.ac.id", "unused", "Legacy SSO", 1),
            )
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, is_ui_student) VALUES (?, ?, ?, ?)",
                ("legacy.local@gmail.com", "unused", "Legacy Local", 0),
            )
            conn.commit()

        am = AuthManager(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            rows = dict(conn.execute("SELECT email, has_local_password FROM users").fetchall())
        self.assertEqual(rows["legacy.sso@ui.ac.id"], 0)
        self.assertEqual(rows["legacy.local@gmail.com"], 1)

        # Linking Google onto the migrated legacy SSO row succeeds with zero conflict and keeps UI student status.
        g = am.login_with_google("sub-legacy-sso", email="legacy.sso@ui.ac.id", name="Legacy SSO")
        self.assertEqual(g.email, "legacy.sso@ui.ac.id")
        self.assertTrue(g.is_ui_student)
        self.assertFalse(g.has_local_password)


class GoogleOAuthFlaskFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "google_auth.db")

    def _app(self, **extra):
        cfg = {
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET": "test-client-secret",
        }
        cfg.update(extra)
        return create_app(cfg)

    def _complete_google_login(self, client, *, sub: str, email: str, name: str, next_path: str = "/profile"):
        init = client.get(f"/auth/google/login?next={next_path}", base_url="http://localhost:5000")
        self.assertEqual(init.status_code, 302)
        qs = parse_qs(urlsplit(init.headers["Location"]).query)
        state = qs["state"][0]
        nonce = qs["nonce"][0]

        now = time.time()
        id_token = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "test-client-id.apps.googleusercontent.com",
            "sub": sub,
            "exp": int(now + 300),
            "iat": int(now),
            "nonce": nonce,
            "email": email,
            "email_verified": True,
            "name": name,
        })
        mock_resp = _mock_token_response(200, {"id_token": id_token, "access_token": "should-not-store"})
        with patch("engines.google_oauth.requests.post", return_value=mock_resp) as post_mock:
            cb = client.get(
                f"/auth/callback/google?code=auth-code-123&state={state}",
                base_url="http://localhost:5000",
            )
        return cb, post_mock, state

    def test_missing_credentials_returns_503_with_setup_instructions(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": ""}):
            client = self._app(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="").test_client()
            resp = client.get("/auth/google/login", base_url="http://localhost:5000")
            self.assertEqual(resp.status_code, 503)
            body = resp.get_data(as_text=True)
            self.assertIn("GOOGLE_CLIENT_ID", body)
            self.assertIn("/auth/callback/google", body)

    def test_loopback_127_rewrites_to_localhost(self):
        client = self._app().test_client()
        resp = client.get("/auth/google/login?next=/home", base_url="http://127.0.0.1:5000")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers["Location"], "http://localhost:5000/auth/google/login?next=/home")

    def test_full_google_oauth_pkce_flow_grabs_name_email_and_guards_security(self):
        client = self._app().test_client()

        # 1. Start Google login (with open-redirect attempt on next -> must sanitize)
        init = client.get("/auth/google/login?next=//evil.example", base_url="http://localhost:5000")
        self.assertEqual(init.status_code, 302)
        loc = init.headers["Location"]
        self.assertTrue(loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        qs = parse_qs(urlsplit(loc).query)
        self.assertEqual(qs["scope"], ["openid email profile"])

        # 2. Tampered state fails with 401
        bad_state = client.get("/auth/callback/google?code=abc&state=wrong-state", base_url="http://localhost:5000")
        self.assertEqual(bad_state.status_code, 401)

        # 3. Clean flow grabs real name & email without storing access_token
        cb, post_mock, state2 = self._complete_google_login(
            client,
            sub="109876543210987654321",
            email="nararya.ahsan@gmail.com",
            name="Nararya Ahsan",
            next_path="/profile",
        )
        self.assertEqual(cb.status_code, 302)
        self.assertTrue(cb.headers["Location"].endswith("/profile"))

        sent_data = post_mock.call_args.kwargs["data"]
        self.assertEqual(sent_data["code"], "auth-code-123")
        self.assertTrue(len(sent_data["code_verifier"]) >= 43)

        with client.session_transaction() as sess:
            self.assertTrue(sess.get("google_authenticated"))
            self.assertFalse(sess.get("is_ui_student"))
            self.assertEqual(sess["user_email"], "nararya.ahsan@gmail.com")
            self.assertEqual(sess["user_name"], "Nararya Ahsan")
            self.assertEqual(sess["user"]["provider"], "Google")
            self.assertFalse(sess["user"]["has_local_password"])
            self.assertNotIn("should-not-store", str(dict(sess)))

        # 4. Replaying the exact same callback must fail (state popped)
        replay = client.get(
            f"/auth/callback/google?code=auth-code-123&state={state2}",
            base_url="http://localhost:5000",
        )
        self.assertEqual(replay.status_code, 401)

        # 5. Profile shows real name/email, Google badge, and hides "Ubah Kata Sandi"
        prof_html = client.get("/profile?tab=account").get_data(as_text=True)
        self.assertIn("Nararya Ahsan", prof_html)
        self.assertIn("nararya.ahsan@gmail.com", prof_html)
        self.assertIn("Google", prof_html)
        self.assertNotIn('id="open-change-password-btn"', prof_html)
        self.assertIn("Google Sign-In", prof_html)

    def test_e2e_ui_email_via_google_grants_15_percent_discount_and_shares_account_with_sso(self):
        client = self._app().test_client()

        # 1. Manual register & manual login with @ui.ac.id are both rejected (never grant discount).
        reg_ui = client.post("/auth/register", json={"email": "budi.santoso@ui.ac.id", "password": "password123"})
        self.assertEqual(reg_ui.status_code, 400)
        login_ui = client.post("/auth/login", json={"email": "budi.santoso@ui.ac.id", "password": "password123"})
        self.assertEqual(login_ui.status_code, 401)

        # 2. Login via Google using verified @ui.ac.id Google Workspace account -> is_ui_student=True!
        cb, _, _ = self._complete_google_login(
            client,
            sub="sub-ui-workspace-1",
            email="budi.santoso@ui.ac.id",
            name="Budi Santoso",
            next_path="/home",
        )
        self.assertEqual(cb.status_code, 302)
        with client.session_transaction() as sess:
            google_uid = sess["user_id"]
            self.assertEqual(sess["user_email"], "budi.santoso@ui.ac.id")
            self.assertEqual(sess["user_name"], "Budi Santoso")
            self.assertTrue(sess["is_ui_student"])
            self.assertTrue(sess.get("google_authenticated"))

        # Promo banner is hidden and 15% UI student discount is applied at checkout!
        home_google = client.get("/home").get_data(as_text=True)
        self.assertNotIn("Diskon Khusus Mahasiswa UI 15%", home_google)

        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            client.post("/visualizer/api/cart", json={
                "venue_id": "xxi-regular",
                "seat_id": seat.seat_id,
                "film": "sore",
            }).status_code,
            201,
        )
        pending = client.post("/checkout/pending", json={"mode": "ticket", "method": "qris"})
        self.assertEqual(pending.status_code, 200)
        totals = pending.get_json()["order"]["totals"]
        self.assertEqual(totals["sso_discount"], 7_500)
        self.assertEqual(totals["total"], 50_000 - 7_500 + 3_000)

        # 3. Switching to CAS SSO UI shares the exact same user_id with zero conflict.
        sso_init = client.get("/auth/sso/login?next=/home", base_url="http://localhost:5000")
        self.assertEqual(sso_init.status_code, 302)
        with patch("engines.cas_sso.validate_ticket", return_value=cas_sso.CasIdentity(username="budi.santoso")):
            sso_cb = client.get("/auth/callback/ui?ticket=ST-123456-valid", base_url="http://localhost:5000")
        self.assertEqual(sso_cb.status_code, 302)

        with client.session_transaction() as sess:
            self.assertEqual(sess["user_id"], google_uid)
            self.assertEqual(sess["user_email"], "budi.santoso@ui.ac.id")
            self.assertTrue(sess["is_ui_student"])
            self.assertTrue(sess.get("sso_authenticated"))
            self.assertFalse(sess.get("google_authenticated"))

    def test_user_cancel_returns_friendly_401(self):
        client = self._app().test_client()
        client.get("/auth/google/login", base_url="http://localhost:5000")
        cancelled = client.get("/auth/callback/google?error=access_denied", base_url="http://localhost:5000")
        self.assertEqual(cancelled.status_code, 401)
        self.assertIn("dibatalkan", cancelled.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
