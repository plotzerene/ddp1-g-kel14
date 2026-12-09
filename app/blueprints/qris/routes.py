"""
Blueprint /qris — Interactive EMVCo QRIS Static-to-Dynamic Converter & Inspector API.
"""
from __future__ import annotations

import re
import shutil

from flask import Blueprint, Response, current_app, jsonify, render_template, request

from engines.qris import (
    QrisError,
    decode_qris_image,
    get_configured_static_qris,
    parse_qris,
    static_to_dynamic,
)
from engines.qrcode_svg import render_qr_png, render_qr_svg

qris_bp = Blueprint("qris", __name__, template_folder="templates")


def _safe_filename_slug(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", (name or "qris").strip()).strip("-")
    return cleaned[:40] or "qris"


@qris_bp.get("/qris", strict_slashes=False)
def converter():
    default_static = get_configured_static_qris(current_app.config)
    initial_amount = 50_000
    initial_dynamic = static_to_dynamic(default_static, initial_amount)
    initial_parsed = parse_qris(initial_dynamic, strict_crc=True)
    initial_svg = render_qr_svg(
        initial_dynamic,
        ec="M",
        border=4,
        size=240,
        aria_label=f"QRIS Dinamis {initial_parsed.merchant_name}",
    )
    return render_template(
        "qris/converter.html",
        step="qris",
        default_static_qris=default_static,
        initial_amount=initial_amount,
        initial_dynamic_qris=initial_dynamic,
        initial_parsed=initial_parsed.to_dict(),
        initial_svg=initial_svg,
        can_scan_image=bool(shutil.which("zbarimg")),
    )


@qris_bp.post("/qris/api/parse")
def api_parse():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = dict(request.form)
    payload = str(data.get("payload") or "").strip()
    try:
        parsed = parse_qris(payload, strict_crc=True)
    except QrisError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, parsed=parsed.to_dict())


@qris_bp.post("/qris/api/convert")
def api_convert():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = dict(request.form)
    static_qris = str(data.get("static_qris") or "").strip() or get_configured_static_qris(current_app.config)
    amount = data.get("amount")
    fee_type = data.get("fee_type")
    fee_value = data.get("fee_value")
    reference_label = data.get("reference_label")
    bill_number = data.get("bill_number")

    try:
        dynamic_qris = static_to_dynamic(
            static_qris,
            amount,
            fee_type=None if fee_type is None else str(fee_type),
            fee_value=fee_value,
            reference_label=None if not reference_label else str(reference_label),
            bill_number=None if not bill_number else str(bill_number),
        )
        parsed = parse_qris(dynamic_qris, strict_crc=True)
        svg = render_qr_svg(
            dynamic_qris,
            ec="M",
            border=4,
            size=240,
            aria_label=f"QRIS Dinamis {parsed.merchant_name}",
        )
    except QrisError as exc:
        return jsonify(ok=False, error=str(exc)), 400

    return jsonify(
        ok=True,
        dynamic_qris=dynamic_qris,
        parsed=parsed.to_dict(),
        svg=svg,
    )


@qris_bp.post("/qris/api/decode-image")
def api_decode_image():
    upload = request.files.get("image")
    if upload is None:
        return jsonify(ok=False, error="Pilih berkas gambar QRIS terlebih dahulu."), 400
    raw_bytes = upload.read()
    try:
        payload = decode_qris_image(raw_bytes)
        parsed = parse_qris(payload, strict_crc=True)
    except QrisError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, payload=payload, parsed=parsed.to_dict())


@qris_bp.post("/qris/api/download.<fmt>")
def api_download(fmt: str):
    if fmt not in ("png", "svg"):
        return jsonify(ok=False, error="Format unduhan harus png atau svg."), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = dict(request.form)
    payload = str(data.get("payload") or "").strip()
    try:
        # Strictly require a valid EMVCo QRIS payload (prevents arbitrary QR relay abuse).
        parsed = parse_qris(payload, strict_crc=True)
    except QrisError as exc:
        return jsonify(ok=False, error=str(exc)), 400

    slug = _safe_filename_slug(parsed.merchant_name)
    amt = parsed.amount or "static"
    filename = f"QRIS-{slug}-{amt}.{fmt}"
    if fmt == "png":
        body = render_qr_png(parsed.raw, ec="M", border=4, scale=7)
        mimetype = "image/png"
    else:
        body = render_qr_svg(
            parsed.raw,
            ec="M",
            border=4,
            size=320,
            aria_label=f"QRIS {parsed.merchant_name}",
        )
        mimetype = "image/svg+xml"

    resp = Response(body, mimetype=mimetype)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
