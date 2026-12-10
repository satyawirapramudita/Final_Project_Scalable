"""Cache-aside Redis (tier 2). Gagal Redis tidak boleh menjatuhkan service.

Semua operasi lewat shared.redis_breaker: bila Redis mati, request langsung
dilayani dari MySQL (tanpa menunggu timeout DNS/koneksi di setiap request).
Selama breaker terbuka invalidasi juga dilewati; entri basi paling lama hidup
selama TTL-nya (pendek).
"""

from __future__ import annotations

import json
import logging
import uuid

from prometheus_client import Counter

try:
    import redis
except Exception:  # noqa: BLE001
    redis = None  # type: ignore[assignment]

from shared.idempotency import IdempotencyStore
from shared.redis_breaker import RedisBreaker

from . import config

log = logging.getLogger("poem.cache")
CACHE_RESULT = Counter("poem_cache_total", "Hasil lookup cache poem", ["result"])
_client = None
_breaker: RedisBreaker | None = None


def _get_client():
    global _client, _breaker
    if _client is None and redis is not None:
        _client = redis.Redis(
            host=config.REDIS_HOST,
            port=config.REDIS_PORT,
            decode_responses=True,
            socket_timeout=1,
            socket_connect_timeout=1,
        )
        _breaker = RedisBreaker(_client, name="poem")
    return _client


def _run(fn, default):
    client = _get_client()
    if client is None or _breaker is None:
        return default
    return _breaker.run(lambda: fn(client), default)


_ERROR = object()


# ── Cap versi ─────────────────────────────────────────────────
# Cache-aside biasa punya celah: pembaca mengambil data LAMA dari database, lalu
# penulis commit dan menghapus cache, baru kemudian pembaca menyimpan data lamanya.
# Data usang itu bertahan sampai TTL habis (puisi tampak "pending" padahal sudah
# "done", atau puisi yang baru dijadikan privat masih terbaca publik).
# Karena itu setiap penghapusan mengganti cap versi kunci tersebut. Pembaca mengambil
# cap SEBELUM membaca database dan menyimpannya bersama data; data dengan cap yang
# sudah usang diabaikan.
_CAP_TTL = 3600  # harus lebih panjang daripada TTL cache terlama


def _kunci_cap(key: str) -> str:
    return f"cap:{key}"


def generation(key: str) -> str | None:
    """Cap versi saat ini; ambil sebelum membaca database."""
    return _run(lambda c: c.get(_kunci_cap(key)), None)


def get(key: str):
    if _get_client() is not None and _breaker is not None and not _breaker.available:
        CACHE_RESULT.labels("bypass").inc()
        return None
    raw = _run(lambda c: c.get(key), _ERROR)
    if raw is _ERROR:
        CACHE_RESULT.labels("error").inc()
        return None
    value = None
    if raw:
        try:
            entry = json.loads(raw)
            if isinstance(entry, dict) and "v" in entry and entry.get("g") == generation(key):
                value = entry["v"]
        except ValueError:
            pass
    CACHE_RESULT.labels("miss" if value is None else "hit").inc()
    return value


def set(key: str, value, ttl: int, gen: str | None) -> None:  # noqa: A001
    payload = json.dumps({"g": gen, "v": value}, default=str)
    _run(lambda c: c.set(key, payload, ex=ttl), None)


def delete(*keys: str) -> None:
    if not keys:
        return

    def _hapus(c):
        # Cap diganti dulu, baru datanya dihapus.
        for key in keys:
            c.set(_kunci_cap(key), uuid.uuid4().hex, ex=_CAP_TTL)
        c.delete(*keys)

    _run(_hapus, None)


def delete_pattern(pattern: str) -> None:
    def _scan_delete(c):
        for key in c.scan_iter(match=pattern, count=100):
            c.delete(key)

    _run(_scan_delete, None)


# ── Idempotency ───────────────────────────────────────────────

_idem: IdempotencyStore | None = None


def idempotency() -> IdempotencyStore:
    """Store idempotency yang memakai client & breaker Redis yang sama dengan cache."""
    global _idem
    if _idem is None:
        _idem = IdempotencyStore(
            _run, service=config.SERVICE_NAME, ttl=config.IDEMPOTENCY_TTL
        )
    return _idem
