"""Uji kegagalan: matikan komponen satu per satu, pastikan tidak ada data hilang.

PERHATIAN: uji ini menghentikan container. Jalankan hanya di stack lokal/uji.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from sistem import (
    antrean,
    compose,
    di_poem,
    docker,
    kata_unik,
    kontainer,
    pasang_gateway,
    tunggu,
    tunggu_sehat,
    LIMIT_UJI,
)
from test_3_skalabilitas import _Lalu

RABBIT = ["puisi-rabbit-1", "puisi-rabbit-2", "puisi-rabbit-3"]


def test_satu_node_rabbitmq_mati_pipeline_tetap_jalan(penulis):
    docker("stop", "puisi-rabbit-2")
    try:
        ids = [penulis.kirim(judul=f"Satu node mati {i}") for i in range(5)]
        for poem_id in ids:
            penulis.tunggu_selesai(poem_id, 90)
    finally:
        docker("start", "puisi-rabbit-2")
        tunggu_sehat("puisi-rabbit-2")


def test_seluruh_rabbitmq_mati_event_ditahan_outbox(penulis):
    docker("stop", *RABBIT)
    try:
        poem_id = penulis.kirim(judul="Broker mati")  # tetap 201
        time.sleep(5)
        assert penulis.status(poem_id) == "pending"
    finally:
        docker("start", *RABBIT)
        tunggu_sehat(*RABBIT)
    penulis.tunggu_selesai(poem_id, 120)


def test_semua_nlp_worker_mati_pekerjaan_menunggu_di_antrean(penulis):
    compose("stop", "nlp-worker")
    try:
        ids = [penulis.kirim(judul=f"Worker mati {i}") for i in range(5)]
        tunggu(lambda: antrean()["nlp.q"] >= 5, 30, pesan="pesan tidak menumpuk di nlp.q")
        assert all(penulis.status(i) == "pending" for i in ids)
    finally:
        compose("start", "nlp-worker")
    for poem_id in ids:
        penulis.tunggu_selesai(poem_id, 90)


def test_redis_mati_aplikasi_tetap_melayani(penulis):
    poem_id = penulis.kirim(isi="senja rindu")
    penulis.tunggu_selesai(poem_id)
    docker("stop", "puisi-redis")
    try:
        assert penulis.get(f"/api/poems/{poem_id}").status_code == 200
        assert penulis.get("/api/poems").status_code == 200
        assert penulis.get("/api/search", params={"q": kata_unik()}).status_code == 200
        assert penulis.get(f"/api/wordcloud/{poem_id}").status_code == 200
        assert penulis.get(f"/api/kbbi/{poem_id}").status_code == 200
        baru = penulis.kirim(judul="Tanpa Redis")
        penulis.tunggu_selesai(baru, 90)
    finally:
        docker("start", "puisi-redis")
        tunggu_sehat("puisi-redis")


def test_search_mati_fitur_lain_tetap_jalan_dan_indeks_menyusul(penulis):
    kata = kata_unik()
    compose("stop", "search")
    try:
        resp = penulis.get("/api/search", params={"q": kata_unik()})
        assert resp.status_code in (502, 503, 504), resp.status_code
        assert resp.json()["ok"] is False
        poem_id = penulis.kirim(judul="Saat search mati", isi=f"{kata} senja")
        penulis.tunggu_selesai(poem_id, 90)
    finally:
        compose("start", "search")
        tunggu_sehat(*kontainer("search"))
    time.sleep(12)  # DNS gateway
    tunggu(lambda: poem_id in penulis.cari(kata), 60, 2, pesan="indeks tidak menyusul")


def test_satu_replika_poem_dibunuh_saat_ada_lalu_lintas(penulis):
    poem_id = penulis.kirim()
    korban = kontainer("poem")[0]
    try:
        with _Lalu(penulis, poem_id) as lalu:
            time.sleep(3)
            docker("kill", korban)
            time.sleep(20)
        persen = 100 * len(lalu.gagal) / lalu.total
        print(f"\n  {lalu.total} request, {len(lalu.gagal)} gagal ({persen:.2f}%): {set(lalu.gagal)}")
        assert persen < 5
    finally:
        docker("start", korban)
        tunggu_sehat(korban)


def test_pesan_rusak_masuk_dead_letter_queue(penulis):
    assert antrean()["search.q.dlq"] == 0, "kosongkan search.q.dlq dulu"
    di_poem(
        "import os\n"
        "from shared.rabbit import connect\n"
        "c = connect(os.environ['RABBITMQ_HOST'], int(os.environ.get('RABBITMQ_PORT','5672')),"
        " os.environ['RABBITMQ_USER'], os.environ['RABBITMQ_PASSWORD'],"
        " os.environ.get('RABBITMQ_VHOST','/'))\n"
        "c.channel().basic_publish(exchange='', routing_key='search.q', body=b'bukan json')\n"
        "c.close()\n"
    )
    try:
        tunggu(lambda: antrean()["search.q.dlq"] == 1, 30, pesan="pesan tidak masuk DLQ")
        # Konsumen tidak macet: puisi berikutnya tetap terindeks.
        kata = kata_unik()
        poem_id = penulis.kirim(isi=f"{kata} senja")
        tunggu(lambda: poem_id in penulis.cari(kata), 60, 2)
    finally:
        docker("exec", "puisi-rabbit-1", "rabbitmqctl", "-q", "purge_queue", "search.q.dlq")


def test_rate_limit_menolak_banjir_request(penulis):
    pasang_gateway({"API_RATE_LIMIT": "20r/s", "API_BURST": "40"})
    try:
        with ThreadPoolExecutor(30) as pool:
            hasil = list(pool.map(lambda _: penulis.get("/api/auth/me"), range(200)))
        kode = [r.status_code for r in hasil]
        print(f"\n  200 request sekaligus: {kode.count(200)} diterima, {kode.count(429)} ditolak (429)")
        assert set(kode) == {200, 429}
        assert next(r for r in hasil if r.status_code == 429).json()["ok"] is False
        time.sleep(3)
        assert penulis.get("/api/auth/me").status_code == 200
    finally:
        pasang_gateway(LIMIT_UJI)
