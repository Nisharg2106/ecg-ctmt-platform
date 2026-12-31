"""Deployment-secret policy: pure functions (no pydantic/boto imports) so they are unit-testable anywhere.
app.core.config.Settings calls `secret_problems` from a validator.

Outside `dev` the application must refuse to start on default, template or low-entropy credentials.
Messages name the setting, never the value.
"""
from __future__ import annotations

import re

MIN_JWT_CHARS = 32
MIN_DISTINCT_CHARS = 10  # rejects 'aaaa...', '0123012301...' style values that are long but trivially guessable
# Template/placeholder markers: <angle brackets>, 'generate', 'change_me', 'your_', 'example', 'placeholder', 'dev_'
_PLACEHOLDER = re.compile(r"(?i)<[^>]*>|generate|change[_ -]?me|your[_-]|example|placeholder|todo|dev_|_dev|minio_dev|xxxx|password123")


def looks_like_placeholder(value: str) -> bool:
    return bool(_PLACEHOLDER.search(value))


def secret_problems(*, environment: str, jwt_secret: str, s3_access_key: str, s3_secret_key: str,
                    database_url: str, patient_token_hmac_key: str | None = None) -> list[str]:
    """Return human-readable problems (never the values). Empty list == acceptable."""
    if environment == "dev":
        return []
    problems: list[str] = []
    if len(jwt_secret) < MIN_JWT_CHARS or looks_like_placeholder(jwt_secret) or len(set(jwt_secret)) < MIN_DISTINCT_CHARS:
        problems.append(f"JWT_SECRET_KEY must be a random value of at least {MIN_JWT_CHARS} characters "
                        "(not a template/placeholder/default)")
    if patient_token_hmac_key is not None and (
        len(patient_token_hmac_key) < MIN_JWT_CHARS
        or looks_like_placeholder(patient_token_hmac_key)
        or len(set(patient_token_hmac_key)) < MIN_DISTINCT_CHARS
    ):
        problems.append(
            f"PATIENT_TOKEN_HMAC_KEY must be an explicitly configured random value of at least "
            f"{MIN_JWT_CHARS} characters outside dev"
        )
    for name, value in (("S3_ACCESS_KEY", s3_access_key), ("S3_SECRET_KEY", s3_secret_key)):
        if not value or looks_like_placeholder(value):
            problems.append(f"{name} is empty, a template placeholder or a development default")
    password = re.match(r"^[^:]+://[^:/@]+:([^@]*)@", database_url)
    if not password or not password.group(1) or looks_like_placeholder(password.group(1)):
        problems.append("DATABASE_URL has no password, a template placeholder or a development password")
    return problems


def s3_put_extra_args(sse: str | None, kms_key_id: str | None = None) -> dict[str, str]:
    """Extra boto3 put_object arguments for server-side encryption (empty when not configured)."""
    if not sse:
        return {}
    if sse not in ("AES256", "aws:kms"):
        raise ValueError("S3_SERVER_SIDE_ENCRYPTION must be 'AES256' or 'aws:kms'")
    extra = {"ServerSideEncryption": sse}
    if sse == "aws:kms" and kms_key_id:
        extra["SSEKMSKeyId"] = kms_key_id
    return extra
