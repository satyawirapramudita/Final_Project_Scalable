# Laporan Pengujian Live Docker: Edge, Integration, dan Scalable Stress Testing

**Tanggal**: 1 Desember 2026  
**Target Lingkungan**: Live Docker Compose Stack (`http://localhost:8080` via Nginx Gateway — 2x `auth`, 2x `poem`, 2x `search`, 2x `wordcloud`, 2x `nlp-worker`, 2x `kbbi-linker`, MySQL 8, Redis 7, 3x RabbitMQ)  
**Suite Pengujian**: [test_docker_suite.py](file:///home/asistink/Work/finalScalable/Final_Project_Scalable/tests/live_docker/test_docker_suite.py)

---

## 1. Ringkasan Eksekutif

| Kategori Uji | Total Test | Passed | Failed | Status SLO |
|---|---:|---:|---:|---|
| **Edge Testing** | 11 | 11 | 0 | 0x HTTP 500 |
| **Integration Testing** | 1 | 1 | 0 | End-to-end `auth → poem → search → wordcloud → delete` lolos |
| **Scalable Stress Testing** | 2 | 2 | 0 | **Memenuhi SLO** (`p95 < 300ms`, `p99 < 500ms`, `err = 0.0%`) |
| **Total** | **14** | **14** | **0** | **100% Lulus** (`3.91s`) |

---

## 2. Investigasi Akar Masalah (*Systematic Debugging*)

Pada eksekusi awal terhadap Docker stack, ditemukan dua kendala yang telah diinvestigasi dan diselesaikan:
1. **Ketidaksesuaian Kontrak pada Integration Test**:
   - `POST /api/poems` ([main.py](file:///home/asistink/Work/finalScalable/Final_Project_Scalable/services/poem/app/main.py#L343)) mengembalikan key `id_puisi`, bukan `id` atau `poem_id`.
   - Endpoint `/api/search` dan `/api/wordcloud/{poem_id}` mewajibkan header `Authorization: Bearer <token>`.
   - Route layanan wordcloud ([main.py](file:///home/asistink/Work/finalScalable/Final_Project_Scalable/services/wordcloud/app/main.py#L110)) adalah `/api/wordcloud/{poem_id}`, bukan `/api/wordcloud`.
2. **Rate Limiter Nginx Gateway (`429 Too Many Requests`)**:
   - Konfigurasi default `docker-compose.yml` membatasi `API_RATE_LIMIT` (`20r/s`) per IP, sehingga burst request dari satu IP terblokir (`429`).
   - Sesuai prosedur [stress_test.py](file:///home/asistink/Work/finalScalable/Final_Project_Scalable/loadtest/stress_test.py), container `gateway` dinaikkan sementara (`API_RATE_LIMIT=100000r/s API_BURST=10000`) selama pengujian, lalu dikembalikan ke konfigurasi default `.env` setelah selesai.

---

## 3. Hasil Pengujian Detail (`pytest tests/live_docker/test_docker_suite.py -v -s`)

### A. Edge Testing (`11/11 PASSED`)
- `test_docker_edge_auth_malformed_tokens`: Token kosong, malformed, dan signature palsu pada `/api/auth/me` dan `POST /api/poems` ditolak dengan status `< 500`.
- `test_docker_edge_register_boundary_and_sqli` (5 kasus): Payload kosong, whitespace, SQLi (`' OR '1'='1' --`), dan input 300 karakter pada `/api/auth/register` ditangani tanpa HTTP 500.
- `test_docker_edge_search_special_chars_and_pagination` (5 kasus): Query kosong, karakter FTS (`*+-()"`), `limit=9999`, dan Unicode/emoji pada `/api/search` ditangani tanpa HTTP 500.

### B. Integration Testing (`1/1 PASSED`)
- `test_docker_integration_auth_poem_search_wordcloud_flow`:
  1. `POST /api/auth/register` (`201`) → `POST /api/auth/login` (`200`) → `GET /api/auth/me` (`200`).
  2. `POST /api/poems` (`201`, ekstrak `id_puisi`) → `GET /api/poems/{id}` (`200`).
  3. `GET /api/search?q=senja` (`200`) & polling `GET /api/wordcloud/{id}`.
  4. `DELETE /api/poems/{id}` (`200`/`204`) sebagai pembersihan data uji.

### C. Scalable Stress Testing (`2/2 PASSED` — Memenuhi SLO)

Target SLO ([slo.md](file:///home/asistink/Work/finalScalable/Final_Project_Scalable/docs/slo.md)): **p95 < 300 ms**, **p99 < 500 ms**, **error < 1%**.

#### 1) `GET /api/search?q=hujan`
| Workers | Requests | Throughput (r/s) | p50 (ms) | p95 (ms) | p99 (ms) | Error | SLO |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 20 | 71.6 | 2.7 | 4.1 | 4.1 | 0.0% | **OK** |
| 5 | 50 | 130.5 | 9.0 | 38.5 | 49.1 | 0.0% | **OK** |
| 15 | 100 | 213.2 | 25.3 | 77.6 | 92.7 | 0.0% | **OK** |
| 30 | 150 | 161.6 | 85.3 | 183.8 | 207.5 | 0.0% | **OK** |

#### 2) `GET /api/poems`
| Workers | Requests | Throughput (r/s) | p50 (ms) | p95 (ms) | p99 (ms) | Error | SLO |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 20 | 73.4 | 4.2 | 5.9 | 5.9 | 0.0% | **OK** |
| 10 | 60 | 202.6 | 17.5 | 42.8 | 56.3 | 0.0% | **OK** |
| 25 | 100 | 235.5 | 56.1 | 96.0 | 137.3 | 0.0% | **OK** |

---

## 4. Status Pasca-Pengujian
- Rate limiter Nginx Gateway telah dikembalikan ke konfigurasi default `.env` (`docker compose up -d --no-deps --force-recreate gateway`).
- Seluruh 14 skenario pengujian Live Docker lulus 100% dan memenuhi target SLO.
