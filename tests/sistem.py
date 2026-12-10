"""Alat bantu uji sistem: klien HTTP ke gateway, pengguna uji, dan kontrol Docker."""

from __future__ import annotations

import json
import os
import random
import string
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = os.getenv("BASE_URL", "http://localhost:8080").rstrip("/")
# Nilai rate limit selama pengujian. Tanpa ini semua request dari satu laptop kena 429.
LIMIT_UJI = {"API_RATE_LIMIT": "100000r/s", "API_BURST": "100000"}


def kata_unik() -> str:
    """Kata acak berisi huruf saja, agar hasil pencarian hanya milik satu uji."""
    return "zq" + "".join(random.choices(string.ascii_lowercase, k=9))


def tunggu(kondisi, batas: float = 60, jeda: float = 0.5, pesan: str = "kondisi tidak tercapai"):
    """Ulangi `kondisi` sampai mengembalikan nilai benar; gagal bila melewati batas detik."""
    mulai = time.monotonic()
    terakhir = None
    while True:
        try:
            hasil = kondisi()
            if hasil:
                return hasil
            terakhir = hasil
        except (httpx.HTTPError, AssertionError, KeyError, ValueError) as exc:
            terakhir = repr(exc)
        if time.monotonic() - mulai > batas:
            raise AssertionError(f"{pesan} setelah {batas:.0f} detik (terakhir: {terakhir})")
        time.sleep(jeda)


class Pengguna:
    def __init__(self, client: httpx.Client, username: str, token: str):
        self.client = client
        self.username = username
        self.token = token
        self.puisi: list[int] = []

    @property
    def header(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kw) -> httpx.Response:
        return self.client.get(path, headers=self.header, **kw)

    def kirim(self, judul="Puisi uji", isi="senja di tepi laut", kategori="Alam", **extra) -> int:
        resp = self.client.post(
            "/api/poems",
            headers=self.header,
            json={"judul": judul, "isi": isi, "kategori": kategori, **extra},
        )
        assert resp.status_code == 201, resp.text
        poem_id = resp.json()["id_puisi"]
        self.puisi.append(poem_id)
        return poem_id

    def status(self, poem_id: int) -> str:
        resp = self.get(f"/api/poems/{poem_id}")
        assert resp.status_code == 200, resp.text
        return resp.json()["puisi"]["status"]

    def tunggu_selesai(self, poem_id: int, batas: float = 60) -> None:
        tunggu(lambda: self.status(poem_id) == "done", batas, pesan=f"puisi {poem_id} tidak 'done'")

    def cari(self, q: str, **params) -> list[int]:
        resp = self.get("/api/search", params={"q": q, **params})
        assert resp.status_code == 200, resp.text
        return [item["id"] for item in resp.json()["items"]]

    def bersihkan(self) -> None:
        for poem_id in self.puisi:
            try:
                self.client.delete(f"/api/poems/{poem_id}", headers=self.header)
            except httpx.HTTPError:
                pass


def buat_pengguna(client: httpx.Client) -> Pengguna:
    username = f"uji_{uuid.uuid4().hex[:10]}"
    data = {"username": username, "password": "rahasia123", "nama": "Pengguna Uji"}
    resp = client.post("/api/auth/register", json=data)
    assert resp.status_code == 201, resp.text
    resp = client.post("/api/auth/login", json={"username": username, "password": "rahasia123"})
    assert resp.status_code == 200, resp.text
    return Pengguna(client, username, resp.json()["token"])


# ── Docker ────────────────────────────────────────────────────


def jalankan(*args: str, env: dict | None = None, masukan: str | None = None, cek: bool = True) -> str:
    # tests/conftest.py mengisi JWT_SECRET palsu untuk uji tanpa Docker. Compose lebih
    # mengutamakan variabel shell daripada .env, jadi replika baru akan memakai rahasia
    # yang salah bila variabel itu diteruskan.
    dasar = {k: v for k, v in os.environ.items() if not k.startswith("JWT_")}
    proses = subprocess.run(
        list(args),
        cwd=ROOT,
        env={**dasar, **(env or {})},
        input=masukan,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if cek and proses.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} gagal:\n{proses.stderr[-2000:]}")
    return proses.stdout


def compose(*args: str, **kw) -> str:
    return jalankan("docker", "compose", *args, **kw)


def kontainer(layanan: str) -> list[str]:
    keluaran = compose("ps", "-a", "--format", "{{.Name}}", layanan)
    return sorted(n for n in keluaran.split() if n)


def docker(*args: str, **kw) -> str:
    return jalankan("docker", *args, **kw)


def tunggu_sehat(*nama: str, batas: float = 180) -> None:
    def sehat():
        for n in nama:
            status = docker("inspect", "-f", "{{.State.Health.Status}}", n).strip()
            if status != "healthy":
                return False
        return True

    tunggu(sehat, batas, 2, pesan=f"{', '.join(nama)} tidak sehat")


def di_poem(kode: str) -> str:
    """Jalankan potongan Python di dalam container poem (punya akses RabbitMQ dan shared/)."""
    return compose("exec", "-T", "poem", "python", "-", masukan=kode)


def antrean() -> dict[str, int]:
    keluaran = docker("exec", "puisi-rabbit-1", "rabbitmqctl", "-q", "list_queues", "name", "messages")
    hasil = {}
    for baris in keluaran.splitlines():
        bagian = baris.split()
        if len(bagian) == 2 and bagian[1].isdigit():
            hasil[bagian[0]] = int(bagian[1])
    return hasil


def pasang_gateway(env: dict | None = None) -> None:
    """Buat ulang gateway dengan rate limit tertentu ({} = nilai bawaan dari .env/compose)."""
    compose("up", "-d", "--no-deps", "--force-recreate", "gateway", env=env or {})
    tunggu(lambda: httpx.get(f"{BASE_URL}/health", timeout=3).status_code == 200, 60,
           pesan="gateway tidak menjawab")


def log_gateway(sejak: str) -> list[dict]:
    keluaran = compose("logs", "--no-log-prefix", "--since", sejak, "gateway")
    baris = []
    for line in keluaran.splitlines():
        if line.startswith("{"):
            try:
                baris.append(json.loads(line))
            except ValueError:
                pass
    return baris


# ── Lalu lintas latar ─────────────────────────────────────────


class Lalu:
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
