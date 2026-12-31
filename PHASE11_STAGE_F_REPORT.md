# Phase 11 — Stage F Report: Upload-Detail ECG & CTMT Inspection UI

**Status:** Implemented & Verified Locally (PostgreSQL 18.7 & Vitest)  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Scope & Implementation
- [backend/app/api/v1/pdf_manifest.py](backend/app/api/v1/pdf_manifest.py) & [backend/app/schemas/pdf_manifest.py](backend/app/schemas/pdf_manifest.py):
  - `GET /api/v1/uploads/{upload_id}/extractions`: returns combined modality status, latest `is_current` Stage B/C extractions, and preserved `approved_snapshot` metadata without leaking `s3://` URIs.
  - `GET /api/v1/uploads/{upload_id}/extractions/ecg/{extraction_id}/waveform`: bounded single-lead waveform coordinates (`s`/`mV` when calibrated, `px`/`px` when uncalibrated), preserved fractional `sampling_rate_hz`, `null` for missing-sample gaps, role enforcement (`clinician`/`admin`), cross-upload `404` isolation, and audit logging.
- [frontend/src/components/UploadExtractionPanel.tsx](frontend/src/components/UploadExtractionPanel.tsx) & [frontend/src/pages/UploadDetailPage.tsx](frontend/src/pages/UploadDetailPage.tsx): side-by-side ECG page preview + faithful `<svg>` waveform plot, CTMT phase-grouped measurements with `job_id` + `source_page` preview links, distinct **Approved Review Snapshot** banner, and demo-mode hiding.
- `test_phase11_stage_f.py`: `2 passed`; `UploadDetailPage.test.tsx`: `11 passed`.
