"""seat_lock.py: penguncian kursi sementara selama 10 menit untuk keranjang.

Kursi yang masuk keranjang dikunci atas nama satu pemilik (token sesi pembeli). Selama kunci
masih berlaku, pembeli lain tidak bisa mengambil kursi itu. Kunci berakhir otomatis setelah
LOCK_SECONDS, sehingga kursi kembali tersedia tanpa tindakan apa pun.

Mekanisme:
- Mode memori (default saat `db_path=None`): memakai dict + `threading.Lock` + `time.monotonic`,
  mudah diuji dengan FakeClock.
- Mode persisten (`db_path` diisi): menyimpan kunci di tabel SQLite `seat_locks` dengan transaksi
  atomik (`BEGIN IMMEDIATE`) dan wall-clock (`time.time`), sehingga bertahan lintas restart dan
  aman untuk beberapa proses worker sekaligus.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from ....db import get_connection, init_db, transaction

LOCK_SECONDS = 10 * 60


class SeatLockStore:
    """Penyimpan kunci kursi. Kunci dikenali dengan seat_key, misalnya "xxi-imax|D11"."""

    def __init__(
        self,
        ttl_seconds: float = LOCK_SECONDS,
        clock: Callable[[], float] | None = None,
        db_path: str | None = None,
        *,
        defer_init: bool = False,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds harus lebih dari 0.")
        self.ttl_seconds = ttl_seconds
        self.db_path = db_path
        if clock is not None:
            self._clock = clock
        else:
            self._clock = time.time if db_path else time.monotonic
        self._locks: dict[str, tuple[str, float]] = {}
        self._guard = threading.Lock()
        if self.db_path and not defer_init:
            init_db(self.db_path)

    def _purge_locked(self) -> int:
        """Buang kunci kedaluwarsa (mode memori). Pemanggil harus sudah memegang _guard."""
        now = self._clock()
        expired = [key for key, (_, until) in self._locks.items() if now >= until]
        for key in expired:
            del self._locks[key]
        return len(expired)

    def purge(self) -> int:
        """Buang semua kunci yang sudah kedaluwarsa. Mengembalikan jumlah kunci yang dibuang."""
        if self.db_path:
            now = self._clock()
            with transaction(self.db_path) as conn:
                cur = conn.execute("DELETE FROM seat_locks WHERE expires_at <= ?", (now,))
                return cur.rowcount
        with self._guard:
            return self._purge_locked()

    def acquire(self, seat_key: str, owner: str, ttl_seconds: float | None = None) -> bool:
        """Kunci kursi untuk pemilik ini, atau perpanjang kunci milik sendiri.

        Mengembalikan False jika kursi sedang dikunci pembeli lain.
        """
        effective_ttl = self.ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if effective_ttl <= 0:
            raise ValueError("ttl_seconds harus lebih dari 0.")
        if self.db_path:
            now = self._clock()
            until = now + effective_ttl
            with transaction(self.db_path) as conn:
                conn.execute("DELETE FROM seat_locks WHERE expires_at <= ?", (now,))
                row = conn.execute(
                    "SELECT owner FROM seat_locks WHERE lock_key = ?",
                    (seat_key,),
                ).fetchone()
                if row is not None and row["owner"] != owner:
                    return False
                conn.execute(
                    """
                    INSERT INTO seat_locks (lock_key, owner, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(lock_key) DO UPDATE SET
                        owner = excluded.owner,
                        expires_at = excluded.expires_at
                    """,
                    (seat_key, owner, until),
                )
                return True
        with self._guard:
            self._purge_locked()
            holder = self._locks.get(seat_key)
            if holder is not None and holder[0] != owner:
                return False
            self._locks[seat_key] = (owner, self._clock() + effective_ttl)
            return True

    def release(self, seat_key: str, owner: str) -> bool:
        """Lepas kunci kursi, hanya jika pemiliknya cocok. Mengembalikan True jika berhasil."""
        if self.db_path:
            now = self._clock()
            with transaction(self.db_path) as conn:
                conn.execute("DELETE FROM seat_locks WHERE expires_at <= ?", (now,))
                cur = conn.execute(
                    "DELETE FROM seat_locks WHERE lock_key = ? AND owner = ?",
                    (seat_key, owner),
                )
                return cur.rowcount > 0
        with self._guard:
            self._purge_locked()
            holder = self._locks.get(seat_key)
            if holder is None or holder[0] != owner:
                return False
            del self._locks[seat_key]
            return True

    def release_all(self, owner: str) -> int:
        """Lepas semua kursi milik pemilik ini. Mengembalikan jumlah kursi yang dilepas."""
        if self.db_path:
            now = self._clock()
            with transaction(self.db_path) as conn:
                conn.execute("DELETE FROM seat_locks WHERE expires_at <= ?", (now,))
                cur = conn.execute("DELETE FROM seat_locks WHERE owner = ?", (owner,))
                return cur.rowcount
        with self._guard:
            self._purge_locked()
            mine = [key for key, (holder, _) in self._locks.items() if holder == owner]
            for key in mine:
                del self._locks[key]
            return len(mine)

    def holder(self, seat_key: str) -> str | None:
        """Pemilik kunci yang berlaku saat ini, atau None jika kursi tidak dikunci."""
        if self.db_path:
            now = self._clock()
            with get_connection(self.db_path) as conn:
                row = conn.execute(
                    "SELECT owner, expires_at FROM seat_locks WHERE lock_key = ?",
                    (seat_key,),
                ).fetchone()
                if row is None or float(row["expires_at"]) <= now:
                    return None
                return str(row["owner"])
        with self._guard:
            self._purge_locked()
            found = self._locks.get(seat_key)
            return found[0] if found else None

    def is_locked_by(self, seat_key: str, owner: str) -> bool:
        return self.holder(seat_key) == owner

    def seconds_left(self, seat_key: str) -> float:
        """Sisa waktu kunci dalam detik. Mengembalikan 0 jika kursi tidak dikunci."""
        if self.db_path:
            now = self._clock()
            with get_connection(self.db_path) as conn:
                row = conn.execute(
                    "SELECT expires_at FROM seat_locks WHERE lock_key = ?",
                    (seat_key,),
                ).fetchone()
                if row is None:
                    return 0.0
                return max(0.0, float(row["expires_at"]) - now)
        with self._guard:
            self._purge_locked()
            found = self._locks.get(seat_key)
            if found is None:
                return 0.0
            return max(0.0, found[1] - self._clock())
