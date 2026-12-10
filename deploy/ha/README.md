# Versi tanpa titik kegagalan tunggal (HA)

Versi 3 server (`deploy/sandbox/`) tetap ada. Versi ini menambah redundansi tanpa mengubah
kode layanan.

| Komponen | Versi 3 server | Versi HA |
|---|---|---|
| Server aplikasi | CloudFront ke app-1; tulis tidak pindah ke app-2 | Application Load Balancer ke app-1 dan app-2 |
| MySQL | 1 instans | InnoDB Cluster 3 node; MySQL Router di tiap server aplikasi |
| Redis | 1 instans | 3 node + 3 Sentinel; HAProxy di tiap server aplikasi |
| RabbitMQ | 3 node di satu server | 3 node di tiga server |
| Server | 3 | 5 (+1 untuk k6) |

## Laptop

```bash
bash deploy/ha/lokal.sh naik     # bentuk klaster lalu jalankan aplikasi di atasnya
bash deploy/ha/lokal.sh turun    # kembali ke stack biasa
bash deploy/ha/klaster.sh status
```

Data klaster memakai volume sendiri; data stack biasa tidak disentuh.

## AWS Sandbox

Server meng-clone cabang `main` dari GitHub (BRANCH=... untuk cabang lain yang sudah di-push).

```bash
HA=1 bash deploy/sandbox/deploy.sh buat
bash deploy/sandbox/deploy.sh info
bash deploy/sandbox/deploy.sh hapus
```

**Belum pernah dijalankan di AWS.**

## Uji

Skrip mengenali sendiri apakah yang dituju versi klaster atau versi 3 server.

```bash
bash loadtest/gagal.sh --aws      # matikan MySQL primary, Redis master, satu server data, app-1
bash loadtest/lengkap.sh --aws    # stress test lengkap (SOAK=15m untuk soak pendek)
bash loadtest/kelas.sh --aws      # stress test seperti demo kelas
```

`--aws` menjalankan k6 di server tambahan dalam AWS. Tanpa `--aws`, `gagal.sh` dan
`lengkap.sh` menguji stack di laptop. Hasil disimpan di `loadtest/results/`.

## Yang masih tunggal

- Prometheus dan Grafana (hanya di app-1); pengguna tidak terdampak bila mati.
- Satu region AWS.
- Bila **ketiga** node MySQL mati bersamaan, klaster dipulihkan manual:
  `bash deploy/ha/klaster.sh pulihkan` di data-1.
