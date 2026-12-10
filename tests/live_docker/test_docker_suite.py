"""Live Docker-targeted Edge, Integration, and Scalable Stress tests against http://localhost:8080."""

from __future__ import annotations

import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

BASE_URL = "http://localhost:8080"

# Butuh stack berjalan; rate limit gateway dinaikkan otomatis (tests/conftest.py).
pytestmark = pytest.mark.usefixtures("stack_siap")


def _percentile(latencies_ms: list[float], pct: float) -> float:
    ordered = sorted(latencies_ms)
    idx = max(0, min(len(ordered) - 1, int(len(ordered) * pct) - 1))
    return ordered[idx]


# ---------------------------------------------------------------------------
# 1. Edge Tests (Live Docker Gateway)
# ---------------------------------------------------------------------------


def test_docker_edge_auth_malformed_tokens():
    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        for header in ["", "Bearer", "Basic abc", "Bearer invalid.jwt.sig"]:
            r_me = client.get("/api/auth/me", headers={"Authorization": header})
            assert r_me.status_code < 500

            r_poem = client.post(
                "/api/poems",
                json={"judul": "Test", "isi": "Test isi", "kategori": "alam"},
                headers={"Authorization": header},
            )
            assert r_poem.status_code in (401, 403, 422)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"username": "", "password": "secret", "nama": "A"},
        {"username": "   ", "password": "   ", "nama": "   "},
        {"username": "' OR '1'='1' --", "password": "x", "nama": "SQLi"},
        {"username": "a" * 300, "password": "p" * 300, "nama": "n" * 300},
    ],
)
def test_docker_edge_register_boundary_and_sqli(payload: dict):
    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        resp = client.post("/api/auth/register", json=payload)
        assert resp.status_code < 500


@pytest.mark.parametrize(
    "params",
    [
        {"q": ""},
        {"q": "   "},
        {"q": "*+-()\"'"},
        {"q": "hujan", "limit": 9999, "page": 0},
        {"q": "senja_🌅_日本語"},
    ],
)
def test_docker_edge_search_special_chars_and_pagination(params: dict):
    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        resp = client.get("/api/search", params=params)
        assert resp.status_code < 500


# ---------------------------------------------------------------------------
# 2. Integration Test (Live Docker End-to-End Flow)
# ---------------------------------------------------------------------------


def test_docker_integration_auth_poem_search_wordcloud_flow():
    uid = uuid.uuid4().hex[:8]
    username = f"e2e_{uid}"
    password = "Password123!"

    with httpx.Client(base_url=BASE_URL, timeout=15.0) as client:
        # 1. Register
        reg = client.post(
            "/api/auth/register",
            json={"username": username, "password": password, "nama": f"Penyair {uid}"},
        )
        assert reg.status_code == 201

        # 2. Login
        login = client.post(
            "/api/auth/login",
            json={"username": username, "password": password},
        )
        assert login.status_code == 200
        token = login.json().get("token") or login.json().get("access_token")
        assert token
        headers = {"Authorization": f"Bearer {token}"}

        # 3. Verify /me
        me = client.get("/api/auth/me", headers=headers)
        assert me.status_code == 200

        # 4. Create poem
        judul = f"Senja Integrasi {uid}"
        create_resp = client.post(
            "/api/poems",
            json={
                "judul": judul,
                "isi": "Langit senja memerah di atas cakrawala kota.",
                "kategori": "alam",
            },
            headers=headers,
        )
        assert create_resp.status_code in (200, 201)
        data = create_resp.json()
        poem_id = data.get("id_puisi") or data.get("poem_id") or data.get("id")
        assert poem_id is not None

        # 5. Read poem
        get_resp = client.get(f"/api/poems/{poem_id}", headers=headers)
        assert get_resp.status_code == 200

        # 6. Search & Wordcloud (async event pipeline: poem -> outbox -> RabbitMQ -> nlp/wordcloud)
        search_resp = client.get("/api/search", params={"q": "senja"}, headers=headers)
        assert search_resp.status_code == 200

        wc_status = None
        for _ in range(15):
            wc_resp = client.get(f"/api/wordcloud/{poem_id}", headers=headers)
            wc_status = wc_resp.status_code
            if wc_status == 200:
                break
            time.sleep(0.2)
        assert wc_status in (200, 202, 404)

        # 7. Cleanup
        del_resp = client.delete(f"/api/poems/{poem_id}", headers=headers)
        assert del_resp.status_code in (200, 204)


# ---------------------------------------------------------------------------
# 3. Scalable / Stress Tests (Live Docker Stepped Ramp-Up + SLO Check)
# ---------------------------------------------------------------------------


def _get_auth_headers() -> dict[str, str]:
    uid = uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE_URL, timeout=10.0) as c:
        c.post(
            "/api/auth/register",
            json={"username": f"stress_{uid}", "password": "Password123!", "nama": "Stress"},
        )
        login = c.post(
            "/api/auth/login",
            json={"username": f"stress_{uid}", "password": "Password123!"},
        )
        token = login.json().get("token") or login.json().get("access_token")
        return {"Authorization": f"Bearer {token}"}


def test_docker_scalable_search_stepped_stress():
    """Stepped stress test against live Docker /api/search (SLO: p95 < 300ms, p99 < 500ms, err < 1%)."""
    headers = _get_auth_headers()
    stages = [
        (1, 20),
        (5, 50),
        (15, 100),
        (30, 150),
    ]

    for workers, total_reqs in stages:
        latencies: list[float] = []
        t_stage = time.perf_counter()

        def _hit(_: int) -> int:
            with httpx.Client(base_url=BASE_URL, timeout=10.0) as c:
                t0 = time.perf_counter()
                r = c.get("/api/search", params={"q": "hujan"}, headers=headers)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                return r.status_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            statuses = list(pool.map(_hit, range(total_reqs)))

        elapsed = time.perf_counter() - t_stage
        errors = sum(1 for s in statuses if s != 200)
        err_rate = (errors / total_reqs) * 100.0
        p50 = statistics.median(latencies)
        p95 = _percentile(latencies, 0.95)
        p99 = _percentile(latencies, 0.99)
        rps = total_reqs / elapsed

        print(
            f"\n[DOCKER-STRESS][search] workers={workers:2d} reqs={total_reqs:3d} "
            f"rps={rps:6.1f} p50={p50:5.1f}ms p95={p95:5.1f}ms p99={p99:5.1f}ms err={err_rate:.1f}%"
        )
        assert err_rate < 1.0
        assert p95 < 300.0
        assert p99 < 500.0


def test_docker_scalable_poem_read_stepped_stress():
    """Stepped stress test against live Docker /api/poems (SLO: p95 < 300ms, err < 1%)."""
    headers = _get_auth_headers()
    stages = [
        (1, 20),
        (10, 60),
        (25, 100),
    ]

    for workers, total_reqs in stages:
        latencies: list[float] = []
        t_stage = time.perf_counter()

        def _hit(_: int) -> int:
            with httpx.Client(base_url=BASE_URL, timeout=10.0) as c:
                t0 = time.perf_counter()
                r = c.get("/api/poems", headers=headers)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                return r.status_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            statuses = list(pool.map(_hit, range(total_reqs)))

        elapsed = time.perf_counter() - t_stage
        errors = sum(1 for s in statuses if s != 200)
        err_rate = (errors / total_reqs) * 100.0
        p50 = statistics.median(latencies)
        p95 = _percentile(latencies, 0.95)
        p99 = _percentile(latencies, 0.99)
        rps = total_reqs / elapsed

        print(
            f"\n[DOCKER-STRESS][poems]  workers={workers:2d} reqs={total_reqs:3d} "
            f"rps={rps:6.1f} p50={p50:5.1f}ms p95={p95:5.1f}ms p99={p99:5.1f}ms err={err_rate:.1f}%"
        )
        assert err_rate < 1.0
        assert p95 < 300.0
