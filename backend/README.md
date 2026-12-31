# Backend

FastAPI + Celery backend implementing the pipeline, API, and clinical
safety workflow described in `docs/MASTER_BUILD_PROMPT.md` §2–§10.

## Run standalone (without docker-compose)

Requires a local PostgreSQL 15+ with `pgvector`, Redis, and MinIO (or set
`S3_*` env vars to a real S3 bucket).

```bash
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
# in a second terminal:
celery -A app.core.celery_app worker --loglevel=INFO
```

## Structure

- `app/core/` — settings, security (JWT/RBAC), logging, Celery app
- `app/models/` — SQLAlchemy ORM models, one file per schema area (§5)
- `app/schemas/` — Pydantic request/response models
- `app/services/` — business logic (ingestion, review hard-gate, audit)
- `app/api/v1/` — versioned routers
- `app/workers/` — Celery task chain, one file per pipeline stage (§3.1)
- `app/ml/` — ML pipeline modules (preprocessing/ocr/digitization/
  classification/explainability/rag) — see inline `TODO(§7.x)` markers
- `app/fhir/` — FHIR resource mapping + push service (§10)
- `alembic/` — migrations, including the audit_log immutability trigger
- `tests/` — pytest suite; `test_review_hard_gate.py` is the mandatory
  §8.3/§16.3 negative test proving the approval gate cannot be bypassed

## Coding standards

`ruff` + `black` formatting, `mypy --strict` on `app/`, Google-style
docstrings on public functions (§19).
