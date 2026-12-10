"""turso_client.py — Driver Turso (libSQL) untuk titiket.com.

Mendukung tiga mode lewat satu antarmuka DB-API yang kompatibel dengan `sqlite3.Row`:
1. `sqlite`        — SQLite lokal WAL (default pengembangan & pengujian terisolasi).
2. `turso-http`    — Turso Cloud langsung lewat Hrana HTTP v2 Pipeline (`POST /v2/pipeline`)
                     dengan connection pooling `requests.Session`, stateful transaction `baton`,
                     dan batching DDL / `executemany` dalam satu HTTP round-trip.
3. `turso-replica` — Embedded Replica lokal yang tersinkron ke Turso Cloud lewat paket resmi `libsql`
                     (aktifkan dengan `TURSO_EMBEDDED_REPLICA=1`).
"""
from __future__ import annotations

import base64
import logging
import math
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter

log = logging.getLogger(__name__)

TURSO_URL_SCHEMES = ("libsql", "https", "http", "wss", "ws")
LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class DatabaseError(sqlite3.Error):
    """Kesalahan database terpadu (mewarisi sqlite3.Error agar kompatibel lintas modul)."""


class IntegrityError(DatabaseError, sqlite3.IntegrityError):
    """Pelanggaran constraint (UNIQUE, PRIMARY KEY, FOREIGN KEY, NOT NULL, CHECK)."""


class TursoConfigError(DatabaseError):
    """Konfigurasi TURSO_DATABASE_URL / TURSO_AUTH_TOKEN tidak lengkap atau tidak valid."""


class DbRow:
    """Baris hasil kueri kompatibel `sqlite3.Row` (mendukung `row['col']`, `row[0]`, `row.keys()`)."""

    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        self._columns = tuple(str(c) for c in columns)
        self._values = tuple(values)
        self._index = {col: idx for idx, col in enumerate(self._columns)}

    def keys(self) -> tuple[str, ...]:
        return self._columns

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __contains__(self, item: object) -> bool:
        return item in self._values

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        if isinstance(key, str):
            idx = self._index.get(key)
            if idx is not None:
                return self._values[idx]
            lowered = key.lower()
            for col, col_idx in self._index.items():
                if col.lower() == lowered:
                    return self._values[col_idx]
            raise IndexError(f"No item with that key: {key!r}")
        raise TypeError(f"Row indices must be integers, slices, or str, not {type(key).__name__}")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, DbRow):
            return self._columns == other._columns and self._values == other._values
        if isinstance(other, tuple):
            return self._values == other
        return NotImplemented

    def __repr__(self) -> str:
        pairs = ", ".join(f"{c}={v!r}" for c, v in zip(self._columns, self._values))
        return f"DbRow({pairs})"


@dataclass(frozen=True)
class DatabaseConfig:
    """Konfigurasi target database yang aman dicatat di log (auth_token disembunyikan dari repr)."""

    backend: str  # "sqlite" | "turso-http" | "turso-replica"
    local_path: str = ""
    turso_url: str = ""
    http_endpoint: str = ""
    auth_token: str = field(default="", repr=False)
    sync_interval: float | None = None
    timeout: float = 15.0

    @property
    def is_turso(self) -> bool:
        return self.backend in ("turso-http", "turso-replica")

    @property
    def is_remote_http(self) -> bool:
        return self.backend == "turso-http"

    @property
    def cache_key(self) -> str:
        if self.backend == "sqlite":
            return f"sqlite:{os.path.abspath(self.local_path) if self.local_path != ':memory:' else ':memory:'}"
        if self.backend == "turso-replica":
            return f"turso-replica:{os.path.abspath(self.local_path)}|{self.turso_url}"
        return f"turso-http:{self.http_endpoint}"

    @property
    def redacted_target(self) -> str:
        if self.backend == "sqlite":
            return self.local_path
        if self.backend == "turso-replica":
            return f"{self.turso_url} (replica: {self.local_path})"
        return self.turso_url or self.http_endpoint


def is_turso_url(value: str | None) -> bool:
    raw = str(value or "").strip()
    if "://" not in raw:
        return False
    scheme = raw.split("://", 1)[0].lower()
    return scheme in TURSO_URL_SCHEMES


def normalize_turso_http_endpoint(raw_url: str) -> str:
    """Ubah `libsql://` / `https://` / `http://localhost:...` menjadi endpoint `/v2/pipeline`."""
    clean = (raw_url or "").strip()
    if not clean or any(ch.isspace() for ch in clean):
        raise TursoConfigError("TURSO_DATABASE_URL kosong atau tidak valid.")
    parts = urlsplit(clean)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in TURSO_URL_SCHEMES or not host:
        raise TursoConfigError(
            "TURSO_DATABASE_URL harus diawali libsql:// atau https:// (contoh: libsql://<db>-<org>.turso.io)."
        )
    if parts.username or parts.password or parts.fragment:
        raise TursoConfigError("TURSO_DATABASE_URL tidak boleh menyertakan kredensial atau fragmen URL.")
    if scheme in ("http", "ws") and host not in LOCAL_HTTP_HOSTS:
        raise TursoConfigError("Koneksi Turso jarak jauh wajib memakai TLS (libsql:// atau https://).")

    http_scheme = "http" if scheme in ("http", "ws") else "https"
    base_path = parts.path.rstrip("/")
    if base_path.endswith("/v2/pipeline"):
        pipeline_path = base_path
    elif base_path.endswith("/v3/pipeline"):
        pipeline_path = base_path[: -len("/v3/pipeline")] + "/v2/pipeline"
    else:
        pipeline_path = f"{base_path}/v2/pipeline"
    return urlunsplit((http_scheme, parts.netloc, pipeline_path, "", ""))


def normalize_turso_sync_url(raw_url: str) -> str:
    """Normalisasi URL sync untuk Embedded Replica `libsql`."""
    clean = (raw_url or "").strip()
    normalize_turso_http_endpoint(clean)  # validasi host, skema, & keamanan URL
    parts = urlsplit(clean)
    scheme = parts.scheme.lower()
    if scheme == "wss":
        scheme = "libsql"
    elif scheme == "ws":
        scheme = "http"
    base_path = parts.path.rstrip("/")
    for suffix in ("/v2/pipeline", "/v3/pipeline"):
        if base_path.endswith(suffix):
            base_path = base_path[: -len(suffix)]
    return urlunsplit((scheme, parts.netloc, base_path, "", ""))


def build_turso_config(
    turso_url: str,
    auth_token: str = "",
    *,
    embedded_replica: bool = False,
    local_path: str = "",
    sync_interval: float | None = None,
    timeout: float = 15.0,
) -> DatabaseConfig:
    """Validasi dan bangun `DatabaseConfig` untuk Turso HTTP atau Embedded Replica."""
    clean_url = (turso_url or "").strip()
    clean_token = (auth_token or "").strip()
    http_endpoint = normalize_turso_http_endpoint(clean_url)
    host = (urlsplit(http_endpoint).hostname or "").lower()

    if host.endswith(".turso.io") and not clean_token:
        raise TursoConfigError(
            "TURSO_AUTH_TOKEN wajib diisi saat terhubung ke Turso Cloud (*.turso.io)."
        )

    if embedded_replica:
        replica_path = (local_path or "").strip() or os.path.join("instance", "titiket_turso_replica.db")
        if replica_path == ":memory:":
            raise TursoConfigError("Embedded replica Turso memerlukan path file lokal, bukan :memory:.")
        return DatabaseConfig(
            backend="turso-replica",
            local_path=replica_path,
            turso_url=normalize_turso_sync_url(clean_url),
            http_endpoint=http_endpoint,
            auth_token=clean_token,
            sync_interval=sync_interval,
            timeout=timeout,
        )

    return DatabaseConfig(
        backend="turso-http",
        local_path="",
        turso_url=clean_url,
        http_endpoint=http_endpoint,
        auth_token=clean_token,
        timeout=timeout,
    )


def _is_constraint_error(message: str, code: str = "") -> bool:
    upper_code = (code or "").upper()
    if upper_code.startswith("SQLITE_CONSTRAINT"):
        return True
    upper_msg = (message or "").upper()
    return any(
        needle in upper_msg
        for needle in (
            "UNIQUE CONSTRAINT FAILED",
            "PRIMARY KEY CONSTRAINT",
            "FOREIGN KEY CONSTRAINT FAILED",
            "NOT NULL CONSTRAINT FAILED",
            "CHECK CONSTRAINT FAILED",
            "SQLITE_CONSTRAINT",
        )
    )


def _raise_mapped_error(message: str, code: str = "") -> None:
    detail = f"{code}: {message}" if code and code not in message else (message or "Kesalahan database Turso.")
    if _is_constraint_error(message, code):
        raise IntegrityError(detail)
    raise DatabaseError(detail)


def _encode_hrana_value(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise DatabaseError("Nilai float NaN/Infinity tidak didukung oleh Turso Hrana.")
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii")}
    return {"type": "text", "value": str(value)}


def _decode_hrana_value(raw: Any) -> Any:
    if raw is None or not isinstance(raw, dict):
        return raw
    vtype = raw.get("type")
    if vtype == "null":
        return None
    if vtype == "integer":
        val = raw.get("value")
        return int(val) if val is not None else None
    if vtype == "float":
        val = raw.get("value")
        return float(val) if val is not None else None
    if vtype == "text":
        return str(raw.get("value", ""))
    if vtype == "blob":
        b64 = raw.get("base64")
        return base64.b64decode(b64.encode("ascii")) if isinstance(b64, str) else b""
    return raw.get("value")


def _build_hrana_stmt(sql: str, params: Any = ()) -> dict[str, Any]:
    stmt: dict[str, Any] = {"sql": sql}
    if not params:
        return stmt
    if isinstance(params, Mapping):
        stmt["named_args"] = [
            {"name": str(k).lstrip(":@$"), "value": _encode_hrana_value(v)}
            for k, v in params.items()
        ]
    else:
        stmt["args"] = [_encode_hrana_value(v) for v in params]
    return stmt


# Pool HTTP global ber-thread-safe agar TLS & TCP keep-alive dipakai ulang ke Turso Cloud.
_HTTP_SESSION_LOCK = threading.Lock()
_HTTP_SESSIONS: dict[str, requests.Session] = {}


def _get_http_session(origin_key: str) -> requests.Session:
    with _HTTP_SESSION_LOCK:
        sess = _HTTP_SESSIONS.get(origin_key)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _HTTP_SESSIONS[origin_key] = sess
        return sess


class HranaHttpCursor:
    """Cursor kompatibel DB-API 2.0 hasil eksekusi Turso Hrana HTTP v2."""

    def __init__(self, connection: "HranaHttpConnection") -> None:
        self._conn = connection
        self._rows: list[DbRow] = []
        self._pos = 0
        self.description: tuple[tuple[Any, ...], ...] | None = None
        self.rowcount: int = -1
        self.lastrowid: int | None = None

    def _populate(self, result: Mapping[str, Any]) -> "HranaHttpCursor":
        cols_meta = result.get("cols") or []
        col_names = [str(c.get("name") or f"col{i}") for i, c in enumerate(cols_meta)]
        self.description = (
            tuple((name, None, None, None, None, None, None) for name in col_names)
            if col_names
            else None
        )
        raw_rows = result.get("rows") or []
        self._rows = [
            DbRow(col_names, [_decode_hrana_value(cell) for cell in row])
            for row in raw_rows
        ]
        self._pos = 0
        affected = result.get("affected_row_count")
        self.rowcount = int(affected) if affected is not None else -1
        last_id = result.get("last_insert_rowid")
        self.lastrowid = int(last_id) if last_id is not None else None
        return self

    def execute(self, sql: str, params: Any = ()) -> "HranaHttpCursor":
        result = self._conn._execute_single(sql, params)
        return self._populate(result)

    def executemany(self, sql: str, seq_of_params: Sequence[Any]) -> "HranaHttpCursor":
        result = self._conn._execute_many(sql, seq_of_params)
        return self._populate(result)

    def fetchone(self) -> DbRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: int = 1) -> list[DbRow]:
        n = max(0, int(size))
        chunk = self._rows[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def fetchall(self) -> list[DbRow]:
        rest = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rest

    def close(self) -> None:
        self._rows = []
        self._pos = 0


class HranaHttpConnection:
    """Koneksi stateful Turso Hrana HTTP v2 (`POST /v2/pipeline`) dengan dukungan transaksi `baton`."""

    def __init__(self, config: DatabaseConfig) -> None:
        self.config = config
        self._endpoint = config.http_endpoint
        self._origin = urlsplit(self._endpoint).netloc
        self._session = _get_http_session(self._origin)
        self._baton: str | None = None
        self._closed = False
        self._in_transaction = False

    def cursor(self) -> HranaHttpCursor:
        return HranaHttpCursor(self)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.config.auth_token:
            headers["Authorization"] = f"Bearer {self.config.auth_token}"
        return headers

    def _send_pipeline(self, requests_list: list[dict[str, Any]], *, allow_retry: bool = False) -> list[dict[str, Any]]:
        if self._closed:
            raise DatabaseError("Koneksi Turso sudah ditutup.")
        payload = {"baton": self._baton, "requests": requests_list}
        attempts = 2 if (allow_retry and not self._in_transaction and self._baton is None) else 1
        last_exc: Exception | None = None

        for attempt in range(attempts):
            try:
                resp = self._session.post(
                    self._endpoint,
                    json=payload,
                    headers=self._headers(),
                    timeout=self.config.timeout,
                )
            except requests.RequestException as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    continue
                raise DatabaseError(f"Gagal menghubungi Turso ({self.config.redacted_target}): {exc}") from exc

            if resp.status_code in (502, 503, 504) and attempt + 1 < attempts:
                continue
            if resp.status_code == 401 or resp.status_code == 403:
                raise TursoConfigError("Otorisasi Turso ditolak (HTTP 401/403). Periksa TURSO_AUTH_TOKEN.")
            if resp.status_code != 200:
                snippet = (resp.text or "").strip()[:240]
                raise DatabaseError(f"Turso mengembalikan HTTP {resp.status_code}: {snippet}")

            try:
                data = resp.json()
            except ValueError as exc:
                raise DatabaseError("Respons JSON dari Turso tidak valid.") from exc

            self._baton = data.get("baton")
            sticky_base = data.get("base_url")
            if isinstance(sticky_base, str) and sticky_base.strip():
                try:
                    self._endpoint = normalize_turso_http_endpoint(sticky_base)
                except TursoConfigError:
                    pass

            results = data.get("results")
            if not isinstance(results, list):
                raise DatabaseError("Format hasil pipeline Turso tidak valid.")
            return results

        raise DatabaseError(f"Gagal menghubungi Turso: {last_exc}")

    def _execute_single(self, sql: str, params: Any = ()) -> Mapping[str, Any]:
        clean_sql = (sql or "").strip()
        upper = clean_sql.upper()
        # Abaikan PRAGMA khusus file lokal (WAL/synchronous/busy_timeout) di Turso Cloud remote.
        if upper.startswith("PRAGMA "):
            pragma_name = upper[7:].split("=")[0].split("(")[0].strip().rstrip(";")
            if pragma_name in ("JOURNAL_MODE", "SYNCHRONOUS", "BUSY_TIMEOUT"):
                return {"cols": [], "rows": [], "affected_row_count": 0, "last_insert_rowid": None}

        is_read_only = upper.startswith(("SELECT ", "WITH ", "EXPLAIN "))
        if upper.startswith("BEGIN"):
            self._in_transaction = True

        stmt = _build_hrana_stmt(clean_sql, params)
        results = self._send_pipeline([{"type": "execute", "stmt": stmt}], allow_retry=is_read_only)
        entry = results[0] if results else {}
        if entry.get("type") == "error":
            err = entry.get("error") or {}
            _raise_mapped_error(str(err.get("message") or "Kueri Turso gagal."), str(err.get("code") or ""))

        if upper.startswith(("COMMIT", "ROLLBACK")):
            self._in_transaction = False

        response = entry.get("response") or {}
        return response.get("result") or {}

    def _execute_many(self, sql: str, seq_of_params: Sequence[Any]) -> Mapping[str, Any]:
        params_list = list(seq_of_params)
        if not params_list:
            return {"cols": [], "rows": [], "affected_row_count": 0, "last_insert_rowid": None}
        reqs = [{"type": "execute", "stmt": _build_hrana_stmt(sql, p)} for p in params_list]
        results = self._send_pipeline(reqs, allow_retry=False)
        total_affected = 0
        last_rowid: int | None = None
        for entry in results:
            if entry.get("type") == "error":
                err = entry.get("error") or {}
                _raise_mapped_error(str(err.get("message") or "Batch Turso gagal."), str(err.get("code") or ""))
            res = (entry.get("response") or {}).get("result") or {}
            total_affected += int(res.get("affected_row_count") or 0)
            if res.get("last_insert_rowid") is not None:
                last_rowid = int(res["last_insert_rowid"])
        return {"cols": [], "rows": [], "affected_row_count": total_affected, "last_insert_rowid": last_rowid}

    def execute_batch(self, statements: Sequence[str]) -> None:
        """Jalankan banyak pernyataan DDL/SQL tanpa parameter dalam SATU permintaan HTTP pipeline."""
        clean = [s.strip() for s in statements if s and s.strip()]
        if not clean:
            return
        reqs = [{"type": "execute", "stmt": {"sql": s}} for s in clean]
        results = self._send_pipeline(reqs, allow_retry=False)
        for entry in results:
            if entry.get("type") == "error":
                err = entry.get("error") or {}
                _raise_mapped_error(str(err.get("message") or "Batch DDL Turso gagal."), str(err.get("code") or ""))

    def execute(self, sql: str, params: Any = ()) -> HranaHttpCursor:
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Sequence[Any]) -> HranaHttpCursor:
        return self.cursor().executemany(sql, seq_of_params)

    def commit(self) -> None:
        if self._in_transaction:
            self._execute_single("COMMIT;")

    def rollback(self) -> None:
        if self._in_transaction:
            self._execute_single("ROLLBACK;")

    def close(self) -> None:
        if self._closed:
            return
        baton = self._baton
        self._baton = None
        self._in_transaction = False
        if baton:
            try:
                self._session.post(
                    self._endpoint,
                    json={"baton": baton, "requests": [{"type": "close"}]},
                    headers=self._headers(),
                    timeout=min(5.0, self.config.timeout),
                )
            except Exception:
                pass
        self._closed = True


class LibsqlReplicaCursor:
    """Pembungkus cursor `libsql` agar mengembalikan `DbRow` & exception `DatabaseError`."""

    def __init__(self, raw_cursor: Any) -> None:
        self._raw = raw_cursor

    @property
    def description(self):
        return self._raw.description

    @property
    def rowcount(self) -> int:
        return int(self._raw.rowcount)

    @property
    def lastrowid(self) -> int | None:
        return self._raw.lastrowid

    def _columns(self) -> tuple[str, ...]:
        desc = self._raw.description or ()
        return tuple(str(col[0]) for col in desc)

    def _wrap_row(self, raw_row: Any) -> DbRow | None:
        if raw_row is None:
            return None
        return DbRow(self._columns(), raw_row)

    def execute(self, sql: str, params: Any = ()) -> "LibsqlReplicaCursor":
        try:
            if params:
                self._raw.execute(sql, params)
            else:
                self._raw.execute(sql)
        except Exception as exc:
            _raise_mapped_error(str(exc))
        return self

    def executemany(self, sql: str, seq_of_params: Sequence[Any]) -> "LibsqlReplicaCursor":
        try:
            self._raw.executemany(sql, seq_of_params)
        except Exception as exc:
            _raise_mapped_error(str(exc))
        return self

    def fetchone(self) -> DbRow | None:
        return self._wrap_row(self._raw.fetchone())

    def fetchmany(self, size: int = 1) -> list[DbRow]:
        cols = self._columns()
        return [DbRow(cols, r) for r in (self._raw.fetchmany(size) or [])]

    def fetchall(self) -> list[DbRow]:
        cols = self._columns()
        return [DbRow(cols, r) for r in (self._raw.fetchall() or [])]

    def close(self) -> None:
        self._raw.close()


class LibsqlReplicaConnection:
    """Pembungkus koneksi Embedded Replica resmi `libsql` dengan row berbasis nama kolom."""

    def __init__(self, raw_conn: Any, config: DatabaseConfig) -> None:
        self._raw = raw_conn
        self.config = config

    def cursor(self) -> LibsqlReplicaCursor:
        return LibsqlReplicaCursor(self._raw.cursor())

    def execute(self, sql: str, params: Any = ()) -> LibsqlReplicaCursor:
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Sequence[Any]) -> LibsqlReplicaCursor:
        return self.cursor().executemany(sql, seq_of_params)

    def commit(self) -> None:
        try:
            self._raw.commit()
        except Exception as exc:
            _raise_mapped_error(str(exc))

    def rollback(self) -> None:
        try:
            self._raw.rollback()
        except Exception as exc:
            _raise_mapped_error(str(exc))

    def sync(self) -> None:
        if hasattr(self._raw, "sync"):
            try:
                self._raw.sync()
            except Exception as exc:
                _raise_mapped_error(str(exc))

    def close(self) -> None:
        try:
            self._raw.close()
        except Exception:
            pass


def connect_turso_replica(config: DatabaseConfig) -> LibsqlReplicaConnection:
    """Buka koneksi Embedded Replica lokal yang tersinkron ke Turso Cloud memakai paket `libsql`."""
    try:
        import libsql  # type: ignore[import-not-found]
    except ImportError as exc:
        raise TursoConfigError(
            "Mode TURSO_EMBEDDED_REPLICA=1 membutuhkan paket Python `libsql` (pasang dengan: pip install libsql)."
        ) from exc

    parent = os.path.dirname(config.local_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    kwargs: dict[str, Any] = {
        "isolation_level": None,
        "sync_url": config.turso_url,
        "auth_token": config.auth_token,
    }
    if config.sync_interval is not None and config.sync_interval > 0:
        kwargs["sync_interval"] = float(config.sync_interval)

    try:
        raw_conn = libsql.connect(config.local_path, **kwargs)
    except Exception as exc:
        _raise_mapped_error(f"Gagal membuka Turso embedded replica: {exc}")

    wrapped = LibsqlReplicaConnection(raw_conn, config)
    wrapped.execute("PRAGMA foreign_keys = ON;")
    return wrapped
