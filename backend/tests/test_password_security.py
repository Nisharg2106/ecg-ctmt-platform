"""
Comprehensive password security and authentication regression tests.

Verifies:
1. Passlib/bcrypt 4+ compatibility patch in app.core.security.
2. Proper bcrypt hash generation (rounds, salt uniqueness, standard format).
3. Password verification correctness (valid, invalid, empty, unicode, boundary lengths).
4. Malformed/tampered hash safety.
5. End-to-end FastAPI auth endpoints (/api/v1/auth/login, /api/v1/auth/refresh).
"""
import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.enums import UserRole
from app.models.users import User
from tests.conftest import auth_header


# =====================================================================
# 1. Password Hashing and Salting
# =====================================================================

def test_hash_password_format_and_rounds():
    """Verify password hashing produces standard bcrypt hash with 12 rounds ($2b$12$)."""
    hashed = hash_password("SuperSecret123!")
    assert isinstance(hashed, str)
    # Standard bcrypt format: $2b$12$... or $2a$12$...
    parts = hashed.split("$")
    assert len(parts) >= 4, f"Invalid bcrypt hash structure: {hashed}"
    assert parts[1] in ("2b", "2a", "2y"), f"Unexpected bcrypt scheme: {parts[1]}"
    assert parts[2] == "12", f"Expected cost factor 12 rounds, got: {parts[2]}"


def test_hash_password_salting_uniqueness():
    """Verify that hashing the same password twice produces unique hashes (proper salting)."""
    pw = "UniformSecretValue456#"
    h1 = hash_password(pw)
    h2 = hash_password(pw)
    assert h1 != h2, "Salts must be randomly generated and unique per hash"
    assert verify_password(pw, h1) is True
    assert verify_password(pw, h2) is True


# =====================================================================
# 2. Password Verification Correctness
# =====================================================================

@pytest.mark.parametrize("password", [
    "simplepassword",
    "P@ssw0rd_With_Specials!#%&*()",
    "   leading_and_trailing_spaces   ",
    "Unicode_Passwörd_🔒_Clinique",
    "a" * 72,  # Exactly 72 bytes (bcrypt max key length)
])
def test_verify_password_success(password: str):
    """Verify that matching passwords verify successfully across various formats."""
    hashed = hash_password(password)
    assert verify_password(password, hashed) is True


@pytest.mark.parametrize("good_pw,bad_pw", [
    ("CorrectHorseBatteryStaple", "correcthorsebatterystaple"),  # case sensitivity
    ("CorrectHorseBatteryStaple", "WrongPassword123!"),
    ("CorrectHorseBatteryStaple", ""),
    ("CorrectHorseBatteryStaple", "CorrectHorseBatteryStaple "),  # trailing space
    ("CorrectHorseBatteryStaple", " CorrectHorseBatteryStaple"),  # leading space
    ("Unicode_Passwörd_🔒", "Unicode_Password_🔒"),
])
def test_verify_password_failure(good_pw: str, bad_pw: str):
    """Verify that non-matching passwords fail verification."""
    hashed = hash_password(good_pw)
    assert verify_password(bad_pw, hashed) is False


def test_verify_password_malformed_hashes():
    """Verify that malformed or garbage hash strings return False without crashing."""
    assert verify_password("secret", "") is False
    assert verify_password("secret", "not-a-hash") is False
    assert verify_password("secret", "$2b$12$tooshort") is False
    assert verify_password("secret", "xyz$12$345678901234567890123456789012345678901234567890123") is False


# =====================================================================
# 3. Token Generation and Decoding
# =====================================================================

def test_token_issuance_and_decoding():
    user_id = uuid.uuid4()
    token = create_token(user_id, "clinician", "access")
    payload = decode_token(token)
    assert payload.sub == str(user_id)
    assert payload.role == "clinician"
    assert payload.token_type == "access"


def test_decode_token_invalid():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc_info:
        decode_token("invalid.jwt.token")
    assert exc_info.value.status_code == 401


# =====================================================================
# 4. End-to-End Auth API Integration (/api/v1/auth/login & /refresh)
# =====================================================================

@pytest.mark.asyncio
async def test_login_successful_flow(client: AsyncClient, db_session: AsyncSession):
    """Test standard successful username/password login returning access & refresh tokens."""
    raw_password = "ClinicianSecurePass99!"
    user = User(
        id=uuid.uuid4(),
        role=UserRole.clinician,
        auth_provider_id="clinician.login.test@example.com",
        hashed_password=hash_password(raw_password),
    )
    db_session.add(user)
    await db_session.commit()

    resp = await client.post(
        "/api/v1/auth/login",
        data={
            "username": "clinician.login.test@example.com",
            "password": raw_password,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["token_type"] == "bearer"

    # Verify returned access token allows querying user profile / review queue
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    queue_resp = await client.get("/api/v1/review-queue", headers=headers)
    assert queue_resp.status_code == 200


@pytest.mark.asyncio
async def test_login_invalid_password_returns_401(client: AsyncClient, db_session: AsyncSession):
    """Test login with wrong password returns 401 without specific reason disclosure."""
    user = User(
        id=uuid.uuid4(),
        role=UserRole.clinician,
        auth_provider_id="clinician.wrongpw@example.com",
        hashed_password=hash_password("RealPassword123!"),
    )
    db_session.add(user)
    await db_session.commit()

    resp = await client.post(
        "/api/v1/auth/login",
        data={
            "username": "clinician.wrongpw@example.com",
            "password": "WrongPassword456!",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect username or password"


@pytest.mark.asyncio
async def test_login_unknown_user_returns_401(client: AsyncClient):
    """Test login with nonexistent username returns 401."""
    resp = await client.post(
        "/api/v1/auth/login",
        data={
            "username": "nonexistent.user@example.com",
            "password": "AnyPassword123!",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect username or password"


@pytest.mark.asyncio
async def test_login_user_with_null_password_returns_401(client: AsyncClient, db_session: AsyncSession):
    """SSO-only users with NULL hashed_password cannot authenticate via password login."""
    user = User(
        id=uuid.uuid4(),
        role=UserRole.clinician,
        auth_provider_id="sso.only.user@example.com",
        hashed_password=None,
    )
    db_session.add(user)
    await db_session.commit()

    resp = await client.post(
        "/api/v1/auth/login",
        data={
            "username": "sso.only.user@example.com",
            "password": "AttemptedPassword123!",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Incorrect username or password"


@pytest.mark.asyncio
async def test_refresh_token_flow(client: AsyncClient, clinician_user: User):
    """Test refreshing an access token using a valid refresh token."""
    refresh_token = create_token(clinician_user.id, "clinician", "refresh")
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"

    # Using an access token in the refresh endpoint must be rejected
    access_token = create_token(clinician_user.id, "clinician", "access")
    bad_resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": access_token})
    assert bad_resp.status_code == 401
    assert bad_resp.json()["detail"] == "Refresh token required"
