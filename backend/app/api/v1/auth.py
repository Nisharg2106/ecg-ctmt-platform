from fastapi import APIRouter, Body, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_token, decode_token, verify_password
from app.models.base import get_db
from app.models.users import User

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
async def login(form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.auth_provider_id == form_data.username))
    user = result.scalar_one_or_none()
    if user is None or user.hashed_password is None or not verify_password(
        form_data.password, user.hashed_password
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect username or password")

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
