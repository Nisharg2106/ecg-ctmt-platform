# Phase 11 — Test Report (Phase 11 Baseline)

**Workspace Baseline:** `ecg-ctmt-platform-phase8` (Phase 11 Synthetic Workflow Closed & Accepted)  
**Synthetic Workflow Readiness (Local + Isolated Compose):** `PASS`  
**Clinical & Production Readiness:** `PHASE11_BLOCKED` (real-world validation `NOT_PERFORMED`, clinical labels `NOT_ASSESSED`, `backend/Dockerfile.prod` separate check)  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false`  

---

## 1. Live Isolated Compose Verification (`ecgctmt_stageh`, Docker `29.7.2`, Disposable Volumes)
1. **PostgreSQL 16 + `pgvector` & Alembic Revision:** **PASS**
   - `PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1)`, `pgvector 0.8.7`, `alembic current`: `0010_stage_e2_review_bind (head)`.
2. **Non-Editable Backend Installation (Isolated Without `/app` Extractor Sources):** **PASS**
   - Built `backend/Dockerfile` (`--target production`), confirmed `/app/digitization` and `/app/ctmt_extraction` do not exist (`No such file or directory`), and imported both from `/tmp` with `PYTHONPATH=''`:
     - `/opt/venv/lib/python3.11/site-packages/digitization/pipeline.py`
     - `/opt/venv/lib/python3.11/site-packages/ctmt_extraction/alpha_parser.py`
   - `backend/Dockerfile.prod` remains tracked separately.
3. **Browser Walkthrough (Auto-Refresh `Processing -> Ready` Without Reload, Approval & Post-Rerun Preservation):** **PASS**
   - Walkthrough 1 (`STAGEH-BROWSER-001`, `uploadId=e3604964-ff29-4146-89a0-8045eb96611f`): verified ECG preview + waveform, CTMT `alpha` measurements + `Page 1` drawer, approval (`bfd32089-da22-47ea-8804-ef6c3d14c382`, `snapshot=fdedfa341f77a2ce8b8c58d9f35b4d46`), and post-rerun (`dba85f57-d0dd-4ef3-a999-8ae06fde1a29`, `498.75 Hz`) superseded banner opening the preserved approved snapshot.
   - Walkthrough 2 (`STAGEH-AUTOREFRESH-001`, `uploadId=dbed59bb-5a11-430b-8282-9bee75c4744b`): verified `ECG: Processing` and `CTMT: Processing` refreshed automatically to `ECG: Ready` and `CTMT: Ready` (with ECG SVG waveform + CTMT measurements) **without any manual page reload**, and approved `DraftReport` `0ce281b1-082c-4466-a976-dcb4ea067596` retained `snapshot=3210e2f5778135c31c15c2321094cae8`.
4. **Live Redis Interruption & Automatic Beat Recovery (`STAGEH-REDIS-002`):** **PASS**
   - Stopped `redis`; committed manifest + `2` durable `StageDExtractionTask(status='pending')` rows (`0` drafts) for `upload_id=5540ee9c-2875-4e2e-9c73-b8d61b16fc0a`.
   - Restarted `redis`; Celery Beat (`recover-pending-stage-d-every-60s`) automatically completed both tasks and finalized `1` `DraftReport` in `54s`, with `stage_b=1`, `stage_c=1`, `drafts=1` (zero duplicates).

---

## 2. Local Automated Test Suites
1. **Backend Stage H + Phase 11 Regression Suite (PostgreSQL `18.7`, `pgvector 0.8.1`):** **PASS** (`40 passed, 0 failed, 0 skipped` in 278.06s).
2. **Frontend Vitest & Production Build:**
   ```powershell
   npm --prefix frontend test -- --run src/pages/__tests__/UploadDetailPage.test.tsx src/pages/__tests__/ReportReviewPage.test.tsx && npm --prefix frontend run build
   ```
   - **Result:** **20 passed, 0 failed, 0 skipped** (`ReportReviewPage.test.tsx`: 8, `UploadDetailPage.test.tsx`: 12 including automatic `Processing -> Ready` refresh); `tsc -b && vite build` succeeded (119 modules).

---

## 3. Real-World ECG Validation Verdict
- **Verdict:** `NOT_PERFORMED` (synthetic PDFs only; planned for Phase 12).
