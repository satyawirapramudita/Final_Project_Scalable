"""Uji skalabilitas: apakah replika benar-benar dipakai dan bisa ditambah saat berjalan.

Perbandingan throughput 1/2/4 replika ada di loadtest/scale_test.py.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest

from sistem import compose, docker, kata_unik, kontainer, log_gateway, tunggu, tunggu_sehat


def _sekarang() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _upstream(sejak: str, awalan: str) -> dict[str, int]:
    """Hitung request per replika menurut access log gateway."""
    hitung: dict[str, int] = {}
    for baris in log_gateway(sejak):
        if baris["uri"].startswith(awalan) and baris["upstream_addr"]:
            alamat = baris["upstream_addr"].split(",")[-1].strip()
            hitung[alamat] = hitung.get(alamat, 0) + 1
    return hitung


@pytest.fixture(scope="module")
def puisi_siap(penulis):
    poem_id = penulis.kirim(isi="senja rindu cakrawala")
    penulis.tunggu_selesai(poem_id)
    return poem_id


@pytest.mark.parametrize("layanan", ["auth", "poems", "search", "wordcloud", "kbbi"])
def test_request_terbagi_ke_semua_replika(penulis, puisi_siap, layanan):
    sejak = _sekarang()
    for i in range(40):
        # parameter unik agar tidak dijawab micro-cache gateway
        penanda = f"u={kata_unik()}{i}"
        url = {
            "auth": f"/api/auth/me?{penanda}",
            "poems": f"/api/poems/{puisi_siap}?{penanda}",
            "search": f"/api/search?q=senja&{penanda}",
            "wordcloud": f"/api/wordcloud/{puisi_siap}?{penanda}",
            "kbbi": f"/api/kbbi/{puisi_siap}?{penanda}",
        }[layanan]
        assert penulis.get(url).status_code == 200
    hitung = tunggu(lambda: _upstream(sejak, f"/api/{layanan}"), 15)
    print(f"\n  {layanan}: {hitung}")
    assert len(hitung) >= 2, hitung


def test_token_berlaku_di_replika_mana_pun(penulis):
    """Layanan stateless: login di satu replika, token diterima semua replika."""
    for _ in range(20):
        assert penulis.get("/api/auth/me").json()["username"] == penulis.username


def test_nlp_worker_berbagi_antrean(penulis):
    workers = kontainer("nlp-worker")
    assert len(workers) >= 2, workers
    sejak = _sekarang()
    ids = [penulis.kirim(judul=f"Antre {i}", isi="senja rindu " * 20) for i in range(40)]
    mulai = time.monotonic()
    for poem_id in ids:
        penulis.tunggu_selesai(poem_id, 90)
    lama = time.monotonic() - mulai
    kerja = {w: _jumlah_analisis(w, sejak, ids) for w in workers}
    print(f"\n  40 puisi selesai ±{lama:.1f} dtk; puisi per worker: {kerja}")
    assert all(n > 0 for n in kerja.values()), kerja


def _jumlah_analisis(worker: str, sejak: str, ids: list[int]) -> int:
    """Banyaknya puisi uji yang disebut di log worker (Python menulis log ke stderr)."""
    p = subprocess.run(
        ["docker", "logs", "--since", sejak, worker], capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    log = p.stdout + p.stderr
    return sum(1 for i in ids if re.search(rf"\b{i}\b", log))


def test_micro_cache_gateway_menjawab_request_ulang(penulis, puisi_siap):
    url = f"/api/wordcloud/{puisi_siap}"
    penulis.get(url)
    hasil = [penulis.get(url).headers.get("X-Cache-Status") for _ in range(10)]
    assert hasil.count("HIT") >= 8, hasil


class _Lalu:
    """Lalu lintas baca terus-menerus di thread latar; mencatat setiap kegagalan."""

    def __init__(self, penulis, poem_id: int, thread: int = 4):
        self.total = 0
        self.gagal: list[str] = []
        self._henti = threading.Event()
        self._threads = [threading.Thread(target=self._jalan, args=(penulis, poem_id)) for _ in range(thread)]

    def _jalan(self, penulis, poem_id):
        with httpx.Client(base_url=str(penulis.client.base_url), timeout=15) as c:
            while not self._henti.is_set():
                try:
                    kode = c.get(f"/api/poems/{poem_id}", headers=penulis.header).status_code
                    if kode != 200:
                        self.gagal.append(str(kode))
                except httpx.HTTPError as exc:
                    self.gagal.append(type(exc).__name__)
                self.total += 1
                time.sleep(0.05)

    def __enter__(self):
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *args):
        self._henti.set()
        for t in self._threads:
            t.join()


def test_tambah_replika_tanpa_mengganggu_pengguna(penulis, puisi_siap):
    try:
        with _Lalu(penulis, puisi_siap) as lalu:
            compose("up", "-d", "--no-deps", "--no-recreate", "--scale", "poem=3", "poem")
            tunggu_sehat(*kontainer("poem"))
            time.sleep(12)  # gateway me-resolve ulang DNS tiap 10 detik
            sejak = _sekarang()
            time.sleep(8)
            replika = _upstream(sejak, "/api/poems")
        print(f"\n  {lalu.total} request, {len(lalu.gagal)} gagal; replika aktif: {replika}")
        assert len(replika) == 3, replika
        assert not lalu.gagal, lalu.gagal[:10]
    finally:
        compose("up", "-d", "--no-deps", "--no-recreate", "--scale", "poem=2", "poem")
