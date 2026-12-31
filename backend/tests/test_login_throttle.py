"""Tests for GAP-08: Redis-backed login throttling, temporary lockout, and audit logging."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.security import hash_password
from app.main import app
from app.models.audit_and_registry import AuditLog
from app.models.base import get_db
from app.models.enums import UserRole
from app.services import login_throttle


class _FakeRedis:
    """In-memory async Redis double with controllable monotonic clock for TTL expiry."""

    def __init__(self) -> None:
        self.now: float = 1000.0
        self.store: dict[str, tuple[int, float | None]] = {}

    def _evict_if_expired(self, key: str) -> None:
        item = self.store.get(key)
        if item is not None and item[1] is not None and self.now >= item[1]:
            del self.store[key]

    async def mget(self, *keys: str):
        out = []
        for k in keys:
            self._evict_if_expired(k)
            val = self.store.get(k)
            out.append(str(val[0]).encode() if val is not None else None)
        return out

    async def incr(self, key: str) -> int:
        self._evict_if_expired(key)
        cur = self.store.get(key)
        new_val = (cur[0] + 1) if cur is not None else 1
        exp = cur[1] if cur is not None else None
        self.store[key] = (new_val, exp)
        return new_val

    async def expire(self, key: str, seconds: int) -> bool:
        self._evict_if_expired(key)
        if key not in self.store:
            return False
        self.store[key] = (self.store[key][0], self.now + seconds)
        return True

    async def ttl(self, key: str) -> int:
        self._evict_if_expired(key)
        item = self.store.get(key)
        if item is None:
            return -2
        if item[1] is None:
            return -1
        return max(1, int(item[1] - self.now))

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0

    async def aclose(self) -> None:
        return None


class _DownRedis:
    async def mget(self, *keys: str):
        raise ConnectionError("redis down")

    async def incr(self, key: str) -> int:
        raise ConnectionError("redis down")

    async def expire(self, key: str, seconds: int) -> bool:
        raise ConnectionError("redis down")

    async def ttl(self, key: str) -> int:
        raise ConnectionError("redis down")

    async def delete(self, key: str) -> int:
        raise ConnectionError("redis down")

    async def aclose(self) -> None:
        return None


class _ScalarResult:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class _FakeDb:
    def __init__(self, users: dict[str, SimpleNamespace]) -> None:
        self.users = users
        self.audit_entries: list[AuditLog] = []
        self.commits = 0

    async def execute(self, stmt):
        # Extract bound username parameter from `User.auth_provider_id == ...`
        params = stmt.compile().params
        username = next(iter(params.values()), None)
        return _ScalarResult(self.users.get(username))

    def add(self, obj) -> None:
        if isinstance(obj, AuditLog):
            self.audit_entries.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


def _make_users():
    pw = hash_password("CorrectPass!123")
    return {
        "clinician1": SimpleNamespace(id=uuid.uuid4(), auth_provider_id="clinician1", hashed_password=pw, role=UserRole.clinician),
        "clinician2": SimpleNamespace(id=uuid.uuid4(), auth_provider_id="clinician2", hashed_password=pw, role=UserRole.clinician),
    }


async def test_valid_login_succeeds_and_audits(monkeypatch):
    fake_redis = _FakeRedis()
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: fake_redis)
    app.dependency_overrides[get_db] = lambda: db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
        assert r.status_code == 200
        assert "access_token" in r.json()
        assert [e.action for e in db.audit_entries] == ["auth.login_succeeded"]
    finally:
        app.dependency_overrides.clear()


async def test_five_failed_attempts_locks_account_and_expires_after_window(monkeypatch):
    fake_redis = _FakeRedis()
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: fake_redis)
    app.dependency_overrides[get_db] = lambda: db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            for i in range(4):
                r = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": f"bad{i}"})
                assert r.status_code == 401

            # 5th failed attempt triggers 429 lockout
            r5 = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "bad4"})
            assert r5.status_code == 429
            assert int(r5.headers["retry-after"]) == 900

            # 6th attempt even with VALID password is blocked with 429 until expiry
            r6 = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
            assert r6.status_code == 429

            actions = [e.action for e in db.audit_entries]
            assert actions[:4] == ["auth.login_failed"] * 4
            assert actions[4] == "auth.login_locked"
            assert actions[5] == "auth.login_throttled"

            # Advance clock past 15-minute window (900s) -> valid login succeeds
            fake_redis.now += 901
            r_ok = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
            assert r_ok.status_code == 200
            assert db.audit_entries[-1].action == "auth.login_succeeded"
    finally:
        app.dependency_overrides.clear()


async def test_per_ip_limit_blocks_across_different_accounts(monkeypatch):
    fake_redis = _FakeRedis()
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: fake_redis)
    app.dependency_overrides[get_db] = lambda: db
    try:
        async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.5", 1234)), base_url="http://test") as ac:
            for i in range(4):
                r = await ac.post("/api/v1/auth/login", data={"username": f"user_a_{i}", "password": "wrong"})
                assert r.status_code == 401
            r5 = await ac.post("/api/v1/auth/login", data={"username": "user_a_4", "password": "wrong"})
            assert r5.status_code == 429

            # Different valid account from the same IP is also throttled
            r_other = await ac.post("/api/v1/auth/login", data={"username": "clinician2", "password": "CorrectPass!123"})
            assert r_other.status_code == 429
            assert db.audit_entries[-1].details["scope"] == "ip"

        # Same valid account from a different IP still succeeds
        async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.6", 1234)), base_url="http://test") as ac2:
            r_clean_ip = await ac2.post("/api/v1/auth/login", data={"username": "clinician2", "password": "CorrectPass!123"})
            assert r_clean_ip.status_code == 200
    finally:
        app.dependency_overrides.clear()


async def test_per_account_limit_blocks_across_different_ips(monkeypatch):
    fake_redis = _FakeRedis()
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: fake_redis)
    app.dependency_overrides[get_db] = lambda: db
    try:
        for i in range(4):
            async with AsyncClient(transport=ASGITransport(app=app, client=(f"10.0.1.{i+1}", 1234)), base_url="http://test") as ac:
                r = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "wrong"})
                assert r.status_code == 401

        async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.1.99", 1234)), base_url="http://test") as ac:
            r5 = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "wrong"})
            assert r5.status_code == 429

        async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.1.100", 1234)), base_url="http://test") as ac:
            r_blocked = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
            assert r_blocked.status_code == 429
            assert db.audit_entries[-1].details["scope"] == "account"
    finally:
        app.dependency_overrides.clear()


async def test_redis_down_behavior_fail_open_and_optional_fail_closed(monkeypatch):
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: _DownRedis())
    app.dependency_overrides[get_db] = lambda: db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # Default fail-open: invalid password -> 401 (with redis_available=False logged), valid -> 200
            r_bad = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "wrong"})
            assert r_bad.status_code == 401
            assert db.audit_entries[-1].details["redis_available"] is False

            r_ok = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
            assert r_ok.status_code == 200

            # Optional fail-closed mode -> 503
            monkeypatch.setattr(get_settings(), "login_rate_limit_fail_closed", True)
            r_503 = await ac.post("/api/v1/auth/login", data={"username": "clinician1", "password": "CorrectPass!123"})
            assert r_503.status_code == 503
    finally:
        app.dependency_overrides.clear()


async def test_proxy_forwarded_headers_isolate_clients_and_prevent_spoofing(monkeypatch):
    fake_redis = _FakeRedis()
    db = _FakeDb(_make_users())
    monkeypatch.setattr(login_throttle, "_client", lambda: fake_redis)
    # Trust ONLY the explicit tls-proxy address (172.28.240.10/32), NOT broad private ranges
    monkeypatch.setattr(get_settings(), "trusted_proxy_cidrs", "127.0.0.1/32,::1/128,172.28.240.10/32")
    app.dependency_overrides[get_db] = lambda: db
    try:
        # 1. Behind trusted tls-proxy (172.28.240.10), two clients (198.51.100.10 and 198.51.100.20) are limited separately
        async with AsyncClient(transport=ASGITransport(app=app, client=("172.28.240.10", 4000)), base_url="http://test") as ac:
            for i in range(4):
                r = await ac.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": "198.51.100.10"},
                    data={"username": f"u1_{i}", "password": "bad"},
                )
                assert r.status_code == 401
            # 5th failure from 198.51.100.10 (with spoofed left-most XFF 203.0.113.99 prepended) still locks 198.51.100.10
            r5 = await ac.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "203.0.113.99, 198.51.100.10"},
                data={"username": "u1_4", "password": "bad"},
            )
            assert r5.status_code == 429
            assert db.audit_entries[-1].ip_address == "198.51.100.10"

            # Spoofed X-Forwarded-For with a different left-most IP cannot bypass 198.51.100.10's lockout
            r_spoof = await ac.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "203.0.113.77, 198.51.100.10"},
                data={"username": "clinician1", "password": "CorrectPass!123"},
            )
            assert r_spoof.status_code == 429

            # Second client 198.51.100.20 behind the same proxy still logs in cleanly
            r_other = await ac.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "198.51.100.20"},
                data={"username": "clinician2", "password": "CorrectPass!123"},
            )
            assert r_other.status_code == 200
            assert db.audit_entries[-1].ip_address == "198.51.100.20"

        # 2. Direct private-network client (192.168.1.50) cannot spoof X-Forwarded-For (not a trusted proxy)
        async with AsyncClient(transport=ASGITransport(app=app, client=("192.168.1.50", 5000)), base_url="http://test") as ac_priv:
            for i in range(4):
                r = await ac_priv.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": f"203.0.113.{i+1}"},
                    data={"username": f"priv_{i}", "password": "bad"},
                )
                assert r.status_code == 401
            r5 = await ac_priv.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "203.0.113.99"},
                data={"username": "priv_4", "password": "bad"},
            )
            assert r5.status_code == 429
            assert db.audit_entries[-1].ip_address == "192.168.1.50"
    finally:
        app.dependency_overrides.clear()
