"""Pembantu tes autentikasi: login akun biasa dan login SSO UI dengan CAS palsu (tanpa jaringan)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

CAS_SUCCESS_XML = """<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
  <cas:authenticationSuccess>
    <cas:user>{user}</cas:user>
    <cas:attributes>
      <cas:ldap_cn>Nama Lengkap Dummy</cas:ldap_cn>
      <cas:kd_org>01.00.12.01</cas:kd_org>
      <cas:peran_user>mahasiswa</cas:peran_user>
      <cas:nama>Nama Lengkap Dummy</cas:nama>
      <cas:npm>2306123456</cas:npm>
    </cas:attributes>
  </cas:authenticationSuccess>
</cas:serviceResponse>"""

CAS_FAILURE_XML = """<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
  <cas:authenticationFailure code="INVALID_TICKET">Ticket not recognized</cas:authenticationFailure>
</cas:serviceResponse>"""


def cas_response(xml: str, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.content = xml.encode("utf-8")
    return resp


def login_as(client, email: str = "penguji@example.com", password: str = "password123"):
    """Daftar (diabaikan bila email sudah ada) lalu masuk dengan email + kata sandi."""
    client.post("/auth/register", json={"email": email, "password": password, "full_name": email.split("@")[0].title()})
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp


def login_via_sso(client, username: str = "budi", next_path: str = "/home"):
    """Jalankan alur lengkap /auth/sso/login -> /auth/callback/ui dengan jawaban CAS palsu."""
    init_resp = client.get(f"/auth/sso/login?next={next_path}", base_url="http://localhost:5000")
    assert init_resp.status_code == 302, init_resp.get_data(as_text=True)
    with patch("engines.cas_sso.requests.get", return_value=cas_response(CAS_SUCCESS_XML.format(user=username))):
        resp = client.get("/auth/callback/ui?ticket=ST-test-1", base_url="http://localhost:5000")
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return resp
