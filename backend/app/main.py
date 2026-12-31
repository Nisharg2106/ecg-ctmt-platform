"""
AI-Based Automated ECG & CTMT Report Interpretation Platform — API entrypoint.

Satisfies: §2.1 (FastAPI/OpenAPI), §3.1 (API Gateway layer).
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.health import readiness
from app.core.http_policy import CORS_HEADERS, CORS_METHODS, docs_enabled, parse_cors_origins
from app.core.logging import configure_logging
from app.core.security_headers import SecurityHeadersMiddleware

settings = get_settings()
configure_logging()

_docs = docs_enabled(settings.environment, settings.enable_api_docs)
app = FastAPI(
    title="AI ECG & CTMT Report Interpretation Platform",
    description=(
        "Ingests ECG/CTMT reports, digitizes waveforms, extracts structured "
        "fields, classifies findings, drafts a grounded narrative, and — "
        "only after clinician approval — pushes results to a hospital EMR."
    ),
    version="0.1.0",
    openapi_url=f"{settings.api_v1_prefix}/openapi.json" if _docs else None,
    docs_url="/docs" if _docs else None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    # Validated list: no wildcards, https required outside dev (app.core.http_policy). Empty => no cross-origin access.
    allow_origins=parse_cors_origins(settings.cors_allowed_origins, settings.environment),
    allow_credentials=True,
    allow_methods=CORS_METHODS,
    allow_headers=CORS_HEADERS,
)
# Added last => outermost: also decorates CORS preflight and error responses.
app.add_middleware(SecurityHeadersMiddleware, api_prefix=settings.api_v1_prefix, hsts=settings.environment != "dev")

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.get("/healthz", tags=["health"])
async def healthz() -> dict:
    """Liveness only: the process is up. Does not touch dependencies."""
    return {"status": "ok"}


@app.get("/readyz", tags=["health"])
async def readyz() -> JSONResponse:
    """Readiness: 503 when the database is unreachable (required); Redis/storage failures only mark it degraded."""
    code, body = await readiness()
    return JSONResponse(status_code=code, content=body, headers={"Cache-Control": "no-store"})
