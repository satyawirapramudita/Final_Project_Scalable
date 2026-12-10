"""Uji kasus tepi: batas nilai, input rusak, dan akses yang tidak sah.

Setiap kasus memeriksa kode status yang TEPAT, bukan sekadar "bukan 500".
"""

from __future__ import annotations

import uuid

import pytest

from sistem import di_poem, kata_unik

VALID = {"judul": "Judul", "isi": "Isi puisi", "kategori": "Alam"}


def _buat(penulis, **ubah):
    resp = penulis.client.post("/api/poems", headers=penulis.header, json={**VALID, **ubah})
    if resp.status_code == 201:
        penulis.puisi.append(resp.json()["id_puisi"])
    return resp


@pytest.mark.parametrize(
    "ubah, status",
    [
        ({"judul": "a"}, 201),
        ({"judul": "a" * 150}, 201),
        ({"judul": "a" * 151}, 400),
        ({"judul": ""}, 400),
        ({"judul": "   "}, 400),
        ({"isi": "a" * 10_000}, 201),
        ({"isi": "a" * 10_001}, 400),
        ({"isi": "   \n\t "}, 400),
        ({"kategori": "a" * 50}, 201),
        ({"kategori": "a" * 51}, 400),
        ({"gambar_file": "foto/senja.jpg"}, 201),
        ({"gambar_file": "../../etc/passwd"}, 400),
        ({"gambar_file": "/etc/passwd.txt"}, 400),
        ({"visibilitas": "rahasia"}, 422),
        ({"judul": 123}, 422),
        ({"isi": None}, 422),
    ],
    ids=lambda v: str(v)[:40],
)
def test_batas_nilai_saat_membuat_puisi(penulis, ubah, status):
    assert _buat(penulis, **ubah).status_code == status


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"null", b'"teks"'])
def test_json_rusak_ditolak(penulis, body):
    resp = penulis.client.post(
        "/api/poems",
        headers={**penulis.header, "Content-Type": "application/json"},
        content=body,
    )
    assert resp.status_code == 422


def test_body_lebih_dari_1mb_ditolak_gateway(penulis):
    assert _buat(penulis, isi="a" * 1_100_000).status_code == 413


@pytest.mark.parametrize(
    "teks",
    [
        "emoji 🌅🌊 dan aksara 日本語 ꦗꦮ",
        "<script>alert(1)</script>",
        "'; DROP TABLE puisi; --",
        "%s %d {0} ${jndi:ldap://x}",
        "baris satu\n\nbaris tiga\ttab",
    ],
)
def test_teks_khusus_disimpan_apa_adanya(penulis, teks):
    resp = _buat(penulis, isi=teks)
    assert resp.status_code == 201, resp.text
    puisi = penulis.get(f"/api/poems/{resp.json()['id_puisi']}").json()["puisi"]
    assert puisi["isi"] == teks


@pytest.mark.parametrize(
    "ubah, status",
    [
        ({"username": "ab"}, 400),
        ({"username": "a" * 51}, 400),
        ({"username": "ada spasi"}, 400),
        ({"username": "' OR '1'='1"}, 400),
        ({"nama": ""}, 400),
        ({"nama": "n" * 101}, 400),
        ({"password": "12345"}, 400),
        ({"password": "p" * 129}, 400),
    ],
    ids=lambda v: str(v)[:40],
)
def test_batas_registrasi(client, ubah, status):
    data = {"username": f"uji_{uuid.uuid4().hex[:8]}", "nama": "Nama", "password": "rahasia123"}
    assert client.post("/api/auth/register", json={**data, **ubah}).status_code == status


def test_username_ganda_ditolak(client, penulis):
    data = {"username": penulis.username, "nama": "Nama", "password": "rahasia123"}
    assert client.post("/api/auth/register", json=data).status_code == 409


def test_password_salah_ditolak(client, penulis):
    data = {"username": penulis.username, "password": "salah-sekali"}
    assert client.post("/api/auth/login", json=data).status_code == 401


# ── Token ─────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def token_buruk(penulis):
    kedaluwarsa = di_poem(
        "from shared.security import create_token as t\n"
        "print(t(user_id=1, username='x', expires_minutes=-5))"
    ).strip()
    kepala, isi, tanda = penulis.token.split(".")
    return {
        "tanpa": None,
        "ngawur": "bukan.token.asli",
        "tanda_tangan_diubah": f"{kepala}.{isi}.{tanda[::-1]}",
        # header {"alg":"none"} tanpa tanda tangan
        "alg_none": f"eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.{isi}.",
        "kedaluwarsa": kedaluwarsa,
    }


@pytest.mark.parametrize(
    "jenis", ["tanpa", "ngawur", "tanda_tangan_diubah", "alg_none", "kedaluwarsa"]
)
@pytest.mark.parametrize(
    "path", ["/api/poems", "/api/search?q=senja", "/api/wordcloud/1", "/api/kbbi/1"]
)
def test_token_tidak_sah_ditolak_di_semua_layanan(client, token_buruk, jenis, path):
    token = token_buruk[jenis]
    header = {"Authorization": f"Bearer {token}"} if token else {}
    assert client.get(path, headers=header).status_code == 401


# ── Kepemilikan dan id ────────────────────────────────────────


def test_bukan_pemilik_tidak_bisa_mengubah_atau_menghapus(penulis, orang_lain):
    poem_id = penulis.kirim()
    url = f"/api/poems/{poem_id}"
    assert orang_lain.client.put(url, headers=orang_lain.header, json={"judul": "x"}).status_code == 403
    assert orang_lain.client.delete(url, headers=orang_lain.header).status_code == 403
    assert penulis.get(url).json()["puisi"]["judul"] == "Puisi uji"


@pytest.mark.parametrize(
    "path, status",
    [
        ("/api/poems/999999999", 404),
        ("/api/poems/abc", 422),
        ("/api/wordcloud/999999999", 404),
        ("/api/kbbi/999999999", 404),
        ("/api/wordcloud/0", 404),
        ("/api/tidak-ada", 404),
        ("/internal/poems/1/access", 404),
        ("/_poem_access", 404),  # location internal nginx, tidak bisa dipanggil dari luar
    ],
)
def test_id_dan_route_tidak_valid(penulis, path, status):
    assert penulis.get(path).status_code == status


def test_menghapus_dua_kali(penulis):
    poem_id = penulis.kirim()
    url = f"/api/poems/{poem_id}"
    assert penulis.client.delete(url, headers=penulis.header).status_code == 200
    assert penulis.client.delete(url, headers=penulis.header).status_code == 404


# ── Pencarian ─────────────────────────────────────────────────


@pytest.mark.parametrize("q", ["", "   ", "a", "+-*()\"~<>@", "!!"])
def test_pencarian_tanpa_kata_bermakna_ditolak(penulis, q):
    assert penulis.get("/api/search", params={"q": q}).status_code == 400


@pytest.mark.parametrize(
    "q",
    ["senja' OR '1'='1", "+senja -laut*", '"senja', "🌅🌅 senja", "a" * 5000, " ".join(["kata"] * 500)],
    ids=["sqli", "operator", "kutip", "emoji", "sangat_panjang", "banyak_kata"],
)
def test_pencarian_dengan_input_aneh_tetap_dijawab(penulis, q):
    resp = penulis.get("/api/search", params={"q": q})
    # q yang melampaui batas panjang URL boleh ditolak gateway (414), bukan membuat error.
    assert resp.status_code in (200, 414), resp.text
    if resp.status_code == 200:
        assert resp.json()["ok"] is True


@pytest.mark.parametrize(
    "params, kunci, nilai",
    [
        ({"limit": 9999}, "limit", 20),
        ({"limit": 0}, "limit", 1),
        ({"limit": -5}, "limit", 1),
        ({"page": 0}, "page", 1),
        ({"page": 99999}, "page", 50),
    ],
    ids=str,
)
def test_pencarian_membatasi_halaman_dan_jumlah(penulis, params, kunci, nilai):
    resp = penulis.get("/api/search", params={"q": kata_unik(), **params})
    assert resp.status_code == 200, resp.text
    assert resp.json()[kunci] == nilai
