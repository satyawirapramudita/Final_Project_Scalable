# Demo Kelas — Stress Test di AWS (6 menit beban, ±8 menit total)

Stress test di sini berarti sengaja "menyerang" sistem sendiri dengan beban terukur, untuk melihat
**kapan mulai kewalahan, berapa banyak pengguna yang sanggup ditampung, dan berapa lama pulih**.

Target SLO: [`docs/slo.md`](slo.md). Uji lain: [`docs/Stress-Test-AWS.md`](Stress-Test-AWS.md).

| Bagian | Isi |
|---|---|
| [A](#a-sekali-saja-h-1) | Pasang alat (sekali saja, H-1) |
| [B](#b-hari-demo-tanpa-ai) | **Hari demo tanpa AI** (jalur utama) |
| [C](#c-alternatif-dengan-asisten-ai) | Alternatif dengan asisten AI |
| 1–6 | Isi uji, cara membaca hasil, kegagalan, angka gladi |

---

## A. Sekali saja (H-1)

Untuk laptop Windows. Buka **PowerShell**, jalankan satu per satu:

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.13
winget install -e --id Amazon.AWSCLI
winget install -e --id GrafanaLabs.k6
```

Tutup PowerShell, buka **Git Bash** (dari Start menu), lalu pastikan keempatnya menjawab:

```bash
git --version; python --version; aws --version; k6 version
```

- `python: command not found` atau diarahkan ke Microsoft Store: pasang Python dari python.org dan
  centang **Add python.exe to PATH**.
- `k6` atau `aws` tidak ditemukan: tutup semua jendela Git Bash, buka lagi.

Lalu ambil kode:

```bash
cd ~
git clone https://github.com/satyawirapramudita/Final_Project_Scalable
```

Semua perintah di bawah dijalankan di **Git Bash**, dari satu laptop yang sama.

---

## B. Hari demo (tanpa AI)

Mulai **minimal 40 menit** sebelum giliran: deploy ±11 menit, kamus ±2 menit, uji <10 menit, sisanya
cadangan. Sesi sandbox baru = server baru, jadi langkah B1–B5 diulang tiap sesi.

### B1. Nyalakan lab dan salin kredensial

1. Halaman lab: **Start Lab**, tunggu lampu **AWS** hijau. Lihat timer: butuh lebih dari 1 jam.
2. Klik **AWS Details** → **AWS CLI: Show** → salin seluruh isinya.
3. Di Git Bash:
   ```bash
   mkdir -p ~/.aws && cat > ~/.aws/credentials
   ```
   Tempel (klik kanan → Paste), tekan **Enter**, lalu **Ctrl+D**.
4. Periksa:
   ```bash
   export AWS_DEFAULT_REGION=us-east-1
   aws sts get-caller-identity
   ```
   Harus menampilkan nomor akun, bukan error.

Kredensial itu memberi akses ke akun lab-mu: jangan dikirim di chat dan jangan di-commit.

### B2. Siapkan repo

```bash
cd ~/Final_Project_Scalable
git pull
```

### B3. Deploy (±11 menit)

```bash
bash deploy/sandbox/deploy.sh buat
```

- Pesan `mode group ditolak ... InvalidArgument` **normal**.
- Berhasil bila `Smoke test` menampilkan `200` (health dan CloudFront `/`) dan `401` (dua baris `/api`).
- Catat alamat `CloudFront : https://....cloudfront.net/`.
- Terputus di tengah jalan: **jangan** ulangi `buat` (server jadi dobel). Ikuti "Bila terputus" di
  [`deploy/sandbox/README.md`](../deploy/sandbox/README.md).

### B4. Tunggu kamus dan cek aplikasi

```bash
bash deploy/sandbox/deploy.sh kbbi-status      # ulangi sampai muncul SELESAI
```

Buka alamat CloudFront: daftar akun, kirim satu puisi, cari "senja", klik satu hasil.

### B5. (Opsional) Grafana di layar

Grafana berjalan di app-1 dan hanya mendengarkan di dalam server, jadi dibuka lewat **tunnel SSH**
dari laptop yang sama dengan yang menjalankan `deploy.sh buat` (password-nya hanya ada di laptop itu).
Siapkan **sebelum** B6, karena selama uji jendela pertama dipakai k6.

1. **Unduh kunci SSH.** Halaman lab → **AWS Details** → di baris **SSH key** klik **Download PEM**.
   Pindahkan ke folder `~/.aws`, di samping file `credentials`, agar semua kunci lab ada di satu tempat
   (bila browser menamainya `labsuser (1).pem`, ganti nama sumbernya):
   ```bash
   mkdir -p ~/.aws && mv ~/Downloads/labsuser.pem ~/.aws/labsuser.pem && chmod 400 ~/.aws/labsuser.pem
   ```
   Kunci ini berlaku untuk akun lab-mu; cukup sekali per akun.
2. **Lihat IP publik app-1** (baris `app-1 ... publik <IP>`):
   ```bash
   bash deploy/sandbox/deploy.sh info
   ```
3. **Buka tunnel** di jendela Git Bash **kedua**:
   ```bash
   ls ~/.aws/labsuser.pem                             # pastikan file kuncinya ada
   ssh -i ~/.aws/labsuser.pem -L 3000:127.0.0.1:3000 ec2-user@<IP publik app-1>
   ```
   - Pertama kali muncul `Are you sure you want to continue connecting`: ketik `yes`.
   - Peringatan `post-quantum key exchange`: abaikan.
   - Berhasil bila muncul prompt `[ec2-user@ip-... ~]$`. **Biarkan jendela ini terbuka**; menutupnya
     memutus Grafana.
4. **Ambil password** di jendela pertama:
   ```bash
   grep GRAFANA ~/.poetify-sandbox/secrets.env
   ```
5. **Login.** Buka http://localhost:3000 di browser, user `admin`, password dari langkah 4.
   Menu **Dashboards** → **Puisi: ringkasan sistem**. Kanan atas: rentang **Last 15 minutes**,
   refresh **5s**.

Panel yang enak ditunjukkan saat B6 berjalan:

| Panel | Yang terlihat |
|---|---|
| Request/detik per layanan | Naik tiap langkah ramp, melonjak saat spike |
| SLO latensi (p95, p99) | Poem naik setelah ±160 VU, search tetap rendah (bottleneck) |
| Error 5xx | Tetap 0 |
| Kedalaman queue | Terisi oleh submit, terkuras di akhir |

Metrik diambil dari app-1 dan app-2. Ambil screenshot **sebelum** sesi lab habis; datanya ikut terhapus.

| Masalah | Penyebab dan solusi |
|---|---|
| `Identity file ... not accessible` lalu `Permission denied (publickey...)` | File kunci tidak ada di path itu. Ulangi langkah 1; cek dengan `ls ~/.aws/labsuser.pem` |
| `UNPROTECTED PRIVATE KEY FILE` / `bad permissions` | Jalankan `chmod 400` pada file kunci |
| `Connection timed out` | IP salah atau server sudah dihapus; cek lagi dengan `deploy.sh info` |
| localhost:3000 tidak terbuka | Jendela tunnel tertutup; ulangi langkah 3 |
| Password salah | Password dibuat per deploy; ambil dari laptop yang menjalankan `buat` |

Lewati saja bila tidak lancar; stress test tidak membutuhkan Grafana.

### B6. Jalankan stress test (giliranmu, ±8 menit)

```bash
cd ~/Final_Project_Scalable
bash loadtest/kelas.sh
```

Hanya itu. Skrip menyiapkan token, menaikkan rate limit, menjalankan semua fase, menunggu antrean
terkuras, mencetak ringkasan, lalu mengembalikan rate limit.

- ±1½ menit pertama hanya persiapan; seluruh skrip ±8 menit. Boleh dijalankan sedikit sebelum giliran.
- Layar k6 diam selama beban berjalan; jelaskan fase memakai tabel di bagian 1.
- **Jalankan sekali saja per deploy.** Sisa data uji membuat run berikutnya lebih lambat.
- Jangan unduh atau streaming apa pun di laptop: beban dikirim dari laptop ini.

Hasil tersimpan di `loadtest/results/kelas-<waktu>/` (`ringkasan.txt` untuk ditunjukkan).

**Versi singkat (slot demo ±5 menit):** `SCALE=0.5 bash loadtest/kelas.sh`. Fase dan campuran sama,
setiap fase setengah lebih pendek (beban ±3 menit, total ±5 menit). Laporan tetap memakai versi penuh.

**Cadangan: beban dari dalam AWS** (hanya bila internet laptop tidak stabil saat uji coba sebelum maju;
cara bawaan tetap dari laptop):

```bash
bash deploy/sandbox/deploy.sh k6      # sekali per deploy, ±5 menit; lakukan SEBELUM maju
bash loadtest/kelas.sh --aws
```

k6 berjalan di server ke-4 (`t3.small`) di region yang sama dan menembak IP privat app-1, jadi Wi-Fi
yang tersendat tidak lagi membuat fase tampak kewalahan. Laptop hanya memulai uji dan mencetak progres
tiap ±20 detik; Grafana tetap bisa dibuka seperti biasa. Angkanya **tidak sebanding** dengan run dari
laptop (tanpa perjalanan Indonesia-AS), jadi sebutkan sumbernya saat presentasi. `hapus` dan End Lab
ikut menghapus server ke-4. CPU penembak tercatat di `cpu-saat-ramp.txt`: di atas ±70% berarti alat
beban yang menjadi batas.

### B7. Setelah demo

1. Salin folder `loadtest/results/kelas-<waktu>/` dan screenshot Grafana **sebelum** sesi habis.
2. Hemat kredit: `bash deploy/sandbox/deploy.sh hapus` (±5 menit), atau akhiri sesi lab.

### Rekaman cadangan

Saat gladi, rekam layar selama B6 (Windows: **Win+Shift+R**, atau OBS) dan simpan videonya. Putar bila
deploy atau jaringan bermasalah di kelas, dan katakan bahwa itu rekaman gladi.

---

## C. Alternatif: dengan asisten AI

Butuh asisten yang **bisa menjalankan perintah di laptop** (mis. Claude Code), bukan chatbot di
browser. Alat di bagian A tetap diperlukan. Buka folder repo di asisten, **Start Lab**, lalu kirim:

> Ini kredensial AWS Sandbox saya: (tempel dari AWS Details → AWS CLI).
> Baca docs/Demo-Kelas-AWS.md dan deploy/sandbox/README.md. Deploy Poetify (jangan buat server
> ganda), tunggu KBBI selesai, beri tahu alamat CloudFront, lalu tunggu perintah saya sebelum
> menjalankan loadtest/kelas.sh. Setelah uji, jelaskan hasilnya.

Berikan kredensial hanya ke alat yang kamu percaya dan pastikan aturan kelas mengizinkan. Tetap
pelajari bagian B: bila asistennya gagal atau internetnya bermasalah, kamu yang menjalankan.

---

## 1. Fase uji

Beban: 50% search, 20% daftar puisi, 10% wordcloud, 10% kbbi, **10% submit puisi** (submit melewati
RabbitMQ ke nlp-worker, wordcloud, kbbi-linker, dan search).

| Waktu beban | Fase | Beban (VU) | Yang dijawab |
|---|---|---|---|
| 0:00–0:30 | `baseline` | 10 | Kondisi normal |
| 0:30–3:50 | `ramp-20` … `ramp-320` | 20, 40, 80, 160, 320 (±40 dtk per tahap) | Kapan mulai kewalahan, berapa yang sanggup |
| 3:50–4:10 | `jeda` | 10 | |
| 4:10–5:20 | `spike` | melonjak ke 300 | Tahan lonjakan mendadak? |
| 5:20–6:00 | `pulih` | 10 | Berapa lama pulih |

- **VU (virtual user)** mengirim request terus-menerus tanpa jeda, jauh lebih agresif daripada orang
  sungguhan; jangan disebut "320 pengguna asli".
- VU bergantian memakai **50 identitas uji** (token dibuat langsung, bukan akun terdaftar), jadi login
  dan registrasi tidak ikut diuji. Puisi contoh milik user 99.
- Tidak diuji di sini: login, ubah/hapus puisi, dan matinya layanan. Kegagalan layanan diuji terpisah
  ([`Laporan-Uji-Produksi-Sandbox.md`](Laporan-Uji-Produksi-Sandbox.md)); demo manual di bagian 5.
- Rate limit gateway app-1 dinaikkan selama uji; tanpa itu yang terukur adalah limiter.

---

## 2. Cara membaca hasil

- **Mulai kewalahan:** tahap ramp pertama dengan p95 > 1000 ms atau error > 1%. Ambangnya bukan SLO
  300 ms karena k6 di laptop ikut mengukur perjalanan ke `us-east-1`; sebutkan itu saat demo.
- **Pulih dari spike:** sejak fase `pulih` sampai p95 dan error kembali di bawah ambang. Angka ±10
  detik berarti pulih begitu beban turun (penurunannya sendiri 10 detik).
- **Integritas:** semua puisi yang tersimpan sudah `done`, outbox 0, antrean 0, DLQ 0.
- Bila CPU **kedua** server (app-1 dan data) rendah tetapi throughput mentok, yang mentok laptop atau
  jaringannya.
- **Lambat di 160 VU ke atas itu wajar** (sudah melewati titik jenuh). Pada gladi, daftar dan submit
  puisi yang paling lambat (poem), sedangkan search tetap cepat (p95 ±0,6 detik). Jawaban singkat bila
  ditanya: "Layanan poem jenuh lebih dulu, jadi request mengantre: melambat, bukan gagal, dan pulih
  saat beban turun."

**Satu kalimat kesimpulan demo** (isi dengan angka run-mu sendiri):

> "Sistem masih sehat sampai … VU (… req/s) dan mulai kewalahan di … VU; setelah lonjakan 300 VU
> pulih dalam … detik, tanpa request gagal dan tanpa puisi yang hilang."

---

## 3. Angka gladi (30 Nov 2026, deploy baru)

| | Hasil |
|---|---|
| Masih sehat | 80 VU |
| Mulai kewalahan | 160 VU |
| Throughput tertinggi | 181 req/s |
| Pulih dari spike | ±10 s |
| Request gagal | 0 |
| Data tertinggal | tidak ada |
| Total waktu skrip | ±8 menit |

Bottleneck pertama: layanan poem; saat ramp, CPU app-1 dan server data sama-sama mendekati penuh. Rincian: [`Laporan-Stress-Test-Sandbox.md`](Laporan-Stress-Test-Sandbox.md).
Satu kali uji; harapkan angka yang sedikit berbeda.

---

## 4. Jika ada yang tidak sesuai rencana

| Kejadian | Reaksi cepat |
|---|---|
| `k6 tidak ditemukan` | Buka ulang Git Bash; atau `K6=/path/ke/k6.exe bash loadtest/kelas.sh` |
| `ExpiredToken` / `UnauthorizedOperation` | Kredensial lama: ulangi B1 (sesi lab masih hidup?) |
| `/health tidak menjawab` | Sesi lab habis atau IP berubah; cek `bash deploy/sandbox/deploy.sh info` |
| Banyak 429 di tabel | Rate limit gagal dinaikkan; cek `/opt/poetify/.env` di app-1 |
| Skrip dihentikan (Ctrl+C) | Skrip memulihkan rate limit sendiri; pastikan dengan `bash deploy/sandbox/deploy.sh jalankan app-1 'docker ps'` |
| Antrean belum terkuras setelah 5 menit | Catat sebagai temuan (analisis tertinggal di belakang submit) |
| Waktu demo tidak cukup | Putar rekaman gladi |

**Aturan emas:** apa pun yang gagal, jadikan temuan, jangan disembunyikan.

---

## 5. Tambahan manual (bila ditanya)

**Mematikan poem sendiri.** Hanya ada satu replika per server, jadi perintah ini membuat daftar/submit
puisi, wordcloud, dan kbbi di app-1 gagal sementara, sedangkan search tetap jalan. `docker compose start` gagal di server aplikasi ("missing dependency
rabbit-2"), jadi nyalakan dengan `up -d --no-deps`:

```bash
C='cd /opt/poetify && docker compose -f docker-compose.yml -f deploy/sandbox/app.yml'
bash deploy/sandbox/deploy.sh jalankan app-1 "$C stop poem"
bash deploy/sandbox/deploy.sh jalankan app-1 "$C up -d --no-deps poem"
```

**Failover gateway (±60 detik, di luar skrip).**

```bash
bash deploy/sandbox/deploy.sh jalankan app-1 'docker stop puisi-gateway'
# buka/cari di aplikasi lewat alamat CloudFront: pencarian tetap jalan (dilayani app-2)
bash deploy/sandbox/deploy.sh jalankan app-1 'docker start puisi-gateway'
```

Yang dibuktikan: SPOF gateway dimitigasi dengan 2 gateway di mesin berbeda + failover CloudFront.
Batasan: hanya GET/HEAD/OPTIONS; di sandbox, POST selalu ke app-1 (jadi login dan submit gagal selama
gateway-a mati).

---

## 6. Yang dipakai untuk Tabel Analisis Risiko

Setiap baris tabel risiko kini punya bukti:

| Titik kritis | Bukti (dari mana) | Dampak | Solusi terpasang |
|---|---|---|---|
| Gateway (SPOF) | Rehearsal lokal: kill → outage ±18 dtk; live AWS: origin group gateway-b | Total outage tanpa mitigasi | 2 gateway + CloudFront failover, autoheal |
| Sync path (poem) | Uji terpisah: poem di app-1 dihentikan → wordcloud 503 di app-1, search tetap 200; stress test: poem jenuh pertama | Data turunan tak terjangkau | Replika poem, timeout 3 dtk, cache stale, breaker search |
| Async (RabbitMQ) | Rehearsal: broker mati → outbox 5 pending → drain 0 | Tulis tetap sukses, async tertunda | Outbox + publisher confirms + quorum queue |
| Data (MySQL) | Rehearsal: kill → RTO ±6 dtk, 5xx window | API DB gagal | Backup harian + S3, pool ping=1 |
| Data (Redis) | Rehearsal: stop → idempotency fail-open → 2 baris | Duplikasi saat Redis mati | Breaker Redis; catat gap → Sentinel |
| Observability | Rehearsal: `/health` 200 saat MySQL mati; alert Prometheus aktif | Deteksi manual | Alert rules (DLQ, outbox, breaker, 5xx) |

Stress test mengisi kapasitas dan bottleneck; baris lain dari uji ketahanan dan rehearsal.
