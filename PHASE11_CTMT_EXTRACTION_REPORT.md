# Phase 11 — CTMT Extraction Report

**Overall Verdict:** `PHASE11_BLOCKED` (live Compose verification pending Docker Desktop)  
**Real-World CTMT Validation Verdict:** `NOT_PERFORMED` (synthetic `alpha` CTMT PDFs only)  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Parser & Storage Summary
- **Package:** `backend/ctmt_extraction/alpha_parser.py` (packaged in wheel and `backend/Dockerfile` `builder` stage).
- **Extracted Measurements:** Resting & peak HR, resting & peak BP (preserving printed pair and systolic/diastolic components), exercise duration, METs, and exercise-stage / recovery rows (`scope="stage"`, `phase="recovery_*"`).
- **Extraction Methods & Statuses:** Uses embedded PDF text first with positional local Tesseract OCR fallback for raster pages; preserves `unit`, 1-based `source_page`, `original_text`, `extraction_method`, and explicit statuses (`extracted`, `missing`, `not_applicable`, `ambiguous`, `unreadable`).
- **Persistence & UI:** Stored in `stage_c_ctmt_extractions` and `stage_c_ctmt_measurements` (binding `(extraction_id, job_id)` and optional `(source_manifest_page_id, job_id)`); grouped by `phase` in [UploadExtractionPanel.tsx](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/frontend/src/components/UploadExtractionPanel.tsx) with source-page preview links using `job_id` + `source_page`.
- **Scope Boundary:** Only the synthetic `alpha` template is implemented; unsupported templates are marked `unsupported` and routed for manual review.
