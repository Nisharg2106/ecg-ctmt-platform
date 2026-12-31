# PDF page-detection pipeline (Phase 2)

Package: `backend/app/pdfpipeline/` (no DB/FastAPI imports; usable from CLI, workers, tests).

Flow per page: render (pypdfium2) -> visual quality features -> scanned? -> blank? -> orientation (OCR evidence over
4 rotations, early-exit when upright) -> layout OCR (psm 3) -> rule classifier (+ psm 11 fallback if uncertain)
-> routing (extracted / skipped / held_for_review) -> document grouping + stage ordering + context checks.

Outputs a manifest (`schema.py`): source_doc_id (sha256 prefix, not filename), original page number, page_type
(ecg|ctmt|other|uncertain), ctmt_subtype, phase_name/order, heuristic `score` (**not calibrated**, `confidence_calibrated=false`),
text_source, rotation, quality metrics, extraction/review status + reasons. **No OCR text or identifiers are stored.**

## Run (PowerShell)
```powershell
cd backend
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"           # installs pypdfium2, pytesseract, opencv, numpy
# Install Tesseract for Windows (UB Mannheim build) and add it to PATH
python -m app.pdfpipeline.cli process C:\path\to\report.pdf --out C:\phi_out\doc1
python -m unittest tests.pdfpipeline.test_pdf_pipeline -v     # or: pytest tests/pdfpipeline
python ..\ml\evaluation\eval_page_classification.py --labels ..\ml\evaluation\page_labels_draft.csv --manifests C:\phi_out
```
Output folders contain PHI images: keep them outside the repo.

## Measured results (dev only; 11 PDFs, 143 pages; labels are an AI-drafted, NOT human-verified set)
The vocabulary/rules were designed after looking at these same files, so these numbers are **optimistic, not held-out**.
| class | precision | recall | support |
|---|---|---|---|
| ctmt | 1.00 | 0.953 | 129 |
| ecg | 0.714 | 0.417 | 12 |
| other | 1.00 | 0.50 | 2 |

Routing: 126 relevant pages auto-forwarded to the correct branch, 14 held for review, **1 forwarded to the wrong branch**
(a CTMT page read as ECG), 0 relevant pages silently dropped, 0 non-relevant pages leaked into a model.
CTMT sub-type accuracy 0.837. 89/101 stage captures got a phase label (not validated against ground truth).
Known weaknesses: resting-ECG pages are text-poor so rules miss most (they go to review, not guessed); orientation is "unreliable"
on 4-5 sparse pages; X-ray image-only page needs a visual classifier.
Speed on 1 CPU: ~4-6 s/page for scanned pages. Time/cost is dominated by Tesseract (CPU only; no paid APIs).

## Not done / blockers
- PaddleOCR vs Tesseract comparison: **not performed** (PaddleOCR not installable offline here). `OcrEngine` protocol is ready.
- EfficientNet-B0/ResNet-50 page classifier: **not trained** — needs human-verified labels and far more than 143 pages from 11 patients.
- PyMuPDF not used (AGPL); pypdfium2 chosen. Tesseract is Apache-2.0.
- Not wired into the upload API/DB/dashboard yet; limits (size/pages/magic bytes) exist in the library only.
- Unit tests ran here (19 pass); backend DB tests, Docker, and frontend were **not** run.


# Integration into the platform (Phase 3)

```
POST /api/v1/uploads  (clinician/admin; multipart: form field `hospital_reference_key` + `files`; PDFs sniffed by content)  -> original stored under a server-generated key
        |  (cheap checks only: magic bytes, size, non-mixed bundle; audit "upload.create"; COMMIT)
        v  Celery: pdf.process_job
 worker: open PDF (encrypted/corrupt/too many pages => status "rejected", no retries)
        -> app.pdfpipeline -> previews (all pages) + upright images (routed pages) to object storage
        -> ONE transaction: pdf_manifest_pages rows + (mappable extracted pages) upload_documents rows
           + job status "completed" + audit "pdf.processing_completed" (counts only)
        -> after commit: preprocessing -> OCR -> digitization -> classification (NO findings) -> report -> clinician review gate
GET /api/v1/uploads/{upload_id}/pdf-manifests                                  (clinician/admin; metadata only)
GET /api/v1/uploads/{upload_id}/pdf-manifests/{job_id}/pages/{n}/preview      (clinician/admin; PHI image; audit-logged)
```
- **Tables** (migration `0004_pdf_page_manifest`, additive): `pdf_processing_jobs` (status queued/processing/completed/failed/rejected, attempts, flags, groups, error_code) and `pdf_manifest_pages` (original page number, page_type ecg/ctmt/other/uncertain, subtype, phase, rule score + `confidence_calibrated=false`, rotation, extraction/review status, review_reasons, signals, quality, storage URIs, link to `upload_documents`).
- **Only pages with a legacy equivalent are forwarded** downstream: ECG -> `ecg_rhythm_strip`; CTMT stage capture -> `tmt_stage_median_capture`; summary table -> `tmt_summary_table`. ST/average tables, "other", "uncertain" and held pages stay in the manifest only. Phases the legacy enum cannot represent (e.g. timed recovery) are left null for manual tagging.
- **Clinical predictions remain disabled.** The classification worker writes no `EcgFinding`; reports are drafted with "automated clinical predictions are not enabled" and still require clinician approval.
- **Security:** PDF parsing happens in the worker, not the web process; client filenames are never used in storage keys; page images are PHI (restricted to clinician/admin and audit-logged); manifests contain no OCR text.
- **Retry/idempotency:** completed/rejected jobs are no-ops on duplicate delivery; the last failed retry marks the job `failed`.
- **Limits** (env): `PDF_MAX_BYTES` (default 100 MB), `PDF_MAX_PAGES` (default 100). `page_index` of forwarded pages = `file_index*1000 + page_number - 1`.
- **Known gaps:** no retention/deletion job for stored page images yet; no endpoint to re-queue a `failed`/stuck `queued` job; any clinician/admin can read manifest metadata of any upload (no per-user ownership); `hospital_reference_key` is still a query parameter (appears in access logs); preview fetch writes one audit row per view.
