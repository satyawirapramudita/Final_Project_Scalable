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

Server meng-clone repo dari GitHub, jadi cabang yang dipakai harus sudah di-push.

```bash
HA=1 BRANCH=feat/ha-cluster bash deploy/sandbox/deploy.sh buat
bash deploy/sandbox/deploy.sh info
bash deploy/sandbox/deploy.sh hapus
```

**Belum pernah dijalankan di AWS.**

## Yang masih tunggal

- Prometheus dan Grafana (hanya di app-1); pengguna tidak terdampak bila mati.
- Satu region AWS.
- Bila **ketiga** node MySQL mati bersamaan, klaster dipulihkan manual:
  `bash deploy/ha/klaster.sh pulihkan` di data-1.
- `loadtest/kelas.sh --aws` dan `loadtest/lengkap.sh --aws` masih menganggap ada satu server
  data (`puisi-mysql`); perlu disesuaikan sebelum dipakai di versi HA.
