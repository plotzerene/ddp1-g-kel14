"""cas_sso.py: verifikasi login SSO UI (CAS 2.0, https://sso.ui.ac.id/cas2).

Desain & prinsip:
1. Minimalisasi data: kita HANYA memeriksa apakah pengguna memiliki akun SSO UI yang sah
   (`<cas:authenticationSuccess><cas:user>`). Semua atribut lain dari CAS (`nama`, `npm`, `nip`,
   `kd_org`, `ldap_cn`, `peran_user`) sengaja diabaikan.
2. Kebijakan domain `service` SSO UI: `sso.ui.ac.id` hanya menerima `service` pada `localhost`
   atau domain `ui.ac.id` (`ui.ac.id` / `*.ui.ac.id`).
   - Lokal: gunakan `http://localhost:<port>/auth/callback/ui` (bukan `127.0.0.1`).
   - Produksi di dalam `*.ui.ac.id`: gunakan `https://<app>.ui.ac.id/auth/callback/ui`.
   - Produksi di luar `ui.ac.id` (mis. `https://titiket.com`): arahkan `SSO_UI_SERVICE_URL` ke
     relay ringan pada host `*.ui.ac.id` (lihat `/auth/sso/relay` dan `deploy/sso_ui_relay.py`).
     Relay hanya meneruskan `?ticket=...` ke aplikasi utama; validasi tiket tetap dilakukan
     langsung oleh server aplikasi utama ke `sso.ui.ac.id/cas2/serviceValidate`.
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit, urlunsplit

import requests

CAS_BASE = "https://sso.ui.ac.id/cas2"
CAS_LOGIN_URL = f"{CAS_BASE}/login"
CAS_LOGOUT_URL = f"{CAS_BASE}/logout"
CAS_VALIDATE_URL = f"{CAS_BASE}/serviceValidate"

MAX_TICKET_LENGTH = 512
MAX_RESPONSE_BYTES = 64 * 1024

_USERNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_TICKET_RE = re.compile(r"^[A-Za-z0-9._-]{1,512}$")

log = logging.getLogger(__name__)


class CasError(Exception):
    """Login SSO UI gagal. Pesannya aman ditampilkan ke pengguna.

    `upstream` bernilai True bila penyebabnya sso.ui.ac.id tidak bisa dihubungi atau menjawab
    tidak normal (bukan kesalahan pengguna), sehingga pemanggil dapat memakai HTTP 502.
    """

    def __init__(self, message: str, *, upstream: bool = False) -> None:
        super().__init__(message)
        self.upstream = upstream


class InvalidServiceUrlError(CasError):
    """Alamat `service` tidak memenuhi kebijakan domain SSO UI (`localhost` atau `*.ui.ac.id`)."""


@dataclass(frozen=True)
class CasIdentity:
    """Identitas minimal yang diambil dari CAS: hanya username akun SSO UI."""

    username: str  # username SSO UI, misalnya "budi.santoso"


def is_allowed_service_url(url: str) -> bool:
    """True bila `url` valid untuk parameter `service` SSO UI (`localhost` atau `https://*.ui.ac.id`)."""
    raw = (url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    parts = urlsplit(raw)
    if parts.fragment or parts.username or parts.password:
        return False
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if host == "localhost":
        return scheme in ("http", "https")
    if host == "ui.ac.id" or host.endswith(".ui.ac.id"):
        return scheme == "https"
    return False


def validate_service_url(url: str) -> str:
    """Validasi dan kembalikan `service_url` bersih; lempar `InvalidServiceUrlError` bila ditolak."""
    clean = (url or "").strip()
    if not is_allowed_service_url(clean):
        raise InvalidServiceUrlError(
            "Alamat service SSO UI harus berada di localhost (pengembangan) atau https://*.ui.ac.id "
            "(atau gunakan relay *.ui.ac.id untuk domain eksternal)."
        )
    return clean


def rewrite_loopback_to_localhost(url: str) -> str | None:
    """Ubah `127.0.0.1` / `::1` ke `localhost` agar kompatibel dengan whitelist SSO UI & cookie sesi."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in ("127.0.0.1", "::1"):
        return None
    netloc = f"localhost:{parts.port}" if parts.port else "localhost"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def is_valid_ticket_format(ticket: str | None) -> bool:
    clean = (ticket or "").strip()
    return bool(clean) and len(clean) <= MAX_TICKET_LENGTH and bool(_TICKET_RE.fullmatch(clean))


def login_url(service_url: str, *, renew: bool = False) -> str:
    """Alamat login CAS yang akan mengembalikan pengguna ke `service_url`."""
    validated = validate_service_url(service_url)
    params = {"service": validated}
    if renew:
        params["renew"] = "true"
    return f"{CAS_LOGIN_URL}?{urlencode(params)}"


def logout_url(redirect_url: str | None = None) -> str:
    """Alamat Single Sign-Out CAS UI."""
    if not redirect_url:
        return CAS_LOGOUT_URL
    clean = redirect_url.strip()
    return f"{CAS_LOGOUT_URL}?{urlencode({'url': clean, 'service': clean})}"


def _local(tag: str) -> str:
    """Nama elemen tanpa namespace: '{http://www.yale.edu/tp/cas}user' -> 'user'."""
    return tag.rsplit("}", 1)[-1]


def _child(parent: ET.Element | None, name: str) -> ET.Element | None:
    if parent is None:
        return None
    for element in parent:
        if _local(element.tag) == name:
            return element
    return None


def _text(element: ET.Element | None) -> str:
    return (element.text or "").strip() if element is not None else ""


def validate_ticket(
    ticket: str,
    service_url: str,
    *,
    timeout: float = 10,
) -> CasIdentity:
    """Validasi tiket sekali pakai ke sso.ui.ac.id. Hanya memeriksa `<cas:user>` dan mengabaikan atribut lain."""
    clean_service = validate_service_url(service_url)
    clean_ticket = (ticket or "").strip()
    if not is_valid_ticket_format(clean_ticket):
        raise CasError("Tiket SSO UI tidak ditemukan atau formatnya tidak valid. Coba masuk lagi.")

    try:
        response = requests.get(
            CAS_VALIDATE_URL,
            params={"service": clean_service, "ticket": clean_ticket},
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/xml, text/xml, */*",
            },
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise CasError("Tidak dapat menghubungi SSO UI. Coba lagi sebentar lagi.", upstream=True) from exc

    if response.status_code != 200:
        log.warning("CAS serviceValidate mengembalikan HTTP %s", response.status_code)
        raise CasError("SSO UI sedang bermasalah. Coba lagi sebentar lagi.", upstream=True)

    raw_body = response.content or b""
    if len(raw_body) > MAX_RESPONSE_BYTES:
        log.warning("Respons CAS melebihi batas ukuran (%d bytes)", len(raw_body))
        raise CasError("Jawaban SSO UI tidak dapat dibaca.", upstream=True)

    try:
        root = ET.fromstring(raw_body.strip())
    except ET.ParseError as exc:
        raise CasError("Jawaban SSO UI tidak dapat dibaca.", upstream=True) from exc

    if _local(root.tag) != "serviceResponse":
        raise CasError("Jawaban SSO UI tidak dapat dibaca.", upstream=True)

    success = _child(root, "authenticationSuccess")
    if success is None:
        failure = _child(root, "authenticationFailure")
        failure_code = failure.attrib.get("code", "UNKNOWN") if failure is not None else "NO_SUCCESS"
        log.info("CAS authenticationFailure: code=%s", failure_code)
        raise CasError("Login SSO UI ditolak atau tiketnya sudah kedaluwarsa. Coba masuk lagi.")

    username = _text(_child(success, "user"))
    if not _USERNAME_RE.fullmatch(username):
        raise CasError("Jawaban SSO UI tidak memuat username yang valid.", upstream=True)

    return CasIdentity(username=username)
