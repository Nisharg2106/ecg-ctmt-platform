# Phase 11 — Stage D Report: Extraction Persistence & Migrations

**Status:** Implemented & Verified on Local PostgreSQL 18.7 (`pgvector 0.8.1`)  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Scope & Implementation
- [backend/app/models/stage_d_extractions.py](backend/app/models/stage_d_extractions.py): Separate Stage D tables (`stage_b_ecg_extractions`, `stage_b_ecg_leads`, `stage_c_ctmt_extractions`, `stage_c_ctmt_measurements`, `stage_d_extraction_tasks`).
- Authoritative ownership enforced via composite foreign keys binding `(job_id, upload_id)`, `(pdf_manifest_page_id, job_id)`, `(extraction_id, job_id)`, and optional `(source_manifest_page_id, job_id)`.
- [backend/app/services/extraction_persistence.py](backend/app/services/extraction_persistence.py): Run-scoped artifact keys (`stage_b/...`, `stage_c/...`), atomic promotion to `is_current=True` only after artifact writes and DB inserts succeed, `duration_seconds` -> `duration_s` mapping, and immutability once `locked_by_review_id` is set.
- Migrations verified in `backend/tests/test_migrations.py` (`7 passed` on PostgreSQL 18.7, including upgrade from seeded pre-Stage-D `0007`, empty downgrade/re-upgrade, and populated downgrade refusal).
- **Pending:** PostgreSQL 16 + `pgvector` verification (blocked on Docker Desktop).
