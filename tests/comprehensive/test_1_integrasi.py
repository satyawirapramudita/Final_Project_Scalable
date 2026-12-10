"""Uji integrasi: alur lengkap antar layanan lewat gateway.

gateway -> poem -> outbox -> RabbitMQ -> nlp-worker -> poem / search / wordcloud / kbbi
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from sistem import kata_unik, tunggu


@pytest.fixture(scope="module")
def puisi_baru(penulis):
    kata = kata_unik()
    poem_id = penulis.kirim(
        judul=f"Senja {kata}", isi=f"{kata} {kata} {kata}\nsenja dan rindu di cakrawala sunyi"
    )
    penulis.tunggu_selesai(poem_id)
    return poem_id, kata


def test_pipeline_menandai_selesai_dan_memberi_tag(penulis, puisi_baru):
    poem_id, kata = puisi_baru
    puisi = penulis.get(f"/api/poems/{poem_id}").json()["puisi"]
    assert puisi["status"] == "done"
    assert kata in puisi["tags"], puisi["tags"]


def test_puisi_baru_masuk_hasil_pencarian(penulis, puisi_baru):
    poem_id, kata = puisi_baru
    tunggu(lambda: poem_id in penulis.cari(kata), 40, pesan="puisi tidak muncul di pencarian")


def test_wordcloud_berisi_kata_dengan_jumlah_benar(penulis, puisi_baru):
    poem_id, kata = puisi_baru

    def isi():
        resp = penulis.get(f"/api/wordcloud/{poem_id}")
        return resp.status_code == 200 and resp.json()["terms"]

    terms = {t["term"]: t["count"] for t in tunggu(isi, 40, pesan="word cloud tidak tersedia")}
    assert terms[kata] == 4, terms  # sekali di judul, tiga kali di isi


def test_kbbi_siap_dan_memuat_kata_puitis(penulis, puisi_baru):
    poem_id, _ = puisi_baru

    def siap():
        resp = penulis.get(f"/api/kbbi/{poem_id}")
        return resp.status_code == 200 and resp.json()["status"] == "ready" and resp.json()

    data = tunggu(siap, 40, pesan="kbbi tidak siap")
    assert "senja" in str(data["items"]).lower(), data["items"]


def test_edit_memperbarui_pencarian_dan_wordcloud(penulis):
    lama, baru = kata_unik(), kata_unik()
    poem_id = penulis.kirim(judul="Sebelum diedit", isi=f"{lama} {lama}")
    penulis.tunggu_selesai(poem_id)
    tunggu(lambda: poem_id in penulis.cari(lama), 40)

    resp = penulis.client.put(
        f"/api/poems/{poem_id}", headers=penulis.header, json={"isi": f"{baru} {baru}"}
    )
    assert resp.status_code == 200, resp.text
    penulis.tunggu_selesai(poem_id)

    assert penulis.get(f"/api/poems/{poem_id}").json()["puisi"]["versi"] == 2
    tunggu(lambda: poem_id in penulis.cari(baru), 40, pesan="kata baru tidak bisa dicari")
    tunggu(lambda: poem_id not in penulis.cari(lama), 40, pesan="kata lama masih bisa dicari")

    def wordcloud_baru():
        terms = [t["term"] for t in penulis.get(f"/api/wordcloud/{poem_id}").json()["terms"]]
        return baru in terms and lama not in terms

    tunggu(wordcloud_baru, 60, 2, pesan="word cloud tidak diperbarui")


def test_hapus_membersihkan_semua_layanan(penulis):
    kata = kata_unik()
    poem_id = penulis.kirim(judul="Akan dihapus", isi=f"{kata} senja")
    penulis.tunggu_selesai(poem_id)
    tunggu(lambda: poem_id in penulis.cari(kata), 40)
    tunggu(lambda: penulis.get(f"/api/wordcloud/{poem_id}").status_code == 200, 40)

    resp = penulis.client.delete(f"/api/poems/{poem_id}", headers=penulis.header)
    assert resp.status_code == 200, resp.text

    for path in ("poems", "wordcloud", "kbbi"):
        assert penulis.get(f"/api/{path}/{poem_id}").status_code == 404, path
    tunggu(lambda: poem_id not in penulis.cari(kata), 40, pesan="puisi terhapus masih bisa dicari")


# ── Puisi privat ──────────────────────────────────────────────


@pytest.fixture(scope="module")
def puisi_privat(penulis):
    kata = kata_unik()
    poem_id = penulis.kirim(judul="Rahasia", isi=f"{kata} senja", visibilitas="private")
    penulis.tunggu_selesai(poem_id)
    tunggu(lambda: poem_id in penulis.cari(kata), 40, pesan="pemilik tidak menemukan puisinya")
    tunggu(lambda: penulis.get(f"/api/wordcloud/{poem_id}").status_code == 200, 40)
    return poem_id, kata


@pytest.mark.parametrize("path", ["poems", "wordcloud", "kbbi"])
def test_puisi_privat_tidak_bisa_dibaca_orang_lain(penulis, orang_lain, puisi_privat, path):
    poem_id, _ = puisi_privat
    # Pemilik membaca dulu agar cache terisi: cache tidak boleh membocorkan isi.
    assert penulis.get(f"/api/{path}/{poem_id}").status_code == 200
    assert orang_lain.get(f"/api/{path}/{poem_id}").status_code == 404


def test_puisi_privat_tidak_muncul_di_pencarian_orang_lain(penulis, orang_lain, puisi_privat):
    poem_id, kata = puisi_privat
    assert poem_id in penulis.cari(kata)
    assert poem_id not in orang_lain.cari(kata)


def test_publik_diubah_jadi_privat_langsung_tertutup(penulis, orang_lain):
    kata = kata_unik()
    poem_id = penulis.kirim(judul="Berubah pikiran", isi=f"{kata} senja")
    penulis.tunggu_selesai(poem_id)
    tunggu(lambda: poem_id in orang_lain.cari(kata), 40)
    tunggu(lambda: orang_lain.get(f"/api/wordcloud/{poem_id}").status_code == 200, 40)

    resp = penulis.client.put(
        f"/api/poems/{poem_id}", headers=penulis.header, json={"visibilitas": "private"}
    )
    assert resp.status_code == 200, resp.text
    for path in ("poems", "wordcloud", "kbbi"):
        assert orang_lain.get(f"/api/{path}/{poem_id}").status_code == 404, path
    tunggu(lambda: poem_id not in orang_lain.cari(kata), 40, pesan="masih muncul di pencarian")


# ── Idempotency ───────────────────────────────────────────────


def _submit(penulis, kunci, isi):
    return penulis.client.post(
        "/api/poems",
        headers={**penulis.header, "Idempotency-Key": kunci},
        json={"judul": "Sekali saja", "isi": isi, "kategori": "Alam"},
    )


def test_kirim_ulang_dengan_kunci_sama_tidak_membuat_duplikat(penulis):
    kunci = str(uuid.uuid4())
    pertama = _submit(penulis, kunci, "satu kali")
    kedua = _submit(penulis, kunci, "satu kali")
    penulis.puisi.append(pertama.json()["id_puisi"])
    assert (pertama.status_code, kedua.status_code) == (201, 201)
    assert kedua.json()["id_puisi"] == pertama.json()["id_puisi"]
    assert kedua.headers.get("Idempotent-Replay") == "true"


def test_kunci_sama_dengan_isi_berbeda_ditolak(penulis):
    kunci = str(uuid.uuid4())
    pertama = _submit(penulis, kunci, "isi pertama")
    penulis.puisi.append(pertama.json()["id_puisi"])
    assert _submit(penulis, kunci, "isi lain").status_code == 409


def test_sepuluh_submit_bersamaan_hanya_membuat_satu_puisi(penulis):
    kunci = str(uuid.uuid4())
    with ThreadPoolExecutor(10) as pool:
        hasil = list(pool.map(lambda _: _submit(penulis, kunci, "klik ganda"), range(10)))
    ids = {r.json()["id_puisi"] for r in hasil if r.status_code == 201}
    penulis.puisi.extend(ids)
    assert len(ids) == 1, [r.status_code for r in hasil]
    assert {r.status_code for r in hasil} <= {201, 409}


def test_request_id_dikembalikan_gateway(penulis):
    assert penulis.get("/api/auth/me").headers.get("X-Request-ID")
