"""Tes SSO UI (CAS 2.0): minimalisasi data, kebijakan domain service ui.ac.id/localhost, & relay."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from app import create_app
from app.blueprints.visualizer.models import get_venue
from auth_helpers import CAS_FAILURE_XML, CAS_SUCCESS_XML, cas_response
from deploy.sso_ui_relay import create_relay_app
from engines import cas_sso

LOCAL_SERVICE = "http://localhost:5000/auth/callback/ui"
UI_SERVICE = "https://titiket.cs.ui.ac.id/auth/callback/ui"
RELAY_SERVICE = "https://relay.cs.ui.ac.id/auth/sso/relay"


def _get(xml: str, status: int = 200):
    return patch("engines.cas_sso.requests.get", return_value=cas_response(xml, status))


class ServiceUrlPolicyTests(unittest.TestCase):
    def test_allows_localhost_and_https_ui_ac_id_only(self):
        for good in (
            "http://localhost:5000/auth/callback/ui",
            "https://localhost/auth/callback/ui",
            "https://ui.ac.id/auth/callback/ui",
            "https://titiket.cs.ui.ac.id/auth/callback/ui",
            "https://relay.mhs.ui.ac.id/auth/sso/relay",
        ):
            self.assertTrue(cas_sso.is_allowed_service_url(good), good)
            self.assertEqual(cas_sso.validate_service_url(good), good)

    def test_rejects_external_domains_loopback_ip_and_spoofed_hosts(self):
        for bad in (
            "",
            "http://127.0.0.1:5000/auth/callback/ui",
            "https://titiket.com/auth/callback/ui",
            "https://ui.ac.id.evil.com/auth/callback/ui",
            "https://fakeui.ac.id/auth/callback/ui",
            "http://titiket.cs.ui.ac.id/auth/callback/ui",  # harus https di domain ui.ac.id
            "https://user:pass@titiket.cs.ui.ac.id/auth/callback/ui",
            "https://titiket.cs.ui.ac.id/auth/callback/ui#frag",
            "javascript:alert(1)",
        ):
            self.assertFalse(cas_sso.is_allowed_service_url(bad), bad)
            with self.assertRaises(cas_sso.InvalidServiceUrlError, msg=bad):
                cas_sso.validate_service_url(bad)

    def test_rewrite_loopback_to_localhost(self):
        self.assertEqual(
            cas_sso.rewrite_loopback_to_localhost("http://127.0.0.1:5000/auth/sso/login?next=/cart"),
            "http://localhost:5000/auth/sso/login?next=/cart",
        )
        self.assertEqual(
            cas_sso.rewrite_loopback_to_localhost("http://[::1]:8000/auth/sso/login"),
            "http://localhost:8000/auth/sso/login",
        )
        self.assertIsNone(cas_sso.rewrite_loopback_to_localhost("http://localhost:5000/auth/sso/login"))
        self.assertIsNone(cas_sso.rewrite_loopback_to_localhost("https://titiket.cs.ui.ac.id/auth/sso/login"))


class ValidateTicketTests(unittest.TestCase):
    def test_success_returns_username_only_and_ignores_all_other_attributes(self):
        with _get(CAS_SUCCESS_XML.format(user="budi.santoso")) as get:
            identity = cas_sso.validate_ticket("ST-1", UI_SERVICE)
        self.assertEqual(identity, cas_sso.CasIdentity(username="budi.santoso"))
        self.assertEqual(list(identity.__dataclass_fields__.keys()), ["username"])
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://sso.ui.ac.id/cas2/serviceValidate")
        self.assertEqual(kwargs["params"], {"service": UI_SERVICE, "ticket": "ST-1"})
        self.assertEqual(kwargs["timeout"], 10)
        self.assertFalse(kwargs["allow_redirects"])

    def test_missing_attributes_block_is_fine(self):
        xml = (
            '\r\n\r\n<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">'
            "<cas:authenticationSuccess><cas:user>dosen.x</cas:user></cas:authenticationSuccess>"
            "</cas:serviceResponse>"
        )
        with _get(xml):
            identity = cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)
        self.assertEqual(identity.username, "dosen.x")

    def test_failure_response_is_rejected(self):
        with _get(CAS_FAILURE_XML):
            with self.assertRaises(cas_sso.CasError) as ctx:
                cas_sso.validate_ticket("ST-bad", LOCAL_SERVICE)
        self.assertFalse(ctx.exception.upstream)

    def test_empty_malformed_or_oversized_ticket_never_hits_the_network(self):
        with patch("engines.cas_sso.requests.get") as get:
            for ticket in ("", "   ", None, "x" * 513, "ST-1 bad", "ST-1\r\nX"):
                with self.assertRaises(cas_sso.CasError):
                    cas_sso.validate_ticket(ticket, LOCAL_SERVICE)
        get.assert_not_called()

    def test_network_error_non_200_oversized_and_garbage_are_upstream_errors(self):
        with patch("engines.cas_sso.requests.get", side_effect=requests.ConnectTimeout("boom")):
            with self.assertRaises(cas_sso.CasError) as ctx:
                cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)
        self.assertTrue(ctx.exception.upstream)

        for status in (302, 403, 503):
            with _get("down", status=status):
                with self.assertRaises(cas_sso.CasError) as ctx:
                    cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)
            self.assertTrue(ctx.exception.upstream)

        with _get("<html>not xml"):
            with self.assertRaises(cas_sso.CasError) as ctx:
                cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)
        self.assertTrue(ctx.exception.upstream)

        with _get("<cas:serviceResponse>" + ("a" * (cas_sso.MAX_RESPONSE_BYTES + 10)) + "</cas:serviceResponse>"):
            with self.assertRaises(cas_sso.CasError) as ctx:
                cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)
        self.assertTrue(ctx.exception.upstream)

    def test_unusable_username_and_wrong_root_tag_are_rejected(self):
        for user in ("", "a b", "../../x", "x@evil.com"):
            with _get(CAS_SUCCESS_XML.format(user=user)):
                with self.assertRaises(cas_sso.CasError, msg=user):
                    cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)

        nested = "<other><wrapper><authenticationSuccess><user>budi</user></authenticationSuccess></wrapper></other>"
        with _get(nested):
            with self.assertRaises(cas_sso.CasError):
                cas_sso.validate_ticket("ST-1", LOCAL_SERVICE)


class SsoRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "cas_test.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SSO_UI_SERVICE_URL": LOCAL_SERVICE,
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_login_redirects_to_cas_with_our_callback_as_service(self):
        resp = self.client.get("/auth/sso/login")
        self.assertEqual(resp.status_code, 302)
        target = urlsplit(resp.headers["Location"])
        self.assertEqual(f"{target.scheme}://{target.netloc}{target.path}", "https://sso.ui.ac.id/cas2/login")
        self.assertEqual(parse_qs(target.query)["service"], [LOCAL_SERVICE])

    def test_loopback_127_redirects_to_localhost_automatically_in_local_dev(self):
        local_app = create_app({"TESTING": True, "DATABASE_PATH": self.db_path})
        local_client = local_app.test_client()
        resp = local_client.get("/auth/sso/login?next=/cart", base_url="http://127.0.0.1:5000")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers["Location"], "http://localhost:5000/auth/sso/login?next=/cart")

    def test_misconfigured_external_service_url_fails_fast_with_500(self):
        bad_app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SSO_UI_SERVICE_URL": "https://titiket.com/auth/callback/ui",
        })
        resp = bad_app.test_client().get("/auth/sso/login")
        self.assertEqual(resp.status_code, 500)
        self.assertIn("ui.ac.id", resp.get_data(as_text=True))

    def test_callback_validates_with_same_service_url_and_returns_to_next(self):
        self.client.get("/auth/sso/login?next=/checkout/")
        with _get(CAS_SUCCESS_XML.format(user="budi")) as get:
            resp = self.client.get("/auth/callback/ui?ticket=ST-9")
        self.assertEqual(get.call_args.kwargs["params"], {"service": LOCAL_SERVICE, "ticket": "ST-9"})
        self.assertEqual((resp.status_code, resp.headers["Location"]), (302, "/checkout/"))
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["user_email"], "budi@ui.ac.id")
            self.assertTrue(sess["is_ui_student"])
            self.assertIsNone(sess.get("npm"))

    def test_callback_without_prior_sso_login_is_rejected_for_login_csrf(self):
        with patch("engines.cas_sso.requests.get") as get:
            resp = self.client.get("/auth/callback/ui?ticket=ST-forged")
        self.assertEqual(resp.status_code, 401)
        get.assert_not_called()

    def test_next_is_never_an_open_redirect(self):
        for evil in ("https://evil.example/", "//evil.example", "/\\evil.example", "javascript:alert(1)"):
            self.client.get("/auth/sso/login", query_string={"next": evil})
            with _get(CAS_SUCCESS_XML.format(user="budi")):
                resp = self.client.get("/auth/callback/ui?ticket=ST-1")
            self.assertEqual(resp.headers["Location"], "/home", evil)

    def test_rejected_ticket_logs_nobody_in(self):
        self.client.get("/auth/sso/login")
        with _get(CAS_FAILURE_XML):
            resp = self.client.get("/auth/callback/ui?ticket=ST-bad")
        self.assertEqual(resp.status_code, 401)
        with self.client.session_transaction() as sess:
            self.assertFalse(sess.get("is_ui_student"))
            self.assertIsNone(sess.get("user_email"))

    def test_missing_ticket_and_cas_down(self):
        self.client.get("/auth/sso/login")
        with patch("engines.cas_sso.requests.get") as get:
            self.assertEqual(self.client.get("/auth/callback/ui").status_code, 401)
        get.assert_not_called()

        self.client.get("/auth/sso/login")
        with patch("engines.cas_sso.requests.get", side_effect=requests.ConnectionError()):
            self.assertEqual(self.client.get("/auth/callback/ui?ticket=ST-1").status_code, 502)

    def test_end_to_end_external_domain_relay_flow(self):
        # 1. Aplikasi utama di domain eksternal (titiket.com) memakai relay di *.ui.ac.id.
        main_app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SSO_UI_SERVICE_URL": RELAY_SERVICE,
        })
        main_client = main_app.test_client()

        # 2. Aplikasi relay yang berjalan di host *.ui.ac.id.
        relay_app = create_relay_app(target_url="https://titiket.com/auth/callback/ui")
        relay_client = relay_app.test_client()

        # Langkah A: user mulai login di titiket.com -> diarahkan ke CAS dengan service *.ui.ac.id.
        start = main_client.get("/auth/sso/login?next=/profile", base_url="https://titiket.com")
        self.assertEqual(start.status_code, 302)
        cas_target = urlsplit(start.headers["Location"])
        self.assertEqual(parse_qs(cas_target.query)["service"], [RELAY_SERVICE])

        # Langkah B: CAS mengembalikan browser ke relay *.ui.ac.id dengan tiket.
        relayed = relay_client.get("/auth/sso/relay?ticket=ST-relay-77")
        self.assertEqual(relayed.status_code, 302)
        self.assertEqual(relayed.headers["Location"], "https://titiket.com/auth/callback/ui?ticket=ST-relay-77")

        # Langkah C: browser mengikuti redirect ke titiket.com/auth/callback/ui -> validasi ke CAS memakai RELAY_SERVICE.
        with _get(CAS_SUCCESS_XML.format(user="siti.rahma")) as get:
            done = main_client.get("/auth/callback/ui?ticket=ST-relay-77", base_url="https://titiket.com")
        self.assertEqual(get.call_args.kwargs["params"], {"service": RELAY_SERVICE, "ticket": "ST-relay-77"})
        self.assertEqual((done.status_code, done.headers["Location"]), (302, "/profile"))
        with main_client.session_transaction(base_url="https://titiket.com") as sess:
            self.assertEqual(sess["user_email"], "siti.rahma@ui.ac.id")
            self.assertTrue(sess["is_ui_student"])

    def test_builtin_relay_route_respects_config_and_validates_ticket(self):
        self.assertEqual(self.client.get("/auth/sso/relay?ticket=ST-1").status_code, 404)

        relay_app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SSO_RELAY_TARGET_URL": "https://titiket.com/auth/callback/ui",
        })
        c = relay_app.test_client()
        self.assertEqual(c.get("/auth/sso/relay").status_code, 400)
        ok = c.get("/auth/sso/relay?ticket=ST-ok-1")
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(ok.headers["Location"], "https://titiket.com/auth/callback/ui?ticket=ST-ok-1")

    def test_cas_login_migrates_guest_cart_and_supports_cas_logout(self):
        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            self.client.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": seat.seat_id}).status_code,
            201,
        )
        self.client.get("/auth/sso/login?next=/checkout/")
        with _get(CAS_SUCCESS_XML.format(user="mhs.ui")):
            resp = self.client.get("/auth/callback/ui?ticket=ST-55")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get("/visualizer/api/cart").get_json()["count"], 1)

        out = self.client.get("/auth/logout?cas=1")
        self.assertEqual(out.status_code, 302)
        self.assertTrue(out.headers["Location"].startswith("https://sso.ui.ac.id/cas2/logout?"))

    def test_login_buttons_point_at_local_sso_login_and_keep_current_page(self):
        html = self.client.get("/cart").get_data(as_text=True)
        self.assertIn("/auth/sso/login?next=/cart", html)

    def test_sso_promo_banner_hidden_when_logged_in_with_sso_ui(self):
        guest_html = self.client.get("/home").get_data(as_text=True)
        self.assertIn("Diskon Khusus Mahasiswa UI 15%", guest_html)
        self.assertIn('id="promo-mahasiswa"', guest_html)

        self.client.get("/auth/sso/login?next=/home")
        with _get(CAS_SUCCESS_XML.format(user="budi")):
            resp = self.client.get("/auth/callback/ui?ticket=ST-banner-1")
        self.assertEqual(resp.status_code, 302)

        sso_html = self.client.get("/home").get_data(as_text=True)
        self.assertNotIn("Diskon Khusus Mahasiswa UI 15%", sso_html)
        self.assertNotIn('id="promo-mahasiswa"', sso_html)


if __name__ == "__main__":
    unittest.main()
