# Laporan Stress Test — AWS Academy Sandbox

| | |
|---|---|
| **Tanggal uji** | 30 November 2026, 16:16–16:22 WIB, pada deploy baru |
| **Objek uji** | Deploy `deploy/sandbox/deploy.sh`: 3 server `t3.small` + S3 + CloudFront (mode split), `us-east-1`; satu replika per layanan per server aplikasi (bawaan) |
| **Alat** | `bash loadtest/kelas.sh` (k6 2.4.0, `loadtest/aws_stress.js` profil `kelas`) |
| **Beban dikirim dari** | Satu laptop di Indonesia, langsung ke IP publik app-1 (tanpa CloudFront) |
| **Cara menjalankan** | [`Demo-Kelas-AWS.md`](Demo-Kelas-AWS.md) |

Laporan ini soal **beban dan kapasitas** (skenario yang dipakai saat demo kelas). Uji ketahanan
(failover gateway, poem mati, node RabbitMQ, MySQL, idempotency):
[`Laporan-Uji-Produksi-Sandbox.md`](Laporan-Uji-Produksi-Sandbox.md).

## 1. Ringkasan

Pertanyaan uji: kapan sistem mulai kewalahan, berapa pengguna yang sanggup ditampung, dan berapa lama
pulih. Hasil satu kali uji pada deploy baru:

| Pertanyaan | Hasil |
|---|---|
| Masih sehat sampai | **80 VU** |
| Mulai kewalahan di | **160 VU** (p95 ±2,6 detik) |
| Throughput tertinggi | **181 request/detik** |
| Ramp sampai 320 VU dan spike 300 VU | **tidak ada request gagal**, tetapi lambat (p95 ±4–5 detik) |
| Pulih setelah spike | **±10 detik**, yaitu selama beban diturunkan |
| Data tertinggal | **tidak ada** (semua puisi dianalisis, outbox, antrean, dan DLQ kosong) |

"Sehat" berarti p95 <= 1000 ms dan error <= 1% pada tahap itu. Ambang ini bukan SLO 300 ms
(`slo.md`): latensi diukur dari laptop, dan pada beban ringan pun sudah ±320 ms karena perjalanan ke
`us-east-1`.

## 2. Skenario

Beban: 50% search, 20% daftar puisi, 10% wordcloud, 10% kbbi, 10% submit puisi, oleh VU yang mengirim
request terus-menerus tanpa jeda, bergantian memakai 50 identitas uji. Data awal: 1000 puisi asli.
Rate limit gateway app-1 dinaikkan selama uji dan dikembalikan sesudahnya.

Fase (6 menit beban; seluruh skrip ±8 menit): baseline 10 VU → ramp 20, 40, 80, 160, 320 VU → jeda →
spike 300 VU → pulih 10 VU.

## 3. Hasil per fase

| Fase | Request | req/s | p95 ms | p99 ms | Error |
|---|---:|---:|---:|---:|---:|
| baseline (10 VU) | 1028 | 34 | 316 | 366 | 0,0% |
| ramp-20 | 2012 | 65 | 327 | 657 | 0,0% |
| ramp-40 | 3926 | 127 | 344 | 689 | 0,0% |
| ramp-80 | 5795 | 181 | 936 | 1843 | 0,0% |
| ramp-160 | 5547 | 150 | 2578 | 4213 | 0,0% |
| ramp-320 | 5749 | 164 | 4382 | 5420 | 0,0% |
| jeda | 294 | 27 | 612 | 897 | 0,0% |
| spike (300 VU) | 11900 | 153 | 4966 | 6689 | 0,0% |
| pulih (10 VU, termasuk penurunan) | 2294 | 56 | 2426 | 4000 | 0,0% |

Tidak ada respons 429 di fase mana pun, jadi yang terukur bukan rate limiter.

| Endpoint (seluruh uji) | Request | p95 ms | Error |
|---|---:|---:|---:|
| `GET /api/search` | 24127 | 555 | 0,0% |
| `GET /api/poems` | 9506 | 5147 | 0,0% |
| `POST /api/poems` | 4690 | 4560 | 0,0% |
| `GET /api/wordcloud/{id}` | 4868 | 2580 | 0,0% |
| `GET /api/kbbi/{id}` | 4722 | 2625 | 0,0% |

Integritas: 4691 puisi tersimpan, belum dianalisis 0, outbox tertunda 0, pesan antrean 0, DLQ 0;
antrean terkuras ±12 detik setelah beban berhenti.

## 4. Temuan

1. **Bottleneck pertama: layanan poem.** p95 yang diukur server (Prometheus) selama uji: poem 4,5 detik,
   search 0,48 detik, wordcloud, kbbi, dan auth ±0,01 detik. Wordcloud dan kbbi lambat dari sisi
   pengguna karena gateway bertanya ke poem lebih dulu.
2. **Kedua jenis server mendekati penuh.** Cuplikan CPU saat ramp 160 VU (2 vCPU per server, 100% =
   satu core): app-1 search 85% dan poem 74%; server data satu node RabbitMQ 77% dan MySQL 64%.
   Antrean `poem.q` sempat mencapai ±460 pesan lalu terkuras.
3. **`GET /api/poems` tidak berpaginasi:** parameter `limit` diabaikan dan semua puisi pengguna
   dikirim. Diduga ikut memperlambat poem; belum diuji terpisah.
4. **Beban berlebih membuat sistem lambat, bukan gagal:** tidak ada error selama ramp dan spike.
5. **Cache pencarian hampir tidak terpakai saat banyak submit:** setiap puisi baru membatalkan seluruh
   cache layanan search (paling cepat tiap 2 detik). Memperjarangnya (`CACHE_BUMP_INTERVAL`) belum diuji.
6. **Health check search dibuat tidak ikut antre.** Pada satu run dengan dua replika poem, autoheal
   menganggap search tidak sehat di 320 VU dan merestartnya (±10 detik error 502). `/health` search
   kini `async` agar tidak menunggu di antrean thread yang sama dengan pencarian. Ini langkah
   pencegahan: uji sebelum/sesudah tidak menunjukkan perbedaan waktu health check yang jelas.

## 5. Batasan

- Satu laptop sebagai pembangkit beban; latensi mutlak tidak sebanding dengan uji lokal di `slo.md`.
- VU bukan pengguna sungguhan (tanpa jeda berpikir).
- Satu kali uji pada data awal 1000 puisi; harapkan angka yang bervariasi, dan jangan dianggap
  berlaku untuk data yang jauh lebih banyak.
- Stress test ini tidak mematikan layanan. Kegagalan layanan diuji terpisah di
  [`Laporan-Uji-Produksi-Sandbox.md`](Laporan-Uji-Produksi-Sandbox.md).
- Tidak diuji: registrasi/login, ubah/hapus puisi, idempotency di bawah beban, dan pembuatan gambar
  (mati di sandbox).
- Data mentah (`loadtest/results/`) tidak di-commit.
