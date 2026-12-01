"""Integration testing suite: cross-service auth->poem flow, event contracts, NLP->search pipeline."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.search.app.textutil import make_snippet, tokenize
from shared.events import EventEnvelope, poem_created_payload


# ---------------------------------------------------------------------------
# 1. Auth -> Poem Cross-Service JWT Integration
# ---------------------------------------------------------------------------


@pytest.fixture()
def auth_and_poem_clients(monkeypatch):
    from services.auth.app import db as auth_db
    from services.auth.app import main as auth_main
    from prometheus_client import REGISTRY

    for collector in list(REGISTRY._collector_to_names.keys()):
        REGISTRY.unregister(collector)

    from services.poem.app import cache as poem_cache
    from services.poem.app import db as poem_db
    from services.poem.app import main as poem_main
    from services.poem.app import messaging as poem_msg

    users: list[dict] = []
    poems: list[dict] = []

    class _AuthCursor:
        def __init__(self):
            self._rows = []

        def execute(self, query: str, params: tuple = ()):
            q = " ".join(query.split())
            if q.startswith("CREATE TABLE"):
                return
            if q.startswith("SELECT id FROM users"):
                self._rows = [{"id": r["id"]} for r in users if r["username"] == params[0]]
            elif q.startswith("SELECT id, username, password, nama FROM users"):
                self._rows = [dict(r) for r in users if r["username"] == params[0]]
            elif q.startswith("INSERT INTO users"):
                users.append(
                    {
                        "id": len(users) + 1,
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

    class _AuthConn:
        def cursor(self, *args, **kwargs):
            return _AuthCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class _PoemCursor:
        def __init__(self):
            self._rows = []
            self.lastrowid = 0

        def execute(self, query: str, params: tuple = ()):
            q = " ".join(query.split())
            if q.startswith(("CREATE TABLE", "ALTER TABLE")):
                return
            if q.startswith("SELECT COUNT(*) AS n FROM information_schema.COLUMNS"):
                self._rows = [{"n": 1}]
            elif q.startswith("INSERT INTO puisi"):
                pid = len(poems) + 1
                self.lastrowid = pid
                poems.append(
                    {
                        "id": pid,
                        "user_id": params[0],
                        "judul": params[1],
                        "isi": params[2],
                        "penulis": params[3] if len(params) > 3 else "anonim",
                        "created_at": "2026-12-01 10:00:00",
                    }
                )
            elif q.startswith("INSERT INTO outbox"):
                return
            elif "FROM puisi" in q and "WHERE id" in q:
                pid = params[0]
                self._rows = [dict(p) for p in poems if p["id"] == pid]
            elif "FROM puisi" in q:
                self._rows = list(poems)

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

    class _PoemConn:
        def cursor(self, *args, **kwargs):
            return _PoemCursor()

        def begin(self):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(auth_db, "connect", lambda: _AuthConn())
    monkeypatch.setattr(auth_main, "connect", lambda: _AuthConn(), raising=False)
    monkeypatch.setattr(poem_db, "connect", lambda: _PoemConn())
    monkeypatch.setattr(poem_main, "connect", lambda: _PoemConn(), raising=False)
    monkeypatch.setattr(poem_cache, "invalidate_poem_cache", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(poem_msg, "publish_event", lambda *a, **kw: None, raising=False)

    return TestClient(auth_main.app), TestClient(poem_main.app)


def test_auth_register_login_and_create_poem_integration(auth_and_poem_clients):
    auth_client, poem_client = auth_and_poem_clients

    # 1. Register
    reg = auth_client.post(
        "/api/auth/register",
        json={"username": "chairil", "password": "password123", "nama": "Chairil Anwar"},
    )
    assert reg.status_code == 201

    # 2. Login & get JWT
    login = auth_client.post(
        "/api/auth/login",
        json={"username": "chairil", "password": "password123"},
    )
    assert login.status_code == 200
    token = login.json().get("token") or login.json().get("access_token")
    assert token

    # 3. Verify /me
    me = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    me_data = me.json()
    assert (me_data.get("user") or me_data)["username"] == "chairil"

    # 4. Use same JWT on poem service
    create_resp = poem_client.post(
        "/api/poems",
        json={"judul": "Aku", "isi": "Kalau sampai waktuku, ku mau tak seorang kan merayu", "kategori": "romantis"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert create_resp.status_code in (200, 201)


# ---------------------------------------------------------------------------
# 2. Event Contract + Search Pipeline Integration
# ---------------------------------------------------------------------------


def test_event_contract_roundtrip_and_search_indexing_pipeline():
    payload = poem_created_payload(
        poem_id=101,
        user_id=1,
        judul="Hujan Bulan Juni",
        isi="Tak ada yang lebih tabah dari hujan bulan Juni.",
        kategori="alam",
    )
    import json
    from dataclasses import asdict

    envelope = EventEnvelope(event_name="poem.created", payload=payload, correlation_id="corr-101")
    raw = json.dumps(asdict(envelope))
    parsed = EventEnvelope(**json.loads(raw))

    assert parsed.event_name == "poem.created"
    assert parsed.correlation_id == "corr-101"
    assert parsed.payload["poem_id"] == 101

    tokens = tokenize(f"{parsed.payload['judul']} {parsed.payload['isi']}")
    assert "hujan" in tokens
    assert "juni" in tokens

    snippet = make_snippet(parsed.payload["isi"], ["hujan", "juni"])
    assert "hujan" in snippet.lower()
