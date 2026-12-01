"""Scalable testing suite: concurrency, throughput, thread-safety, and p95 latency bounds."""

from __future__ import annotations

import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from services.search.app.textutil import make_snippet, tokenize
from shared.redis_breaker import RedisBreaker
from shared.security import create_token, decode_token


def _percentile(latencies_ms: list[float], pct: float) -> float:
    ordered = sorted(latencies_ms)
    idx = max(0, min(len(ordered) - 1, int(len(ordered) * pct) - 1))
    return ordered[idx]


def _p95(latencies_ms: list[float]) -> float:
    return _percentile(latencies_ms, 0.95)


def test_concurrent_jwt_mint_and_decode_throughput():
    total = 500
    latencies: list[float] = []

    def _work(i: int) -> str:
        t0 = time.perf_counter()
        tok = create_token(user_id=i, username=f"user_{i}")
        decoded = decode_token(tok)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        return decoded["sub"]

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(_work, range(total)))

    assert len(results) == total
    assert results[0] == "0"
    assert results[-1] == str(total - 1)
    assert _p95(latencies) < 50.0


def test_concurrent_redis_breaker_thread_safety_under_failure_storm():
    class _FailingClient:
        def ping(self):
            raise ConnectionError("redis unreachable")

    breaker = RedisBreaker(_FailingClient(), name="scale-storm", probe_interval=10.0)

    def _call(i: int) -> str:
        if i % 5 == 0:
            return breaker.run(lambda: (_ for _ in ()).throw(ConnectionError("boom")), default="fallback")
        return breaker.run(lambda: "ok", default="fallback")

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(_call, range(200)))

    assert len(results) == 200
    assert all(r in ("ok", "fallback") for r in results)
    assert breaker.available is False


def test_concurrent_search_tokenization_and_snippet_throughput():
    sample_text = (
        "Di bawah langit senja Yogyakarta, angin berhembus pelan membawa aroma hujan "
        "yang jatuh di atas dedaunan tua dan jalanan berbatu."
    )
    total = 1000
    t0 = time.perf_counter()

    def _process(i: int) -> int:
        tokens = tokenize(f"Puisi #{i}: {sample_text}")
        snippet = make_snippet(sample_text, ["hujan", "senja"])
        assert "hujan" in snippet.lower()
        return len(tokens)

    with ThreadPoolExecutor(max_workers=8) as pool:
        counts = list(pool.map(_process, range(total)))

    elapsed = time.perf_counter() - t0
    assert len(counts) == total
    assert all(c > 5 for c in counts)
    assert elapsed < 2.0


def test_concurrent_auth_me_requests_latency_and_error_rate():
    from prometheus_client import REGISTRY

    for collector in list(REGISTRY._collector_to_names.keys()):
        REGISTRY.unregister(collector)

    from services.auth.app import main as auth_main

    client = TestClient(auth_main.app)
    token = create_token(user_id=7, username="penyair_scale")
    headers = {"Authorization": f"Bearer {token}"}
    latencies: list[float] = []

    def _req(_: int) -> int:
        t0 = time.perf_counter()
        resp = client.get("/api/auth/me", headers=headers)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        return resp.status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(_req, range(100)))

    assert all(s == 200 for s in statuses)
    assert statistics.median(latencies) < 150.0
    assert _p95(latencies) < 300.0


def test_stepped_stress_ramp_up_with_slo_tracking():
    """Stepped stress test (1 -> 5 -> 15 -> 30 workers) tracking p50/p95/p99, r/s, and SLO."""
    from prometheus_client import REGISTRY

    for collector in list(REGISTRY._collector_to_names.keys()):
        REGISTRY.unregister(collector)

    from services.auth.app import main as auth_main

    client = TestClient(auth_main.app)
    token = create_token(user_id=99, username="stress_runner")
    headers = {"Authorization": f"Bearer {token}"}

    stages = [
        (1, 20),
        (5, 50),
        (15, 100),
        (30, 150),
    ]

    for workers, total_reqs in stages:
        latencies: list[float] = []
        errors = 0
        t_stage = time.perf_counter()

        def _hit(_: int) -> int:
            t0 = time.perf_counter()
            resp = client.get("/api/auth/me", headers=headers)
            latencies.append((time.perf_counter() - t0) * 1000.0)
            return resp.status_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            statuses = list(pool.map(_hit, range(total_reqs)))

        elapsed = time.perf_counter() - t_stage
        errors = sum(1 for s in statuses if s >= 500 or s != 200)
        err_rate = (errors / total_reqs) * 100.0
        p50 = statistics.median(latencies)
        p95 = _percentile(latencies, 0.95)
        p99 = _percentile(latencies, 0.99)
        rps = total_reqs / elapsed

        print(
            f"\n[STRESS] workers={workers:2d} reqs={total_reqs:3d} "
            f"rps={rps:6.1f} p50={p50:5.1f}ms p95={p95:5.1f}ms p99={p99:5.1f}ms err={err_rate:.1f}%"
        )
        assert err_rate < 1.0
        assert p95 < 500.0
        assert p99 < 800.0
