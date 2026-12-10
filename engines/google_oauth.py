"""google_oauth.py: login Google OAuth 2.0 + OpenID Connect + PKCE (S256) tanpa dependensi tambahan.

Desain & prinsip (selaras dengan cas_sso.py):
1. Minimalisasi data yang konsisten dengan SSO UI: kita hanya meminta scope `openid email profile`
   dan hanya membaca `sub` (ID stabil akun Google), `email` (wajib `email_verified=true`), serta
   `name` untuk tampilan profil. Foto profil, `hd`, `locale`, `access_token`, dan `refresh_token`
   sengaja diabaikan / tidak disimpan.
2. Keamanan standar OAuth 2.0 / OIDC:
   - PKCE (`S256`) mencegah intersepsi authorization code.
   - `state` acak tersimpan di sesi (+ TTL 10 menit) mencegah Login-CSRF.
   - `nonce` acak diverifikasi terhadap `id_token` mencegah replay.
   - Pertukaran `code -> id_token` dilakukan langsung server-ke-server melalui TLS ke
     `https://oauth2.googleapis.com/token` dengan validasi klaim `iss`, `aud`, `exp`, `iat`,
     `nonce`, `sub`, `email`, dan `email_verified`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit, urlunsplit

import requests

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
VALID_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

MAX_CODE_LENGTH = 2048
MAX_RESPONSE_BYTES = 64 * 1024
CLOCK_SKEW_SECONDS = 30

_SUB_RE = re.compile(r"^[\x21-\x7E]{1,255}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME_LENGTH = 80

log = logging.getLogger(__name__)


class GoogleOAuthError(Exception):
    """Login Google gagal. Pesannya aman ditampilkan ke pengguna."""

    def __init__(self, message: str, *, upstream: bool = False) -> None:
        super().__init__(message)
        self.upstream = upstream


class GoogleConfigError(GoogleOAuthError):
    """Konfigurasi GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET belum diisi atau tidak valid."""


@dataclass(frozen=True)
class GoogleIdentity:
    """Identitas Google OIDC: subject ID stabil (`sub`), email terverifikasi, dan nama tampilan."""

    sub: str
    email: str
    name: str


def rewrite_loopback_to_localhost(url: str) -> str | None:
    """Ubah `127.0.0.1` / `::1` ke `localhost` agar cookie sesi & redirect URI selalu konsisten."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in ("127.0.0.1", "::1"):
        return None
    netloc = f"localhost:{parts.port}" if parts.port else "localhost"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def validate_redirect_uri(url: str) -> str:
    """Pastikan redirect URI valid (`http(s)://localhost...` saat lokal, `https://...` di produksi)."""
    clean = (url or "").strip()
    if not clean or any(ch.isspace() for ch in clean):
        raise GoogleConfigError("GOOGLE_REDIRECT_URI tidak valid.")
    parts = urlsplit(clean)
    if parts.fragment or parts.username or parts.password:
        raise GoogleConfigError("GOOGLE_REDIRECT_URI tidak boleh memuat fragmen atau kredensial.")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        raise GoogleConfigError("GOOGLE_REDIRECT_URI harus menyertakan host.")
    if host in ("localhost", "127.0.0.1", "::1"):
        if scheme not in ("http", "https"):
            raise GoogleConfigError("GOOGLE_REDIRECT_URI lokal harus memakai http atau https.")
        return clean
    if scheme != "https":
        raise GoogleConfigError("GOOGLE_REDIRECT_URI produksi wajib memakai HTTPS.")
    return clean


def generate_pkce_pair() -> tuple[str, str]:
    """Hasilkan pasangan `(code_verifier, code_challenge)` dengan metode PKCE S256 (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorization_url(
    client_id: str,
    redirect_uri: str,
    *,
    state: str,
    nonce: str,
    code_challenge: str,
    prompt: str = "select_account",
) -> str:
    """Bangun URL OAuth 2.0 Google dengan scope `openid email profile` dan PKCE S256."""
    cid = (client_id or "").strip()
    if not cid:
        raise GoogleConfigError("GOOGLE_CLIENT_ID belum dikonfigurasi.")
    clean_redirect = validate_redirect_uri(redirect_uri)
    params = {
        "client_id": cid,
        "redirect_uri": clean_redirect,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": prompt,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def _decode_jwt_payload(id_token: str) -> dict:
    """Dekode payload JWT (`header.payload.sig`) tanpa menyentuh signature karena diterima langsung via TLS dari Google."""
    parts = (id_token or "").split(".")
    if len(parts) != 3 or not parts[1]:
        raise GoogleOAuthError("Format id_token Google tidak valid.", upstream=True)
    segment = parts[1]
    padded = segment + "=" * (-len(segment) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise GoogleOAuthError("Gagal membaca payload id_token Google.", upstream=True) from exc
    if not isinstance(claims, dict):
        raise GoogleOAuthError("Payload id_token Google tidak valid.", upstream=True)
    return claims


def _resolve_display_name(claims: dict, email: str) -> str:
    raw = str(claims.get("name") or "").strip()
    if not raw:
        given = str(claims.get("given_name") or "").strip()
        family = str(claims.get("family_name") or "").strip()
        raw = f"{given} {family}".strip()
    if not raw:
        local_part = email.split("@", 1)[0]
        raw = re.sub(r"[._-]+", " ", local_part).title()
    collapsed = " ".join(raw.split())
    return collapsed[:MAX_NAME_LENGTH] or "Pengguna Google"


def validate_id_token_claims(
    id_token: str,
    *,
    client_id: str,
    expected_nonce: str,
    now: float | None = None,
) -> GoogleIdentity:
    """Validasi klaim wajib OIDC (`iss`, `aud`, `exp`, `iat`, `nonce`, `sub`, `email`, `email_verified`)."""
    claims = _decode_jwt_payload(id_token)
    ts = time.time() if now is None else float(now)

    iss = str(claims.get("iss") or "")
    if iss not in VALID_ISSUERS:
        raise GoogleOAuthError("Issuer token Google tidak valid.", upstream=True)

    aud = claims.get("aud")
    aud_ok = False
    if isinstance(aud, str):
        aud_ok = hmac.compare_digest(aud, client_id)
    elif isinstance(aud, list):
        azp = str(claims.get("azp") or "")
        aud_ok = any(isinstance(item, str) and hmac.compare_digest(item, client_id) for item in aud) and (
            not azp or hmac.compare_digest(azp, client_id)
        )
    if not aud_ok:
        raise GoogleOAuthError("Audience token Google tidak cocok dengan aplikasi ini.", upstream=True)

    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or ts > float(exp) + CLOCK_SKEW_SECONDS:
        raise GoogleOAuthError("Token Google sudah kedaluwarsa. Coba masuk lagi.")

    iat = claims.get("iat")
    if iat is not None and (not isinstance(iat, (int, float)) or float(iat) > ts + 300):
        raise GoogleOAuthError("Waktu terbit token Google tidak valid.", upstream=True)

    token_nonce = str(claims.get("nonce") or "")
    if not expected_nonce or not token_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
        raise GoogleOAuthError("Validasi nonce Google gagal. Coba masuk lagi.")

    sub = str(claims.get("sub") or "").strip()
    if not _SUB_RE.fullmatch(sub):
        raise GoogleOAuthError("Identitas akun Google (`sub`) tidak valid.", upstream=True)

    email = str(claims.get("email") or "").strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        raise GoogleOAuthError("Email akun Google tidak ditemukan atau tidak valid.", upstream=True)

    if claims.get("email_verified") is not True:
        raise GoogleOAuthError("Email akun Google belum terverifikasi. Verifikasi email di Google terlebih dahulu.")

    name = _resolve_display_name(claims, email)
    return GoogleIdentity(sub=sub, email=email, name=name)


def exchange_code_for_identity(
    code: str,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code_verifier: str,
    expected_nonce: str,
    timeout: float = 10,
) -> GoogleIdentity:
    """Tukarkan authorization `code` ke endpoint token Google lalu ambil `sub`, `email`, & `name` dari `id_token`."""
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    if not cid or not csec:
        raise GoogleConfigError("GOOGLE_CLIENT_ID atau GOOGLE_CLIENT_SECRET belum dikonfigurasi.")
    clean_redirect = validate_redirect_uri(redirect_uri)

    clean_code = (code or "").strip()
    if not clean_code or len(clean_code) > MAX_CODE_LENGTH:
        raise GoogleOAuthError("Kode otorisasi Google tidak ditemukan atau tidak valid. Coba masuk lagi.")

    try:
        response = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": clean_code,
                "client_id": cid,
                "client_secret": csec,
                "redirect_uri": clean_redirect,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise GoogleOAuthError(
            "Tidak dapat menghubungi layanan login Google. Coba lagi sebentar lagi.",
            upstream=True,
        ) from exc

    raw_body = response.content or b""
    if len(raw_body) > MAX_RESPONSE_BYTES:
        log.warning("Respons token Google melebihi batas ukuran (%d bytes)", len(raw_body))
        raise GoogleOAuthError("Jawaban dari Google tidak dapat dibaca.", upstream=True)

    if response.status_code != 200:
        log.warning("Google token endpoint mengembalikan HTTP %s", response.status_code)
        if 400 <= response.status_code < 500:
            raise GoogleOAuthError("Kode login Google ditolak atau sudah kedaluwarsa. Coba masuk lagi.")
        raise GoogleOAuthError("Layanan login Google sedang bermasalah. Coba lagi sebentar lagi.", upstream=True)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise GoogleOAuthError("Jawaban JSON dari Google tidak valid.", upstream=True) from exc

    if not isinstance(payload, dict) or not payload.get("id_token"):
        raise GoogleOAuthError("Jawaban Google tidak menyertakan id_token OpenID.", upstream=True)

    # Hanya verifikasi `id_token` & ambil `sub`, `email`, `name`; access_token / refresh_token tidak disimpan.
    return validate_id_token_claims(
        str(payload["id_token"]),
        client_id=cid,
        expected_nonce=expected_nonce,
    )
