from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.security import create_token, decode_token, verify_password
from app.models.base import get_db
from app.models.users import User
from app.services.audit_service import write_audit_log
from app.services.login_throttle import (
    account_audit_id,
    check_login_allowed,
    clear_account_failures,
    record_login_failure,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    client_ip = request.client.host if request.client else "unknown"
    state = await check_login_allowed(client_ip, form_data.username)
    if not state.redis_available and settings.login_rate_limit_fail_closed:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication rate-limiter unavailable",
        )
    if state.blocked:
        await write_audit_log(
            db,
            actor_id=None,
            action="auth.login_throttled",
            resource_type="auth",
            resource_id=account_audit_id(form_data.username),
            ip_address=client_ip,
            details={
                "scope": state.scope,
                "ip_failures": state.ip_count,
                "account_failures": state.account_count,
                "retry_after_seconds": state.retry_after_seconds,
            },
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(state.retry_after_seconds)},
        )

    result = await db.execute(select(User).where(User.auth_provider_id == form_data.username))
    user = result.scalar_one_or_none()
    if user is None or user.hashed_password is None or not await run_in_threadpool(
        verify_password, form_data.password, user.hashed_password
    ):
        fail_state = await record_login_failure(client_ip, form_data.username)
        await write_audit_log(
            db,
            actor_id=user.id if user else None,
            action="auth.login_locked" if fail_state.blocked else "auth.login_failed",
            resource_type="user" if user else "auth",
            resource_id=str(user.id) if user else account_audit_id(form_data.username),
            ip_address=client_ip,
            details={
                "scope": fail_state.scope,
                "ip_failures": fail_state.ip_count,
                "account_failures": fail_state.account_count,
                "redis_available": fail_state.redis_available,
            },
        )
        await db.commit()
        if fail_state.blocked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(fail_state.retry_after_seconds)},
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect username or password")

    await clear_account_failures(form_data.username)
    await write_audit_log(
        db,
        actor_id=user.id,
        action="auth.login_succeeded",
        resource_type="user",
        resource_id=str(user.id),
        ip_address=client_ip,
        details={"role": user.role.value},
    )
    await db.commit()

    return {
        "access_token": create_token(user.id, user.role.value, "access"),
        "refresh_token": create_token(user.id, user.role.value, "refresh"),
        "token_type": "bearer",
    }


@router.post("/refresh")
async def refresh(refresh_token: str = Body(..., embed=True)):  # body, not query string: tokens must stay out of URLs/logs
    payload = decode_token(refresh_token)
    if payload.token_type != "refresh":
        raise HTTPException(status_code=401, detail="Refresh token required")
    return {
        "access_token": create_token(payload.sub, payload.role, "access"),  # type: ignore[arg-type]
        "token_type": "bearer",
    }
