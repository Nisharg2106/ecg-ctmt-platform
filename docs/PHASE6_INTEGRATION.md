> **Phase 8 update.** `tests/test_phase6_workflow.py` (listed below as not run) was executed in Phase 8 against PostgreSQL 16 and passes (20/20) after two fixes (finalizer lock release; a stale dashboard expectation). Migration `0006_draft_report_context` is now merged with Phase 5's `0006_multimodal_findings` by revision `0007_merge_phase5_phase7b`. See `docs/PHASE8_INTEGRATION_REPORT.md`.

# Phase 6: integration (backend <-> page extraction <-> review dashboard <-> processing status)

## Which phase is this? (reconciling the two numberings)
| Source | Scheme | This work |
|---|---|---|
| Project brief ("Required Implementation Workflow") | Phases 1-7: audit, PDF pipeline, data quality, model interfaces, training/evaluation, **6 Integration**, 7 verification/deployment | **Phase 6** |
| `docs/MASTER_BUILD_PROMPT.md` (original product spec) | "Phase 1" (core pipeline + clinician UI) and a "Final Phase" (FHIR push, LLM-RAG reports, Kubernetes, observability, pilot harness) | Completes the unfinished part of its Phase 1 acceptance list (functional Review Queue, Report Review & Approve, Dashboard, Audit Log). Its **Final Phase is NOT started** and depends on validated models. |

Phase 6 has no clinical-label or model dependency, so it can proceed while those are blocked. Phase 7 (verification/deployment) is next and needs real infrastructure.

## Defects found by reading the code (all fixed here, none yet proven on PostgreSQL)
1. **One draft report per page.** `report_generation_worker` created a `DraftReport` for every document, so a 13-page PDF produced 13 pending reports.
2. **Stuck uploads.** No worker ever set `UploadDocumentStatus.failed`; a task that exhausted its retries left the page "in flight" forever and the upload hung silently (spec 8.1).
3. **`requires_manual_review` was never set** (spec 8.2).
4. **Rejected pages ended their chain with nothing to settle the upload**, which would have hung an upload whose last page was rejected.
5. Workers logged `str(exc)` (may contain content); now only the exception class is logged.
6. The audit-log endpoint returned unbounded ORM rows without a response schema; the dashboard returned two counts.

## Design
`app/orchestration/state.py` (pure, 22 tests incl. a 3,000-case fuzz of the invariants) decides; `app/services/upload_finalizer.py` applies it under a **row lock** on the upload so concurrent "last page" tasks serialise.
- A page that finishes its chain stays `generating_report`; when nothing for the upload is queued/in flight (all PDF jobs terminal, no page in flight) **exactly one** draft is created `pending_review`, the pages move to `pending_review`, and `draft_report.generated` is audit-logged (counts only).
- A page failing after its retries is marked `failed` (`stage:ExceptionClass` only), audit-logged, and re-triggers finalisation so the rest of the upload is not blocked. Pages rejected at triage/preprocessing and PDF jobs that end without forwarding pages also re-trigger it.
- `requires_manual_review` is true iff a **data-quality** reason exists (held/uncertain/failed pages, failed/rejected PDF, missing ECG/CTMT page, unverified stage order, ...). "Clinical predictions disabled" and "templated, not LLM" are shown to every reviewer as **notices**, not triage flags (they would be true for every draft and carry no information).
- The draft narrative is a deterministic, counts-only template (tests assert it never contains finding/advice vocabulary). **It can never approve anything**: creation is always `pending_review`; only `review_service` (hard gate) changes that.
- New table `draft_report_contexts` (reasons + counts; migration `0006`, additive and idempotent because `0001` builds the schema from current models). The hard-gate table is untouched.

## API additions
| Endpoint | Access | Purpose |
|---|---|---|
| `GET /uploads/{id}/processing-status` | signed-in | one state (`queued, processing, awaiting_clinician_review, approved, rejected_by_clinician, rejected, failed, no_reviewable_content`), PDF job + page-status counts, draft id; statuses only |
| `GET /review-queue/items` | clinician | pending drafts with reasons and page counts; `sort`, `requires_manual_review`, `limit<=100`, `offset` |
| `GET /draft-reports/{id}` | clinician | draft + reasons + notices |
| `GET /dashboard/metrics` | clinician/admin | real counts and turnaround; **no** confidence/accuracy figures |
| `GET /audit-log` | admin | now filterable (`action, resource_type, resource_id, actor_id, since, until`), `limit<=200` |
Existing `POST /draft-reports/{id}/review` and `GET /review-queue` are unchanged.

## Frontend (now API-connected)
Upload detail shows live processing status; **Review queue** (needs-attention first, filters, pagination); **Report review** (editable draft, reasons, original-page previews via the existing manifest view, mandatory "I have reviewed the original pages" confirmation, comment required to reject; actions map to the existing hard gate); **Dashboard**; **Audit log** (admin). Navigation is role-aware (display only; the server enforces roles). **Admin page is still not implemented** and says so (no users API exists).

## Verified here vs not verified
Ran: orchestration tests (22), plus all earlier offline suites; static import/kwarg checker (116 files); `tsc --strict` against approximate library stubs with 0 errors (and a mutation check showing it catches type errors).
**Not run (no PostgreSQL/Celery/Docker/npm registry in the sandbox):** `tests/test_phase6_workflow.py` (20 tests, incl. a real concurrency race for the row lock and the migration), migration `0006`, `npm run build`, the Celery chain end to end, and real-browser behaviour. Treat the DB-bound code as unproven until those run.

## Not done
Explainability (inert; produces no artifact), admin/users API and UI, FHIR/EMR push and LLM-RAG report text (original "Final Phase"), notifications, per-user ownership of uploads, retention/deletion of stored page images, a "re-queue stuck job" action, waveform/digitisation viewer, and any clinical prediction.
