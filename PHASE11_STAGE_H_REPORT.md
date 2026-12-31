# Phase 11 — Stage H Report: Packaging, PDF-Only Enforcement & Compose Status

**Status:** Local Fixes & 40-Test Backend Suite Passed; Live Compose Blocked on Docker Desktop  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Changes Implemented
1. [backend/Dockerfile](backend/Dockerfile): Added `COPY digitization ./digitization` and `COPY ctmt_extraction ./ctmt_extraction` in `builder` before `pip install --no-cache-dir .`. ([backend/Dockerfile.prod](backend/Dockerfile.prod) remains tracked as a separate packaging check outside this change.)
2. [backend/app/api/v1/uploads.py](backend/app/api/v1/uploads.py): Enforced PDF-only uploads via `sniff_is_pdf`, returning HTTP `422` for image-only, mixed, or `.pdf`-renamed image files with zero DB/storage writes, while keeping corrupt/encrypted PDFs on `ingest_pdf_upload`.
3. [frontend/src/pages/UploadPage.tsx](frontend/src/pages/UploadPage.tsx): Restricted file picker to `accept="application/pdf,.pdf"`.
4. [backend/app/workers/pdf_pipeline_worker.py](backend/app/workers/pdf_pipeline_worker.py) & [backend/tests/test_pdf_manifest_api.py](backend/tests/test_pdf_manifest_api.py): Aligned `_process_job` `job is None` return (`[], []`) and updated `test_worker_is_idempotent` / `test_corrupt_pdf_is_rejected_terminally` to check `([], [])` alongside their behavioral assertions.
5. [backend/tests/test_phase11_stage_h.py](backend/tests/test_phase11_stage_h.py): `2 passed`.

## Compose / Docker Blocker
- `docker info --format "{{.ServerVersion}}"` failed: `//./pipe/dockerDesktopLinuxEngine` not found (Docker Desktop is not running).
- Pending Compose checks: isolated Compose project build & import verification (`digitization.pipeline`, `ctmt_extraction.alpha_parser`), **PostgreSQL 16 + `pgvector`**, live browser upload-to-review flow in Compose, and **live Compose Redis broker interruption/recovery**.
