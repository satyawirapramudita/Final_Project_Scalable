"""Konfigurasi bersama semua uji.

Uji tanpa Docker memakai nilai JWT di bawah. Uji sistem meminta fixture `client`/
`penulis`, yang membutuhkan stack berjalan dan menaikkan rate limit gateway sementara.
Cara menjalankan: tests/README.md.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("JWT_SECRET", "test_secret_panjang_acak_minimal_32_karakter")
os.environ.setdefault("JWT_ALGORITHM", "HS256")
os.environ.setdefault("JWT_EXPIRE_MINUTES", "60")

import sistem  # noqa: E402  (tests/ sudah ada di sys.path)


@pytest.fixture(scope="session")
def stack_siap():
    try:
        httpx.get(f"{sistem.BASE_URL}/health", timeout=5).raise_for_status()
    except httpx.HTTPError as exc:
        pytest.skip(f"Stack belum berjalan di {sistem.BASE_URL}: {exc}")
    sistem.pasang_gateway(sistem.LIMIT_UJI)
    yield
    sistem.pasang_gateway()


@pytest.fixture(scope="session")
def client(stack_siap):
    with httpx.Client(base_url=sistem.BASE_URL, timeout=30) as c:
        yield c


@pytest.fixture(scope="session")
def penulis(client):
    pengguna = sistem.buat_pengguna(client)
    yield pengguna
    pengguna.bersihkan()


@pytest.fixture(scope="session")
def orang_lain(client):
    pengguna = sistem.buat_pengguna(client)
    yield pengguna
    pengguna.bersihkan()
