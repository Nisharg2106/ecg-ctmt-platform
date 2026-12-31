"""HTTP exposure policy: CORS origins and API-docs exposure. Pure functions (no framework imports) so they are unit-testable."""
from __future__ import annotations

import re
from collections.abc import Iterable

CORS_METHODS = ["GET", "POST", "OPTIONS"]            # the API uses only GET and POST
CORS_HEADERS = ["Authorization", "Content-Type"]
_ORIGIN = re.compile(r"^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$")


class HttpPolicyError(ValueError):
    pass


def parse_cors_origins(raw: str | Iterable[str] | None, environment: str) -> list[str]:
    """Comma-separated string OR list of origins -> validated list. Never a wildcard (credentials are allowed);
    https required outside dev. (Settings hands over a list; the env var itself is comma-separated.)"""
    parts = (raw or "").split(",") if isinstance(raw, str) or raw is None else list(raw)
    origins: list[str] = []
    for item in (str(o).strip().rstrip("/") for o in parts):
        if not item:
            continue
        if item == "*" or "*" in item:
            raise HttpPolicyError("CORS_ALLOWED_ORIGINS must list explicit origins; wildcards are not allowed with credentials")
        if not _ORIGIN.match(item):
            raise HttpPolicyError("CORS_ALLOWED_ORIGINS entries must be bare origins like https://app.example.org (no path or query)")
        if environment != "dev" and not item.startswith("https://"):
            raise HttpPolicyError("CORS_ALLOWED_ORIGINS must use https outside the dev environment")
        if item not in origins:
            origins.append(item)
    if environment == "dev" and not origins:
        origins = ["http://localhost:5173"]            # the Vite dev server
    return origins


def docs_enabled(environment: str, explicit: bool) -> bool:
    """Interactive API docs/OpenAPI leak the full API surface: dev only unless explicitly enabled."""
    return environment == "dev" or explicit
