# Script Demo Stress Test Poetify (2 orang)

- **A (operator):** memegang laptop, menjalankan perintah, menunjuk layar.
- **B (narator):** menjelaskan ke kelas.

Durasi ±10 menit: pembukaan ±1 menit, skrip uji ±8 menit, penutup ±1 menit. Tanya jawab terpisah.

## Sebelum maju (A)

- [ ] Deploy selesai dan `kbbi-status` sudah `SELESAI`.
- [ ] Website CloudFront terbuka dan sudah login; sudah pernah mengirim satu puisi.
- [ ] Grafana terbuka (opsional): dashboard **Puisi: ringkasan sistem**, **Last 15 minutes**, refresh **5s**.
- [ ] Git Bash di folder proyek, font diperbesar, `bash loadtest/kelas.sh` sudah diketik tapi belum di-Enter.
- [ ] Laptop dicolok, mode sleep mati, sisa timer lab lebih dari 20 menit.

## 1. Pembukaan (±1 menit)

**B:** "Selamat pagi/siang. Kami dari Tim B. Aplikasi kami Poetify, aplikasi puisi yang dipecah menjadi
beberapa microservice: auth, poem, pencarian, word cloud, KBBI, dan worker analisis, dengan Nginx
sebagai gateway. Antar-layanan berkomunikasi lewat RabbitMQ, dengan MySQL dan Redis untuk data."

**A:** *(tampilkan website, cari "senja", buka satu hasil)* "Ini aplikasinya, berjalan di AWS: tiga
server t3.small, satu untuk data dan dua untuk aplikasi, dengan frontend di S3 dan CloudFront."

**B:** "Hari ini kami melakukan stress test. Tiga pertanyaannya: kapan sistem mulai kewalahan, berapa
banyak pengguna yang sanggup ditampung, dan berapa lama pulih setelah lonjakan."

## 2. Mulai uji

**A:** *(tekan Enter)* `bash loadtest/kelas.sh`

**B** *(selama bagian "Persiapan", ±1 menit)*: "Bebannya dibuat oleh k6 dari laptop ini, langsung ke
server aplikasi pertama. Campurannya 50% pencarian, 20% daftar puisi, 10% word cloud, 10% KBBI, dan
10% kirim puisi. Rate limit gateway kami naikkan sementara, supaya yang terukur adalah sistemnya,
bukan pembatas request."

**B:** "VU artinya virtual user. Ia mengirim request terus-menerus tanpa jeda, jadi satu VU jauh lebih
berat daripada satu orang sungguhan. Sebuah tahap kami sebut sehat bila 95% request selesai dalam
1 detik dan error tidak lebih dari 1%."

## 3. Selama beban berjalan (6 menit)

Waktu dihitung sejak layar menampilkan **"Beban dimulai"**. A menyalakan timer saat itu; layar k6 diam
selama beban berjalan.

### 0:00 Baseline (10 VU)

**B:** "Ini kondisi normal, 10 VU, sebagai pembanding. Pada latihan kami p95-nya sekitar 0,3 detik,
sebagian besar karena jarak dari Indonesia ke server di Amerika."

**A:** *(Grafana)* "Grafik request per detik mulai naik."

### 0:40 Ramp 20 dan 40 VU

**B:** "Sekarang beban dinaikkan bertahap: 20, 40, 80, 160, lalu 320 VU. Di 20 dan 40, jumlah request
per detik naik mengikuti jumlah VU dan latensi hampir tidak berubah."

### 2:00 Ramp 80 VU

**B:** "80 VU adalah tahap sehat terakhir pada latihan kami. Throughput tertingginya di sini, sekitar
181 request per detik, dan p95 sudah mendekati 1 detik."

### 2:40 Ramp 160 VU

**B:** "Di sinilah sistem mulai kewalahan. Pengguna bertambah dua kali, tetapi request per detik tidak
ikut naik. Request tambahan hanya mengantre."

**A:** *(panel SLO latensi)* "Submit puisi naik tajam, sedangkan pencarian tetap jauh lebih cepat."

### 3:20 Ramp 320 VU

**B:** "Bottleneck pertama kami adalah layanan poem. Word cloud dan KBBI ikut terasa lambat karena
gateway bertanya ke layanan poem lebih dulu. Yang penting: sistem melambat, bukan gagal."

**A:** *(panel Error 5xx)* "Tidak ada error."

### 3:50 Jeda (10 VU)

**B:** "Beban diturunkan sebentar sebelum lonjakan."

### 4:10 Spike (300 VU)

**B:** "Ini spike: beban melompat dari 10 ke 300 VU dalam 10 detik, seperti saat sebuah tautan
tiba-tiba ramai dibuka."

**A:** *(panel Kedalaman queue)* "Kiriman puisi masuk antrean RabbitMQ. Analisisnya dikerjakan worker di
belakang, jadi pengguna tidak perlu menunggu analisis selesai."

### 5:20 Pulih (10 VU)

**B:** "Beban kembali normal. Yang kami lihat sekarang adalah seberapa cepat sistem pulih. Pada latihan,
sekitar 10 detik."

## 4. Hasil (setelah "Hasil" muncul)

**A:** *(tunjuk tabel, lalu baris "LULUS")* "Ini hasil run barusan."

**B** *(isi dari layar; jangan memakai angka latihan)*:

> "Sistem masih sehat sampai **___ VU** dan mulai kewalahan di **___ VU**. Throughput tertinggi
> **___ request per detik**. Setelah lonjakan, pulih dalam **___ detik**. Error **___**."

**A:** "Semua puisi yang dikirim tersimpan dan selesai dianalisis. Outbox, antrean, dan dead-letter
queue kosong, jadi tidak ada data yang hilang."

## 5. Penutup

**B:** "Kesimpulannya: di bawah beban berlebih, sistem kami melambat tetapi tidak kehilangan data, dan
pulih sendiri saat beban turun. Yang perlu diperbaiki lebih dulu adalah layanan poem, termasuk daftar
puisi yang belum memakai pagination. Terima kasih, kami siap menerima pertanyaan."

---

## Angka latihan (30 November 2026)

| | Hasil |
|---|---|
| Sehat sampai | 80 VU |
| Mulai kewalahan | 160 VU |
| Throughput tertinggi | 181 req/s |
| p95 di 320 VU / spike | 4,4 / 5,0 detik |
| p95 pencarian (seluruh uji) | 0,56 detik |
| Pulih dari spike | ±10 detik |
| Request gagal | 0 |

Angka run di kelas boleh berbeda; sebutkan yang muncul di layar.

## Kemungkinan pertanyaan

| Pertanyaan | Jawaban singkat | Penjawab |
|---|---|---|
| Kenapa poem yang paling lambat? | Daftar dan submit puisi ada di sana, dan layanan lain juga bertanya ke poem lewat gateway. Daftar puisi belum berpaginasi; kami duga itu ikut berpengaruh, belum diuji terpisah. | B |
| Kenapa tidak ditambah replika saja? | Saat beban tinggi, CPU server aplikasi dan server data sama-sama mendekati penuh. Menambah replika di server yang sama belum tentu menambah kapasitas. | B |
| 80 VU itu berapa pengguna sungguhan? | Tidak bisa disamakan. VU tidak punya jeda berpikir, jadi pengguna sungguhan yang tertampung seharusnya lebih banyak, tetapi tidak kami ukur. | B |
| Kenapa ambangnya 1 detik, padahal SLO 300 ms? | Latensi diukur dari laptop di Indonesia; saat beban ringan pun sudah sekitar 0,3 detik. | B |
| Bagaimana kalau ada layanan yang mati? | Diuji terpisah pada 28 November: gateway, layanan poem, satu node RabbitMQ, MySQL, dan idempotency. Kelimanya lulus. | A |
| Kenapa puisi tidak hilang? | Poem memakai outbox, antrean RabbitMQ bertipe quorum di tiga node, dan pesan gagal masuk dead-letter queue. | A |

## Bila ada yang tidak berjalan

| Kejadian | A melakukan | B mengatakan |
|---|---|---|
| Grafana tidak terbuka | Lewati | "Kita lihat hasilnya langsung dari k6." |
| Layar lama diam | Tunggu; jangan Ctrl+C | Jelaskan fase yang sedang berjalan |
| Skrip gagal atau jaringan putus | Putar rekaman latihan | "Ini rekaman latihan kami dengan skrip yang sama." |
| Ada error pada hasil | Tunjukkan apa adanya | Sebutkan fase dan persentasenya |
