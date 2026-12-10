"""mailer.py — Pengirim email transaksional (SMTP produksi + outbox/logger lokal untuk dev & tes)."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

from flask import current_app, has_app_context

log = logging.getLogger(__name__)


def send_email(to_email: str, subject: str, body: str) -> bool:
    """Kirim email lewat SMTP bila `SMTP_HOST` dikonfigurasi; selain itu catat ke outbox dev/tes."""
    cfg = current_app.config if has_app_context() else {}
    smtp_host = str(cfg.get("SMTP_HOST") or os.environ.get("SMTP_HOST") or "").strip()
    smtp_from = str(cfg.get("SMTP_FROM") or os.environ.get("SMTP_FROM") or "noreply@titiket.com").strip()

    if has_app_context():
        outbox = current_app.config.setdefault("MAIL_OUTBOX", [])
        outbox.append({"to": to_email, "subject": subject, "body": body})

    if not smtp_host:
        log.info("MAIL (dev/outbox) to=%s subject=%r", to_email, subject)
        return False

    smtp_port = int(cfg.get("SMTP_PORT") or os.environ.get("SMTP_PORT") or 587)
    smtp_user = str(cfg.get("SMTP_USER") or os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = str(cfg.get("SMTP_PASS") or os.environ.get("SMTP_PASS") or "").strip()
    use_ssl = str(cfg.get("SMTP_USE_SSL") or os.environ.get("SMTP_USE_SSL") or "").lower() in ("1", "true", "yes")

    msg = EmailMessage()
    msg["From"] = smtp_from
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    if use_ssl:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10) as client:
            if smtp_user:
                client.login(smtp_user, smtp_pass)
            client.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as client:
            client.ehlo()
            try:
                client.starttls()
                client.ehlo()
            except smtplib.SMTPException:
                pass
            if smtp_user:
                client.login(smtp_user, smtp_pass)
            client.send_message(msg)
    return True


def send_password_reset_email(to_email: str, token: str) -> bool:
    """Kirim token reset kata sandi lewat email (tidak pernah dikembalikan di respons HTTP)."""
    subject = "Reset Kata Sandi Akun titiket.com"
    body = (
        "Halo,\n\n"
        "Kami menerima permintaan reset kata sandi untuk akun titiket.com kamu.\n"
        f"Kode / token reset (berlaku 15 menit): {token}\n\n"
        "Masukkan token tersebut pada form Reset Kata Sandi di aplikasi.\n"
        "Jika kamu tidak merasa meminta ini, abaikan email ini.\n"
    )
    return send_email(to_email, subject, body)
