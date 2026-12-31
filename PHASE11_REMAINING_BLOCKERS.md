# Phase 11 — Remaining Blockers

**Workspace Baseline:** `ecg-ctmt-platform-phase8` (Phase 11 Synthetic Workflow Closed & Accepted)  
**Synthetic Workflow Readiness (Local + Isolated Compose):** `PASS`  
**Overall Clinical / Production Readiness Verdict:** `PHASE11_BLOCKED`  
**Real-World ECG Validation Verdict:** `NOT_PERFORMED`  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false` (AWS deployment and model training remain outside Phase 11 scope)  

## Resolved in Phase 11
- Isolated Compose verification (`ecgctmt_stageh`) **PASSED**: PostgreSQL `16.16` + `pgvector 0.8.7`, Alembic `0010_stage_e2_review_bind`, non-editable `/opt/venv` imports (`digitization.pipeline`, `ctmt_extraction.alpha_parser` without `/app` extractor sources), live Redis Beat recovery, and the full browser upload-to-review + auto-refresh (`Processing -> Ready` without reload) + post-rerun snapshot preservation walkthroughs.

## Open Blockers (Tracked for Phase 12+)
1. **Real-World Extraction Validation (`NOT_PERFORMED`):**
   - All Phase 11 checks used synthetic ECG and `alpha` CTMT PDFs only. Real hospital/clinical PDFs across vendor layouts and scan qualities have not been evaluated (Phase 12 scope).
2. **Authoritative Clinical Ground-Truth Labels (`NOT_ASSESSED`):**
   - No clinical outcome/ground-truth label source exists in the schema (`labels.confirmation.status = "not_assessed"`). Tracked separately from extraction validation.
3. **Production Dockerfile (`backend/Dockerfile.prod`):**
   - Tracked as a separate packaging check outside the Stage H `backend/Dockerfile` change.
