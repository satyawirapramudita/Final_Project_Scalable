"""Edge testing suite: boundary values, malformed inputs, security edge cases."""

from __future__ import annotations

import time
from datetime import timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from shared.redis_breaker import RedisBreaker
from shared.security import create_token, decode_token


# ---------------------------------------------------------------------------
# 1. Shared Security / JWT Edge Cases
# ---------------------------------------------------------------------------


def test_jwt_tampered_signature_rejected():
    token = create_token(user_id=42, username="penyair")
    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.tamperedsig"
    with pytest.raises(Exception):
        decode_token(tampered)


def test_jwt_expired_token_rejected():
    token = create_token(
        user_id=42,
        username="penyair",
        expires_minutes=-1,
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(token)


def test_jwt_none_algorithm_rejected():
    payload = {"sub": "1", "username": "admin"}
    unsigned = jwt.encode(payload, "", algorithm="none")
    with pytest.raises(Exception):
        decode_token(unsigned)


@pytest.mark.parametrize("bad_token", ["", "   ", "not.a.jwt", "a.b", "\x00\x01\x02"])
def test_jwt_malformed_strings_rejected(bad_token: str):
    with pytest.raises(Exception):
        decode_token(bad_token)


# ---------------------------------------------------------------------------
# 2. Circuit Breaker Edge Cases
# ---------------------------------------------------------------------------


def test_breaker_trips_on_exception_and_returns_default():
    class _DummyClient:
        def ping(self):
            raise ConnectionError("down")

    breaker = RedisBreaker(_DummyClient(), name="edge-test", probe_interval=10.0)
    assert breaker.available is True
    result = breaker.run(lambda: (_ for _ in ()).throw(RuntimeError("redis down")), default="fallback")
    assert result == "fallback"
    assert breaker.available is False


def test_breaker_open_skips_callable_and_returns_default():
    class _DummyClient:
        def ping(self):
            raise ConnectionError("down")

    breaker = RedisBreaker(_DummyClient(), name="edge-skip", probe_interval=10.0)
    breaker.trip(RuntimeError("manual trip"))
    called = False

    def _should_not_run():
        nonlocal called
        called = True
        return "ok"

    assert breaker.run(_should_not_run, default=None) is None
    assert called is False


def test_breaker_recovers_when_probe_succeeds():
    state = {"healthy": False}

    class _RecoveringClient:
        def ping(self):
            if not state["healthy"]:
                raise ConnectionError("still down")
            return True

    breaker = RedisBreaker(_RecoveringClient(), name="edge-recover", probe_interval=0.02)
    breaker.trip(ConnectionError("initial"))
    assert breaker.available is False
    state["healthy"] = True
    time.sleep(0.08)
    assert breaker.available is True
    assert breaker.run(lambda: "live", default="fallback") == "live"


# ---------------------------------------------------------------------------
# 3. Search TextUtil Edge Cases
# ---------------------------------------------------------------------------


def test_search_textutil_edge_inputs():
    from services.search.app.textutil import tokenize

    assert tokenize("") == []
    assert tokenize("   \t\n  ") == []
    assert tokenize("!@#$%^&*()_+-=[]{}|;':\",./<>?") == []
    # Unicode & emoji should not crash
    tokens = tokenize("Puisi Senja 🌅 di Yogyakarta — indah sekali!")
    assert "puisi" in tokens
    assert "senja" in tokens
    assert "yogyakarta" in tokens


# ---------------------------------------------------------------------------
# 4. Auth API Edge Cases (with in-memory DB stub)
# ---------------------------------------------------------------------------


@pytest.fixture()
def auth_client(monkeypatch):
    from services.auth.app import db as auth_db
    from services.auth.app import main as auth_main

    store: list[dict] = []

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, query: str, params: tuple = ()):
            q = " ".join(query.split())
            if q.startswith("CREATE TABLE"):
                return
            if q.startswith("SELECT id FROM users"):
                self._rows = [{"id": r["id"]} for r in store if r["username"] == params[0]]
            elif q.startswith("SELECT id, username, password, nama FROM users"):
                self._rows = [dict(r) for r in store if r["username"] == params[0]]
            elif q.startswith("INSERT INTO users"):
                store.append(
                    {
                        "id": len(store) + 1,
                        "username": params[0],
                        "password": params[1],
                        "nama": params[2],
                    }
                )

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return list(self._rows)

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class _FakeConn:
        def cursor(self, *args, **kwargs):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(auth_db, "connect", lambda: _FakeConn())
    monkeypatch.setattr(auth_main, "connect", lambda: _FakeConn(), raising=False)
    return TestClient(auth_main.app)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"username": "", "password": "secret", "nama": "A"},
        {"username": "user", "password": "", "nama": "A"},
        {"username": "   ", "password": "   ", "nama": "   "},
        {"username": "a" * 500, "password": "p" * 500, "nama": "n" * 500},
    ],
)
def test_auth_register_boundary_inputs(auth_client: TestClient, payload: dict):
    resp = auth_client.post("/api/auth/register", json=payload)
    # Should never 500; must return 4xx (400/422) or 201 if accepted cleanly
    assert resp.status_code < 500


def test_auth_login_sqli_and_unicode_do_not_crash(auth_client: TestClient):
    resp = auth_client.post(
        "/api/auth/login",
        json={"username": "' OR '1'='1' --", "password": "x"},
    )
    assert resp.status_code in (400, 401, 422)

    resp_uni = auth_client.post(
        "/api/auth/login",
        json={"username": "penyair_🌅_日本語", "password": "x"},
    )
    assert resp_uni.status_code in (400, 401, 422)


def test_auth_me_malformed_bearer_headers(auth_client: TestClient):
    for header in ["", "Bearer", "Bearer ", "Basic abc123", "Bearer invalid.jwt.token"]:
        resp = auth_client.get("/api/auth/me", headers={"Authorization": header})
        assert resp.status_code < 500
