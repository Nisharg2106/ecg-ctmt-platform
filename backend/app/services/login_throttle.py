"""Redis-backed login throttling and temporary lockout (GAP-08)."""
from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass

import redis.asyncio as aioredis
import structlog
from fastapi import Request

from app.core.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ThrottleState:
    blocked: bool
    ip_count: int
    account_count: int
    retry_after_seconds: int
    scope: str
    redis_available: bool = True


def _trusted_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in get_settings().trusted_proxy_cidrs.split(","):
        token = raw.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            continue
    return nets


def _is_trusted_proxy(ip_str: str, nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in nets)


def extract_client_ip(request: Request) -> str:
    """Resolve client IP, trusting forwarded headers only from configured proxy CIDRs (right-most untrusted IP)."""
    peer = (request.client.host if request.client else "") or ""
    peer = peer.strip()
    if not peer:
        return "unknown"
    nets = _trusted_networks()
    if not _is_trusted_proxy(peer, nets):
        return peer

    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            try:
                ipaddress.ip_address(hop)
            except ValueError:
                continue
            if not _is_trusted_proxy(hop, nets):
                return hop
        # All hops were internal/trusted; prefer X-Real-IP if valid, else left-most hop
        x_real = request.headers.get("x-real-ip", "").strip()
        if x_real:
            try:
                ipaddress.ip_address(x_real)
                return x_real
            except ValueError:
                pass
        for hop in hops:
            try:
                ipaddress.ip_address(hop)
                return hop
            except ValueError:
                continue

    x_real = request.headers.get("x-real-ip", "").strip()
    if x_real:
        try:
            ipaddress.ip_address(x_real)
            return x_real
        except ValueError:
            pass
    return peer


def _account_digest(username: str) -> str:
    return hashlib.sha256(username.strip().lower().encode("utf-8")).hexdigest()[:24]


def _keys(client_ip: str, username: str) -> tuple[str, str, str]:
    acct_hash = _account_digest(username)
    ip_clean = (client_ip or "unknown").strip()[:64]
    return f"auth:login:fail:ip:{ip_clean}", f"auth:login:fail:acct:{acct_hash}", acct_hash


def _client() -> aioredis.Redis:
    return aioredis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.5, socket_timeout=1.5)


async def _safe_close(client: aioredis.Redis) -> None:
    try:
        await client.aclose()
    except Exception:  # noqa: BLE001
        pass


async def check_login_allowed(client_ip: str, username: str) -> ThrottleState:
    """Check whether IP or account is currently locked out."""
    settings = get_settings()
    ip_key, acct_key, _ = _keys(client_ip, username)
    client = _client()
    try:
        ip_raw, acct_raw = await client.mget(ip_key, acct_key)
        ip_count = int(ip_raw) if ip_raw is not None else 0
        acct_count = int(acct_raw) if acct_raw is not None else 0
        max_att = settings.login_rate_limit_max_attempts
        if ip_count >= max_att or acct_count >= max_att:
            ip_ttl = await client.ttl(ip_key) if ip_count >= max_att else 0
            acct_ttl = await client.ttl(acct_key) if acct_count >= max_att else 0
            retry_after = max(int(ip_ttl or 0), int(acct_ttl or 0), 1)
            scope = "both" if (ip_count >= max_att and acct_count >= max_att) else ("ip" if ip_count >= max_att else "account")
            return ThrottleState(True, ip_count, acct_count, retry_after, scope, True)
        return ThrottleState(False, ip_count, acct_count, 0, "none", True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("auth.rate_limit_redis_unavailable", op="check", error=type(exc).__name__)
        return ThrottleState(False, 0, 0, 0, "none", False)
    finally:
        await _safe_close(client)


async def record_login_failure(client_ip: str, username: str) -> ThrottleState:
    """Increment per-IP and per-account failure counters with sliding/fixed window TTL."""
    settings = get_settings()
    ip_key, acct_key, _ = _keys(client_ip, username)
    window = settings.login_rate_limit_window_seconds
    max_att = settings.login_rate_limit_max_attempts
    client = _client()
    try:
        ip_count = int(await client.incr(ip_key))
        if ip_count == 1:
            await client.expire(ip_key, window)
        acct_count = int(await client.incr(acct_key))
        if acct_count == 1:
            await client.expire(acct_key, window)
        blocked = ip_count >= max_att or acct_count >= max_att
        retry_after = window if blocked else 0
        scope = "both" if (ip_count >= max_att and acct_count >= max_att) else ("ip" if ip_count >= max_att else ("account" if acct_count >= max_att else "none"))
        return ThrottleState(blocked, ip_count, acct_count, retry_after, scope, True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("auth.rate_limit_redis_unavailable", op="record", error=type(exc).__name__)
        return ThrottleState(False, 0, 0, 0, "none", False)
    finally:
        await _safe_close(client)


async def clear_account_failures(username: str) -> None:
    """Reset the per-account failure counter after a valid login (IP counter stays intact)."""
    _, acct_key, _ = _keys("unknown", username)
    client = _client()
    try:
        await client.delete(acct_key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("auth.rate_limit_redis_unavailable", op="clear", error=type(exc).__name__)
    finally:
        await _safe_close(client)


def account_audit_id(username: str) -> str:
    return f"acct:{_account_digest(username)}"
