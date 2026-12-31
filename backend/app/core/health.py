"""Readiness checks. `/healthz` stays a cheap liveness probe; `/readyz` reports whether dependencies are usable.

A required dependency failing => 503 (load balancers stop routing). Optional ones => 200 with status "degraded".
Responses carry check names and short codes only: never exception text, hostnames or credentials.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    required: bool
    code: str  # ok | timeout | unreachable | not_configured


async def run_check(name: str, required: bool, probe: Callable[[], Awaitable[None]], timeout_s: float = 2.0) -> CheckResult:
    try:
        await asyncio.wait_for(probe(), timeout=timeout_s)
    except asyncio.TimeoutError:
        return CheckResult(name, False, required, "timeout")
    except Exception:  # deliberately broad and silent: the exception text may contain connection strings
        return CheckResult(name, False, required, "unreachable")
    return CheckResult(name, True, required, "ok")


def verdict(results: list[CheckResult]) -> tuple[int, dict]:
    failed_required = any(not r.ok and r.required for r in results)
    failed_optional = any(not r.ok and not r.required for r in results)
    status = "unavailable" if failed_required else "degraded" if failed_optional else "ready"
    body = {"status": status, "checks": [{"name": r.name, "ok": r.ok, "required": r.required, "code": r.code} for r in results]}
    return (503 if failed_required else 200), body


# ---- concrete probes (imports are local so this module stays importable without the app stack) ---------------------
async def probe_database() -> None:
    from sqlalchemy import text

    from app.models.base import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))


async def probe_redis() -> None:
    import redis.asyncio as aioredis

    from app.core.config import get_settings

    client = aioredis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.5)
    try:
        await client.ping()
    finally:
        await client.aclose()


async def probe_storage() -> None:
    from app.services import storage_service

    await asyncio.to_thread(storage_service._client.list_buckets)  # same permission ensure_bucket already needs


async def readiness() -> tuple[int, dict]:
    results = await asyncio.gather(
        run_check("database", True, probe_database),
        run_check("redis", False, probe_redis),
        run_check("object_storage", False, probe_storage),
    )
    return verdict(list(results))
