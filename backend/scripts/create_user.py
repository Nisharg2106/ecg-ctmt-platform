"""Create a platform user (there was previously no way to log in on a fresh deployment).

Usage (from backend/, with DATABASE_URL set):
    python scripts/create_user.py --username clinician1@example.org --role clinician
The password is read from a hidden prompt (or the env var named by --password-env), never from argv,
so it does not land in shell history or process listings.
"""
import argparse
import asyncio
import getpass
import os
import sys

from sqlalchemy import select

from app.core.security import hash_password
from app.models.base import AsyncSessionLocal
from app.models.enums import UserRole
from app.models.users import User
from app.services.audit_service import write_audit_log


async def _create(username: str, role: UserRole, password: str) -> int:
    async with AsyncSessionLocal() as db:
        existing = (await db.execute(select(User).where(User.auth_provider_id == username))).scalar_one_or_none()
        if existing is not None:
            print("error: a user with that username already exists", file=sys.stderr)
            return 1
        user = User(role=role, auth_provider_id=username, hashed_password=hash_password(password))
        db.add(user)
        await db.flush()
        await write_audit_log(
            db, actor_id=None, action="user.create", resource_type="user",
            resource_id=str(user.id), details={"role": role.value},
        )
        await db.commit()
        print(f"created {role.value} user {user.id}")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--username", required=True)
    ap.add_argument("--role", required=True, choices=[r.value for r in UserRole])
    ap.add_argument("--password-env", help="read the password from this environment variable instead of prompting")
    a = ap.parse_args()
    password = os.environ.get(a.password_env, "") if a.password_env else getpass.getpass("Password: ")
    if len(password) < 12:
        print("error: password must be at least 12 characters", file=sys.stderr)
        return 2
    return asyncio.run(_create(a.username, UserRole(a.role), password))


if __name__ == "__main__":
    sys.exit(main())
