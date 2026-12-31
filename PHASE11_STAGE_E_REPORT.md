# Phase 11 — Stage E Report: Worker Integration & Clinician Approval Binding

**Status:** Implemented & Verified Locally (PostgreSQL 18.7)  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Stage E1 — Worker Extraction & Draft Readiness
- [backend/app/workers/pdf_pipeline_worker.py](backend/app/workers/pdf_pipeline_worker.py) persists `StageDExtractionTask` rows atomically with `PdfManifestPage`, dispatches Stage B ECG digitization and Stage C `alpha` CTMT parsing with stable `operation_id`s, and supports `StaleOperationError` on delayed incomplete retries.
- [backend/app/services/upload_finalizer.py](backend/app/services/upload_finalizer.py) waits until expected Stage B/C tasks reach terminal states and flags partial/unsupported/failed/uncertain results for manual review.
- `test_phase11_stage_e1.py`: `4 passed`.

## Stage E2 — Clinician Approval Binding & Automatic Broker Recovery
- [backend/app/services/review_service.py](backend/app/services/review_service.py) locks `Upload FOR UPDATE`, validates `expected_snapshot_id`, returns HTTP `409 Conflict` if superseded by a rerun, and locks exact reviewed runs atomically with approval and audit logging.
- [backend/app/core/celery_app.py](backend/app/core/celery_app.py) configures `recover-pending-stage-d-every-60s` with Celery worker embedded Beat (`-B`) in `infra/docker-compose.yml`.
- `test_phase11_stage_e2.py`: `4 passed`; `frontend/src/pages/__tests__/ReportReviewPage.test.tsx`: `8 passed`.
- **Pending:** Live Compose Redis broker interruption/recovery verification (blocked on Docker Desktop).
