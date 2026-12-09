"""Tests for minimalist, PKCE-hardened Google OAuth 2.0 / OIDC login."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from app import create_app
from engines import google_oauth
from engines.auth_engine import AuthError, AuthManager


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

    def test_authorization_url_requests_minimal_openid_scope_and_pkce(self):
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
        self.assertEqual(qs["scope"], ["openid"])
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

    def test_id_token_validation_extracts_only_sub_and_rejects_bad_claims(self):
        now = time.time()
        valid_jwt = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "cid-1",
            "sub": "110169484474386276334",
            "exp": int(now + 300),
            "iat": int(now - 5),
            "nonce": "nonce-ok",
            # Extra PII claims must be completely ignored
            "email": "ignored@gmail.com",
            "name": "Ignored Name",
            "picture": "https://lh3.googleusercontent.com/ignored",
            "hd": "ui.ac.id",
        })
        ident = google_oauth.validate_id_token_claims(valid_jwt, client_id="cid-1", expected_nonce="nonce-ok", now=now)
        self.assertEqual(ident, google_oauth.GoogleIdentity(sub="110169484474386276334"))

        # Wrong issuer
        bad_iss = _make_jwt({"iss": "https://evil.example", "aud": "cid-1", "sub": "123", "exp": int(now + 300), "nonce": "nonce-ok"})
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_iss, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Wrong audience
        bad_aud = _make_jwt({"iss": "https://accounts.google.com", "aud": "other-client", "sub": "123", "exp": int(now + 300), "nonce": "nonce-ok"})
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_aud, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Expired
        expired = _make_jwt({"iss": "https://accounts.google.com", "aud": "cid-1", "sub": "123", "exp": int(now - 120), "nonce": "nonce-ok"})
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(expired, client_id="cid-1", expected_nonce="nonce-ok", now=now)

        # Wrong nonce
        bad_nonce = _make_jwt({"iss": "https://accounts.google.com", "aud": "cid-1", "sub": "123", "exp": int(now + 300), "nonce": "wrong"})
        with self.assertRaises(google_oauth.GoogleOAuthError):
            google_oauth.validate_id_token_claims(bad_nonce, client_id="cid-1", expected_nonce="nonce-ok", now=now)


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

    def test_auth_manager_google_user_is_stable_non_ui_and_blocks_password_ops(self):
        am = AuthManager(self.db_path)
        u1 = am.login_with_google("sub-987654321")
        u2 = am.login_with_google("sub-987654321")
        self.assertEqual(u1.user_id, u2.user_id)
        self.assertEqual(u1.email, u2.email)
        self.assertTrue(u1.email.endswith("@google.auth"))
        self.assertFalse(u1.is_ui_student)

        with self.assertRaises(AuthError):
            am.register_user(u1.email, "password123")
        with self.assertRaises(AuthError):
            am.generate_reset_token(u1.email)
        with self.assertRaises(AuthError):
            am.change_password(u1.user_id, "anything", "newpassword123")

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

    def test_full_google_oauth_pkce_flow_and_security_guards(self):
        client = self._app().test_client()

        # 1. Start Google login (with open-redirect attempt on next -> must sanitize to /home)
        init = client.get("/auth/google/login?next=//evil.example", base_url="http://localhost:5000")
        self.assertEqual(init.status_code, 302)
        loc = init.headers["Location"]
        self.assertTrue(loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        qs = parse_qs(urlsplit(loc).query)
        state = qs["state"][0]
        nonce = qs["nonce"][0]
        challenge = qs["code_challenge"][0]
        self.assertEqual(qs["scope"], ["openid"])

        # 2. Tampered state fails with 401 (and invalidates the one-time session state)
        bad_state = client.get(f"/auth/callback/google?code=abc&state=wrong-state", base_url="http://localhost:5000")
        self.assertEqual(bad_state.status_code, 401)

        # 3. Start a clean flow for /profile
        init2 = client.get("/auth/google/login?next=/profile", base_url="http://localhost:5000")
        qs2 = parse_qs(urlsplit(init2.headers["Location"]).query)
        state2 = qs2["state"][0]
        nonce2 = qs2["nonce"][0]

        now = time.time()
        id_token = _make_jwt({
            "iss": "https://accounts.google.com",
            "aud": "test-client-id.apps.googleusercontent.com",
            "sub": "109876543210987654321",
            "exp": int(now + 300),
            "iat": int(now),
            "nonce": nonce2,
            "email": "user@ui.ac.id",  # Must NOT grant UI discount or leak into session!
            "name": "Real Private Name",
        })
        mock_resp = _mock_token_response(200, {"id_token": id_token, "access_token": "should-not-store"})

        with patch("engines.google_oauth.requests.post", return_value=mock_resp) as post_mock:
            cb = client.get(
                f"/auth/callback/google?code=auth-code-123&state={state2}",
                base_url="http://localhost:5000",
            )
        self.assertEqual(cb.status_code, 302)
        self.assertTrue(cb.headers["Location"].endswith("/profile"))

        # Verify PKCE code_verifier was sent to Google's token endpoint
        sent_data = post_mock.call_args.kwargs["data"]
        self.assertEqual(sent_data["code"], "auth-code-123")
        self.assertTrue(len(sent_data["code_verifier"]) >= 43)

        # Verify session is authenticated, NOT a UI student, and ignored private email/name
        with client.session_transaction() as sess:
            self.assertTrue(sess.get("google_authenticated"))
            self.assertFalse(sess.get("is_ui_student"))
            self.assertTrue(sess["user_email"].endswith("@google.auth"))
            self.assertNotIn("Real Private Name", sess["user_name"])
            self.assertNotIn("should-not-store", str(dict(sess)))

        # 4. Replaying the exact same callback must fail (state popped)
        replay = client.get(
            f"/auth/callback/google?code=auth-code-123&state={state2}",
            base_url="http://localhost:5000",
        )
        self.assertEqual(replay.status_code, 401)

        # 5. Profile account tab hides "Ubah Kata Sandi" for Google accounts
        prof_html = client.get("/profile?tab=account").get_data(as_text=True)
        self.assertNotIn('id="open-change-password-btn"', prof_html)
        self.assertIn("Google Sign-In", prof_html)

    def test_user_cancel_returns_friendly_401(self):
        client = self._app().test_client()
        client.get("/auth/google/login", base_url="http://localhost:5000")
        cancelled = client.get("/auth/callback/google?error=access_denied", base_url="http://localhost:5000")
        self.assertEqual(cancelled.status_code, 401)
        self.assertIn("dibatalkan", cancelled.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
