# Uji

| Folder | Tanpa Docker (Ardi) | Terhadap stack yang berjalan |
|---|---|---|
| `integration/` | `test_service_integration.py` | `test_integrasi_sistem.py` |
| `edge/` | `test_edge_cases.py` | `test_edge_sistem.py` |
| `scalable/` | `test_scalability.py` | `test_skalabilitas_sistem.py` |
| `ketahanan/` | | `test_ketahanan_sistem.py` (menghentikan container) |
| `live_docker/` | | `test_docker_suite.py` (Ardi) |

Uji beban ada di `loadtest/` (`kelas.sh`, `lengkap.sh`).

```bash
pip install -r tests/requirements.txt
docker compose up -d --build --wait
python -m pytest tests -v -s
```

Uji sistem hanya untuk stack Docker lokal biasa (bukan versi `deploy/ha/`).
