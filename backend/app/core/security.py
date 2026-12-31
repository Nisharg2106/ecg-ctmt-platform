"""
AuthN/AuthZ: JWT issuance/verification + RBAC dependency factory.

Satisfies §2.5 and §9.3: RBAC is enforced as a FastAPI router *dependency*,
not only in the frontend. Every clinically sensitive route must declare
`Depends(require_role("clinician"))` (or the appropriate role) explicitly —
there is no implicit/default-allow path.

Roles (per §5.1 users.role): clinician | admin | viewer | system
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
import jwt  # PyJWT (replaces python-jose: unmaintained, open advisories with no fix)
from passlib.context import CryptContext
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.base import get_db

Role = Literal["clinician", "admin", "viewer", "system"]

# Compatibility patch for passlib 1.7.4 with bcrypt >= 4.0.0
import bcrypt
import passlib.handlers.bcrypt as _pb

hasattr(bcrypt, "__about__") or setattr(bcrypt, "__about__", type("about", (), {"__version__": getattr(bcrypt, "__version__", "4.0.0")}))
_pb._BcryptBackend._workrounds_initialized = True

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


class TokenPayload(BaseModel):
    sub: str  # user id
    role: Role
    exp: datetime
    token_type: Literal["access", "refresh"]


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed or not isinstance(hashed, str):
        return False
    try:
        return pwd_context.verify(plain, hashed)
    except (ValueError, TypeError):
        return False


def create_token(
    user_id: uuid.UUID,
    role: Role,
    token_type: Literal["access", "refresh"] = "access",
) -> str:
    settings = get_settings()
    expire_minutes = (
        settings.access_token_expire_minutes
        if token_type == "access"
        else settings.refresh_token_expire_minutes
    )
    expire = datetime.now(UTC) + timedelta(minutes=expire_minutes)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "exp": expire,
        "token_type": token_type,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> TokenPayload:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm], options={"require": ["exp", "sub"]}
        )
        return TokenPayload(**payload)
    except (jwt.PyJWTError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


class CurrentUser(BaseModel):
    id: uuid.UUID
    role: Role


async def get_current_user(
    token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db)
) -> CurrentUser:
    payload = decode_token(token)
    if payload.token_type != "access":
        raise HTTPException(status_code=401, detail="Access token required")
    try:
        user_id = uuid.UUID(payload.sub)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Could not validate credentials") from exc
    # The database is authoritative: a deleted user, or a changed role, takes effect immediately
    # instead of whenever the (up to 30 min) access token expires.
    from app.models.users import User  # local import: avoids a models <-> security import cycle

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="Could not validate credentials")
    return CurrentUser(id=user.id, role=user.role.value)  # type: ignore[arg-type]


def require_role(*allowed_roles: Role):
    """
    Dependency factory. Use on every clinically sensitive route, e.g.:

        @router.post("/draft-reports/{id}/review")
        async def review(..., user: CurrentUser = Depends(require_role("clinician"))):
            ...

    This is the enforcement point referenced by §9.3 — RBAC lives here,
    at the router-dependency level, not only in the frontend <RoleGate>.
    """

    async def _dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles: {', '.join(allowed_roles)}",
            )
        return user

    return _dependency
