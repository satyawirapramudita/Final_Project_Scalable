"""Fixture uji sistem. Semua uji di folder ini memakai stack Docker yang sedang berjalan.

    docker compose up -d --build --wait
    python -m pytest tests/comprehensive -v -s

Rate limit gateway dinaikkan otomatis selama pengujian lalu dikembalikan.
"""

from __future__ import annotations

import httpx
import pytest

import sistem


@pytest.fixture(scope="session", autouse=True)
def stack_siap():
    try:
        httpx.get(f"{sistem.BASE_URL}/health", timeout=5).raise_for_status()
    except httpx.HTTPError as exc:
        pytest.exit(f"Stack belum berjalan di {sistem.BASE_URL}: {exc}", returncode=2)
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
