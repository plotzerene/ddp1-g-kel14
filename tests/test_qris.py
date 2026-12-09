"""Tests for EMVCo QRIS Static-to-Dynamic converter, pure-Python QR encoder, and checkout/profile integration."""
from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest

from app import create_app
from app.blueprints.visualizer.models import get_venue
from auth_helpers import login_as
from engines.qris import (
    DEFAULT_STATIC_QRIS,
    QrisError,
    crc16_ccitt,
    decode_qris_image,
    encode_tlv,
    parse_qris,
    parse_tlv,
    static_to_dynamic,
    verify_crc,
)
from engines.qrcode_svg import encode_qr_matrix, render_qr_png, render_qr_svg


class QrisEngineTests(unittest.TestCase):
    def test_parse_default_gopay_merchant_static_qris(self):
        parsed = parse_qris(DEFAULT_STATIC_QRIS, strict_crc=True)
        self.assertFalse(parsed.is_dynamic)
        self.assertEqual(parsed.initiation_method, "11")
        self.assertEqual(parsed.merchant_name, "NARARYA AHSAN RAJOINTAN,")
        self.assertEqual(parsed.merchant_city, "TANGSEL")
        self.assertEqual(parsed.postal_code, "15417")
        self.assertEqual(parsed.country_code, "ID")
        self.assertEqual(parsed.currency, "360")
        self.assertEqual(parsed.nmid, "ID1026492013218")
        self.assertEqual(parsed.merchant_criteria, "UMI")
        self.assertEqual(parsed.acquirer_domain, "COM.GO-JEK.WWW")
        self.assertEqual(parsed.acquirer_name, "GoPay (Gojek)")
        self.assertEqual(parsed.terminal_label, "A01")
        self.assertEqual(parsed.crc, "67A3")
        self.assertTrue(parsed.crc_valid)
        self.assertIsNone(parsed.amount)

    def test_static_to_dynamic_plain_amount_preserves_tag62(self):
        dyn = static_to_dynamic(DEFAULT_STATIC_QRIS, 50_000)
        self.assertTrue(verify_crc(dyn))
        parsed = parse_qris(dyn, strict_crc=True)
        self.assertTrue(parsed.is_dynamic)
        self.assertEqual(parsed.amount, "50000")
        self.assertIsNone(parsed.tip_indicator)
        self.assertIsNone(parsed.fee_fixed)
        self.assertIsNone(parsed.fee_percent)
        self.assertEqual(parsed.terminal_label, "A01")
        # Tag 54 must sit directly after Tag 53 and before Tag 58
        tag_order = [t for t, _ in parse_tlv(dyn)]
        self.assertEqual(tag_order.index("54"), tag_order.index("53") + 1)
        self.assertLess(tag_order.index("54"), tag_order.index("58"))
        # Tag 62 untouched
        self.assertEqual(dict(parse_tlv(dyn))["62"], dict(parse_tlv(DEFAULT_STATIC_QRIS))["62"])

    def test_static_to_dynamic_fees_and_reference(self):
        fixed = static_to_dynamic(DEFAULT_STATIC_QRIS, "125000.00", fee_type="fixed", fee_value=2500)
        p_fixed = parse_qris(fixed)
        self.assertEqual(p_fixed.amount, "125000")
        self.assertEqual(p_fixed.tip_indicator, "02")
        self.assertEqual(p_fixed.fee_fixed, "2500")
        self.assertIsNone(p_fixed.fee_percent)

        pct = static_to_dynamic(DEFAULT_STATIC_QRIS, 75_000, fee_type="percent", fee_value="0.7")
        p_pct = parse_qris(pct)
        self.assertEqual(p_pct.tip_indicator, "03")
        self.assertEqual(p_pct.fee_percent, "0.7")
        self.assertIsNone(p_pct.fee_fixed)

        tip = static_to_dynamic(DEFAULT_STATIC_QRIS, 20_000, fee_type="tip")
        p_tip = parse_qris(tip)
        self.assertEqual(p_tip.tip_indicator, "01")
        self.assertIsNone(p_tip.fee_fixed)
        self.assertIsNone(p_tip.fee_percent)

        with_ref = static_to_dynamic(
            DEFAULT_STATIC_QRIS,
            99_000,
            reference_label="TP-ORDER99",
            bill_number="INV-001",
        )
        p_ref = parse_qris(with_ref)
        self.assertEqual(p_ref.reference_label, "TP-ORDER99")
        self.assertEqual(p_ref.bill_number, "INV-001")
        # Original terminal label inside Tag 62 must still be preserved!
        self.assertEqual(p_ref.terminal_label, "A01")

    def test_reconverting_dynamic_qris_does_not_duplicate_tags(self):
        first = static_to_dynamic(DEFAULT_STATIC_QRIS, 50_000, fee_type="fixed", fee_value=1500)
        second = static_to_dynamic(first, 85_000, fee_type="percent", fee_value="1.5")
        tags = [t for t, _ in parse_tlv(second)]
        self.assertEqual(tags.count("01"), 1)
        self.assertEqual(tags.count("54"), 1)
        self.assertEqual(tags.count("55"), 1)
        self.assertEqual(tags.count("56"), 0)
        self.assertEqual(tags.count("57"), 1)
        self.assertEqual(tags.count("63"), 1)
        p = parse_qris(second)
        self.assertEqual(p.amount, "85000")
        self.assertEqual(p.fee_percent, "1.5")

    def test_tlv_parser_immune_to_substring_collisions_in_merchant_name(self):
        # Naive split("5802ID") / replace("010211", "010212") scripts corrupt this!
        tricky_name = "TOKO 010211 5802ID"
        tlvs = [
            ("00", "01"),
            ("01", "11"),
            ("51", encode_tlv("00", "ID.CO.QRIS.WWW") + encode_tlv("02", "ID1000000000001")),
            ("52", "5411"),
            ("53", "360"),
            ("58", "ID"),
            ("59", tricky_name),
            ("60", "DEPOK"),
        ]
        body = "".join(encode_tlv(t, v) for t, v in tlvs) + "6304"
        tricky_static = body + crc16_ccitt(body)
        dyn = static_to_dynamic(tricky_static, 42_000)
        parsed = parse_qris(dyn, strict_crc=True)
        self.assertTrue(parsed.is_dynamic)
        self.assertEqual(parsed.amount, "42000")
        self.assertEqual(parsed.merchant_name, tricky_name)

    def test_rejects_invalid_inputs(self):
        # Corrupted CRC
        bad_crc = DEFAULT_STATIC_QRIS[:-1] + ("0" if DEFAULT_STATIC_QRIS[-1] != "0" else "1")
        with self.assertRaises(QrisError):
            parse_qris(bad_crc, strict_crc=True)
        with self.assertRaises(QrisError):
            static_to_dynamic(bad_crc, 10_000)
        # Non-positive / invalid amounts
        for bad_amt in (0, -500, "abc", "10,000", "12.345", ""):
            with self.assertRaises(QrisError):
                static_to_dynamic(DEFAULT_STATIC_QRIS, bad_amt)
        # Invalid fee combos
        with self.assertRaises(QrisError):
            static_to_dynamic(DEFAULT_STATIC_QRIS, 10_000, fee_type="fixed", fee_value=0)
        with self.assertRaises(QrisError):
            static_to_dynamic(DEFAULT_STATIC_QRIS, 10_000, fee_type="percent", fee_value=100)
        with self.assertRaises(QrisError):
            static_to_dynamic(DEFAULT_STATIC_QRIS, 10_000, fee_type="unknown")


class QrCodeEncoderTests(unittest.TestCase):
    def test_svg_and_png_render_cleanly(self):
        dyn = static_to_dynamic(DEFAULT_STATIC_QRIS, 65_000)
        svg = render_qr_svg(dyn, ec="M", border=4, size=240)
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn('shape-rendering="crispEdges"', svg)
        self.assertIn("<path ", svg)
        mat = encode_qr_matrix(dyn, ec="M")
        self.assertEqual(len(mat), len(mat[0]))
        png = render_qr_png(dyn, ec="M", border=4, scale=5)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    @unittest.skipUnless(shutil.which("zbarimg"), "zbarimg tidak terpasang")
    def test_generated_dynamic_qris_scans_identically_with_zbarimg(self):
        samples = [
            static_to_dynamic(DEFAULT_STATIC_QRIS, 15_000),
            static_to_dynamic(DEFAULT_STATIC_QRIS, 275_000, fee_type="fixed", fee_value=2500),
            static_to_dynamic(DEFAULT_STATIC_QRIS, 1_500_000, fee_type="percent", fee_value="0.7"),
            static_to_dynamic(DEFAULT_STATIC_QRIS, 49_500, reference_label="TP-TEST01"),
        ]
        for payload in samples:
            png = render_qr_png(payload, ec="M", border=4, scale=5)
            decoded = decode_qris_image(png)
            self.assertEqual(decoded, payload)


class QrisWebAndCheckoutIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        db_path = os.path.join(self._tmp.name, "qris_test.db")
        self.app = create_app({"TESTING": True, "DATABASE_PATH": db_path})
        self.client = self.app.test_client()

    def test_qris_converter_page_and_apis(self):
        page = self.client.get("/qris")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("Konverter QRIS Statis ke Dinamis", html)
        self.assertIn("NARARYA AHSAN RAJOINTAN,", html)
        self.assertIn("ID1026492013218", html)

        # Convert API
        res = self.client.post(
            "/qris/api/convert",
            json={"static_qris": DEFAULT_STATIC_QRIS, "amount": 123456, "fee_type": "fixed", "fee_value": 500},
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["parsed"]["amount"], "123456")
        self.assertEqual(data["parsed"]["fee_fixed"], "500")
        self.assertTrue(verify_crc(data["dynamic_qris"]))
        self.assertIn("<svg ", data["svg"])

        # Parse API rejects invalid payload
        bad_parse = self.client.post("/qris/api/parse", json={"payload": "https://evil.example"})
        self.assertEqual(bad_parse.status_code, 400)

        # Download PNG & SVG succeed for valid QRIS and reject arbitrary non-QRIS strings
        png_res = self.client.post("/qris/api/download.png", json={"payload": data["dynamic_qris"]})
        self.assertEqual(png_res.status_code, 200)
        self.assertEqual(png_res.mimetype, "image/png")
        self.assertTrue(png_res.data.startswith(b"\x89PNG\r\n\x1a\n"))

        svg_res = self.client.post("/qris/api/download.svg", json={"payload": data["dynamic_qris"]})
        self.assertEqual(svg_res.status_code, 200)
        self.assertEqual(svg_res.mimetype, "image/svg+xml")

        bad_dl = self.client.post("/qris/api/download.png", json={"payload": "https://phishing.example"})
        self.assertEqual(bad_dl.status_code, 400)

        if shutil.which("zbarimg"):
            up = self.client.post(
                "/qris/api/decode-image",
                data={"image": (io.BytesIO(png_res.data), "test_qris.png")},
                content_type="multipart/form-data",
            )
            self.assertEqual(up.status_code, 200)
            self.assertEqual(up.get_json()["payload"], data["dynamic_qris"])

    def test_checkout_and_profile_generate_real_dynamic_qris_with_owner_scoping(self):
        login_as(self.client, "pembeli@example.com")
        available = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        add_res = self.client.post(
            "/visualizer/api/cart",
            json={"venue_id": "xxi-regular", "seat_id": available.seat_id},
        )
        self.assertEqual(add_res.status_code, 201)

        # Checkout page SSR renders real dynamic QRIS SVG + merchant details
        chk_html = self.client.get("/checkout/").get_data(as_text=True)
        self.assertIn("NARARYA AHSAN RAJOINTAN,", chk_html)
        self.assertIn("ID1026492013218", chk_html)

        # Creating a pending QRIS order generates exact dynamic QRIS matching totals.total
        pend = self.client.post(
            "/checkout/pending",
            json={"mode": "ticket", "name": "Pembeli Satu", "email": "pembeli@example.com", "method": "qris"},
        )
        self.assertEqual(pend.status_code, 200)
        order = pend.get_json()["order"]
        total = order["totals"]["total"]
        self.assertTrue(verify_crc(order["qris_payload"]))
        parsed = parse_qris(order["qris_payload"], strict_crc=True)
        self.assertTrue(parsed.is_dynamic)
        self.assertEqual(parsed.amount, str(total))
        self.assertEqual(parsed.nmid, "ID1026492013218")

        # Owner can fetch dynamic QRIS SVG & PNG
        svg_resp = self.client.get(order["qris_svg_url"])
        self.assertEqual(svg_resp.status_code, 200)
        self.assertIn("<svg ", svg_resp.get_data(as_text=True))

        png_resp = self.client.get(order["qris_png_url"])
        self.assertEqual(png_resp.status_code, 200)
        self.assertTrue(png_resp.data.startswith(b"\x89PNG\r\n\x1a\n"))
        if shutil.which("zbarimg"):
            self.assertEqual(decode_qris_image(png_resp.data), order["qris_payload"])

        # Profile pending tab renders real QRIS metadata for the modal
        prof_html = self.client.get("/profile?tab=pending").get_data(as_text=True)
        self.assertIn(order["qris_payload"], prof_html)
        self.assertIn(order["qris_svg_url"], prof_html)

        # Different user cannot access this order's QRIS image (IDOR protection)
        other_client = self.app.test_client()
        login_as(other_client, "lain@example.com")
        self.assertEqual(other_client.get(order["qris_svg_url"]).status_code, 404)
        self.assertEqual(other_client.get(order["qris_png_url"]).status_code, 404)

    def test_checkout_ui_js_uses_defined_format_rupiah_and_reveals_panel_before_instructing(self):
        with open("app/static/js/checkout_ui.js", encoding="utf-8") as fh:
            js = fh.read()
        self.assertNotIn("rupiah(order.totals.total)", js)
        self.assertIn("formatRupiah(order.totals.total)", js)
        enter_fn = js.split("function enterInstructionStep", 1)[1].split("function setPayLoading", 1)[0]
        self.assertLess(enter_fn.index("instPanel.hidden = false;"), enter_fn.index("paymentStep = 'instructing';"))


if __name__ == "__main__":
    unittest.main()
