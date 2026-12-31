# Phase 11 — Existing Architecture Audit

**Overall Verdict:** `PHASE11_BLOCKED` (live Compose verification pending Docker Desktop)  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false` (AWS deployment and model training out of scope)  

## Audited Baseline & Integration Findings
- **Upload & PDF Pipeline (`backend/app/api/v1/uploads.py`, `backend/app/workers/pdf_pipeline_worker.py`):**
  - `POST /api/v1/uploads` previously accepted legacy image uploads alongside PDFs; updated in Stage H to enforce PDF-only uploads via content sniffing (`sniff_is_pdf`) while keeping corrupt/encrypted PDFs on `ingest_pdf_upload`.
  - Frontend [UploadPage.tsx](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/frontend/src/pages/UploadPage.tsx) updated to `accept="application/pdf,.pdf"`.
- **Database & Ownership (`backend/app/models/stage_d_extractions.py`, `backend/alembic/versions/`):**
  - Legacy Phase 8 tables (`DigitizedSignal`, `ExtractedField`, `EcgFinding`, `CtmtFinding`) preserved untouched; Stage D added isolated extraction tables (`stage_b_ecg_extractions`, `stage_b_ecg_leads`, `stage_c_ctmt_extractions`, `stage_c_ctmt_measurements`, `stage_d_extraction_tasks`) with composite FK ownership back to `PdfProcessingJob` and `PdfManifestPage`.
  - Current Alembic head: `0010_stage_e2_review_bind (head)`.
- **Packaging (`backend/Dockerfile`, `backend/Dockerfile.prod`):**
  - `backend/Dockerfile` omitted `digitization` and `ctmt_extraction` before `pip install --no-cache-dir .` in `builder`; fixed in Stage H.
  - [backend/Dockerfile.prod](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/backend/Dockerfile.prod) exists and remains tracked as a separate packaging check.
- **Broker & Scheduler (`infra/docker-compose.yml`, `backend/app/core/celery_app.py`):**
  - `celery-worker` runs with embedded Beat (`-B`) and `recover-pending-stage-d-every-60s`; live Compose Redis recovery remains pending Docker Desktop.
- **Clinical Labels (`backend/app/models/review.py`):**
  - `DraftReport` and `ValidatedCase.finding_labels` exist for clinician review and RAG retrieval only; no authoritative clinical outcome/ground-truth label table exists.
