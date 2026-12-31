# Phase 11 — Stage C Report: Standalone Alpha CTMT Parser

**Status:** Implemented & Verified Locally (Synthetic `alpha` CTMT PDFs)  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Scope & Implementation
- Standalone `ctmt_extraction.alpha_parser` package extracting resting/peak HR, resting/peak BP, exercise duration, METs, exercise-stage rows, and recovery rows (`scope="stage"`, `phase="recovery_*"`).
- Embedded PDF text extraction first with bounded local Tesseract OCR fallback preserving row/column word positions for table alignment.
- Preserves `unit`, 1-based `source_page`, `original_text`, `extraction_method`, and explicit statuses (`extracted`, `missing` for `--`, `not_applicable` for `-`, `ambiguous`, `unreadable`).
- Packaged in `backend/pyproject.toml` (`ctmt_extraction`) and verified importable from built wheel outside workspace.
- **Real-World Validation:** Not performed (synthetic `alpha` CTMT fixtures only).
