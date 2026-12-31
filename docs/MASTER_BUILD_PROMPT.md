# MASTER BUILD PROMPT
## AI-Based Automated ECG & CTMT Report Interpretation Platform

**Document type:** Combined AI-agent build specification + formal Software Requirements Specification (SRS)
**Intended readers:** (1) An AI coding agent (e.g., Claude Code) tasked with implementing this system end-to-end, and (2) Human reviewers (professor, client, dev team) who need a complete, unambiguous specification.
**Build structure:** Two phases — **Phase 1 (Foundation & Scaffolded Intelligence)** and **Final Phase (Production, Integration & Clinical Validation)**. Do not skip ahead to Final Phase work while Phase 1 acceptance criteria are unmet.

> **Instruction to the AI agent reading this document:** Treat every numbered requirement below as mandatory unless explicitly marked `(OPTIONAL)` or `(STRETCH)`. Where a decision is not specified, apply the default stated in §1.4 ("Resolved Defaults") rather than inventing a new one. If, and only if, a genuine ambiguity remains that these defaults do not resolve, stop and ask a clarifying question before writing code — do not silently guess on anything touching patient-safety logic (§8), security (§9), or the clinician-approval gate (§8.3).

---

## 0. TABLE OF CONTENTS

1. Project Identity, Context & Non-Goals
2. Resolved Technology Stack (Industry-Standard, Justified)
3. System Architecture (Components & Data Flow)
4. Repository & Codebase Structure
5. Data Model / Database Schema
6. API Specification (all endpoints, both phases)
7. ML/AI Pipeline — Full Technical Detail
8. Clinical Safety Workflow (State Machine & Hard Gates)
9. Security, Privacy & Compliance (DPDP Act 2023)
10. FHIR / EMR Integration Specification
11. Frontend Application Specification
12. Explainability (XAI) Requirements
13. RAG-Grounded Report Generation Specification
14. Non-Functional Requirements
15. Testing & Validation Strategy
16. PHASE 1 — Detailed Scope, Deliverables & Acceptance Criteria
17. FINAL PHASE — Detailed Scope, Deliverables & Acceptance Criteria
18. DevOps, CI/CD & Deployment
19. Coding Standards & Engineering Conventions
20. Hard Constraints — Things the AI Agent Must NEVER Do
21. Definition of Done (Per Module & Per Phase)
22. Suggested Timeline (Academic Semester Mapping)
23. Final Submission / Deliverables Checklist
24. Open Questions Protocol
25. Glossary of Domain & Technical Terms
26. End-to-End Operational Walkthrough (Worked Example)

---

## 1. PROJECT IDENTITY, CONTEXT & NON-GOALS

### 1.1 What this system is
An AI-assisted platform that ingests **ECG** and **CTMT (Cardiac Treadmill Test / exercise stress test)** reports from **PDFs, flatbed scans, or mobile-phone photographs**, digitizes the printed waveform, extracts structured clinical fields via OCR, classifies cardiac findings using deep learning, generates a **draft** narrative report grounded in similar clinician-approved historical cases (RAG), and — **only after mandatory clinician review and explicit approval** — pushes the structured, approved result into a hospital EMR via **FHIR**.

### 1.2 What this system is explicitly NOT
- **Not** an autonomous diagnostic authority. It never writes an unreviewed AI finding to a patient record.
- **Not** a real-time/continuous ICU telemetry system — this is a per-report, batch/near-real-time interpretation system.
- **Not** a treatment-recommendation or prescribing system.
- **Not**, in Phase 1, connected to any real hospital EMR or real patient data. Phase 1 runs entirely on public/synthetic data in an isolated environment.

### 1.3 Primary users
- **Cardiologist / physician reviewer** — reviews, edits, approves/rejects every AI-drafted interpretation.
- **Hospital IT/integration admin** — manages FHIR endpoints, API keys, system configuration.
- **Compliance/quality admin** — reviews audit logs, pilot metrics, model-version history.
- **(Academic context)** — you, the student/developer, plus your evaluating professor, who will assess this against the literature-review-derived research gaps already identified for this project.

### 1.4 Resolved Defaults (use these; do not re-litigate)
| Open question in original brief | Resolved default for this build |
|---|---|
| Tech stack | See §2 — fully specified, industry-standard, justified. |
| Phase split | **Phase 1** = ECG + CTMT pipelines both scaffolded and functional end-to-end on **public/synthetic data**, no real EMR. **Final Phase** = real hospital pilot-readiness: FHIR EMR integration, RAG-grounded report generation with LLM, full security/compliance hardening, clinical validation harness, production deployment. |
| Real hospital data | Not available at build time. Phase 1 and most of Final Phase must be built and demoed against **public datasets (PTB-XL, PhysioNet Challenge 2024 digitization data, CPSC2018)** plus a **synthetic CTMT data generator** (§7.5) built by this project, since no public CTMT dataset exists (confirmed by literature review, Gap 2). The Final Phase must include a **pluggable "hospital data adapter"** so real data can be dropped in later without re-architecting. |
| LLM provider for RAG report generation | Build against a **pluggable LLM interface** (see §13.2) — do not hard-code a single vendor. Default local/dev implementation uses a small open-weight instruction-tuned model; production config supports swapping in any OpenAI-compatible endpoint hosted in an India data-residency-compliant region. |
| Deployment target | Phase 1: Docker Compose, local/single-VM. Final Phase: Kubernetes (Helm charts), India-region cloud or on-prem, per client's data-residency requirement. |

---

## 2. RESOLVED TECHNOLOGY STACK

Chosen for: async I/O performance (many concurrent OCR/inference jobs), strong typing end-to-end, first-class OpenAPI generation (needed for the "API documentation" deliverable), mature healthcare-interoperability libraries, and a stack that is genuinely common in Indian healthtech engineering teams (so the deliverable is credible to a real client, not just an academic toy).

### 2.1 Backend
- **Language/Runtime:** Python 3.11+
- **Web framework:** FastAPI (async, native OpenAPI/Swagger generation — satisfies deliverable §11.2 of the original brief)
- **Validation:** Pydantic v2
- **ORM/Migrations:** SQLAlchemy 2.0 (async) + Alembic
- **Database:** PostgreSQL 15+ with the `pgvector` extension (relational clinical data + vector similarity search for RAG retrieval in one engine — avoids running two databases)
- **Cache / message broker:** Redis 7+
- **Async task queue:** Celery (workers for OCR, digitization, inference, report generation — anything that must not block the HTTP request thread)
- **Object storage:** MinIO (S3-compatible, self-hostable in India) for dev/Phase 1; AWS S3 `ap-south-1` or an empanelled India cloud provider for Final Phase production, behind the same S3-compatible interface so code doesn't change.

### 2.2 ML / Computer Vision / NLP
- **Deep learning framework:** PyTorch 2.x
- **Image preprocessing:** OpenCV (denoise, deskew, perspective correction, gridline/contour detection)
- **OCR engine:** Tesseract OCR (baseline) with a TrOCR (HuggingFace `transformers`) fine-tuned fallback for low-confidence regions — matches the literature finding (Lit. Review [12]) that preprocessing choice materially affects OCR accuracy and that a hybrid OCR+ML pipeline outperforms OCR alone.
- **ECG digitization:** Custom pipeline combining classical grid/line detection (Hough transform, per Lit. Review [8]) with a learned U-Net segmentation model to isolate trace pixels, calibrated to millivolts/time using the detected printed grid — never assumed.
- **ECG classification:** PyTorch CNN+Transformer multi-label model (ResNet-18 backbone + multiscale attention + Transformer encoder, per Lit. Review [1][4]), served via **ONNX Runtime** for fast, framework-agnostic inference in production.
- **CTMT classification (Phase 1):** Classical ML (scikit-learn: gradient-boosted trees + logistic regression ensemble) on engineered P/QRS/T-wave timing/amplitude features (per Lit. Review [11]) — deliberately **not** deep learning in Phase 1, because no sufficiently large CTMT dataset exists yet; this is a literature-grounded, honest design choice, not a shortcut.
- **Explainability:** `captum` (Grad-CAM, Integrated Gradients) for the deep models; `shap` for the classical CTMT model.
- **Embeddings (for RAG retrieval):** `sentence-transformers` (bio/clinical-domain checkpoint) generating vectors stored in `pgvector`.
- **Experiment tracking / model registry:** MLflow (self-hosted), enforcing the brief's requirement (§6.2, §7.3) for **auditable model versioning and locked model artifacts per version**.

### 2.3 FHIR / Interoperability
- **FHIR client/model library:** `fhir.resources` (Python, Pydantic-based FHIR R4 models)
- **Test FHIR server:** HAPI FHIR (Docker container) used in dev/staging to validate integration before touching any real hospital endpoint
- **Auth to FHIR endpoints:** SMART-on-FHIR OAuth2 client-credentials flow

### 2.4 Frontend
- **Framework:** React 18 + TypeScript, built with Vite
- **Styling/components:** TailwindCSS + shadcn/ui (accessible, professional, fast to build — appropriate for a clinical review UI)
- **State/data-fetching:** TanStack Query (server state) + Zustand (light client state)
- **Forms/validation:** React Hook Form + Zod
- **Charting/waveform rendering:** a canvas/WebGL-based ECG trace renderer (custom, since off-the-shelf chart libraries don't render clinical grid-calibrated waveforms correctly) — build this as a dedicated `<EcgTraceViewer>` component.

### 2.5 Security & Identity
- **AuthN/AuthZ:** OAuth2 + JWT (access + refresh tokens), `python-jose` for token handling, RBAC middleware enforcing roles: `clinician`, `admin`, `viewer`, `system`
- **Secrets management:** environment-injected via a managed secret store (HashiCorp Vault or cloud-native KMS) — **never** committed to source control, **never** baked into images
- **Encryption:** TLS 1.2+ everywhere (Nginx/Traefik terminator); AES-256 at rest via Postgres TDE/column-level encryption for any direct identifier and S3 server-side encryption (SSE-KMS) for stored images/PDFs

### 2.6 Observability & Ops
- **Structured logging:** `structlog`, JSON output, **zero PHI in logs** (see §20)
- **Metrics:** Prometheus + Grafana dashboards (upload volume, queue depth, per-stage latency, model confidence distributions, review turnaround time)
- **Tracing:** OpenTelemetry
- **CI/CD:** GitHub Actions (lint → test → build → container scan → deploy)
- **Containerization:** Docker (Phase 1: docker-compose; Final Phase: Kubernetes via Helm charts)

### 2.7 Testing
- **Backend:** pytest, pytest-asyncio, `httpx` test client, coverage ≥ 80% on non-ML code
- **Frontend:** Vitest + React Testing Library
- **Load testing:** Locust
- **ML validation harness:** custom retrospective/prospective evaluation scripts (§15.4) producing the exact metrics table the brief's §7.3/§10 requires (sensitivity, specificity, PPV, NPV, AUROC per finding class, with confidence intervals)

---

## 3. SYSTEM ARCHITECTURE

### 3.1 Component diagram (textual)

```
[Client Upload: Web UI / API]
        │  (PDF / image / photo)
        ▼
[API Gateway (FastAPI) ── AuthN/AuthZ, rate limiting]
        │
        ▼
[Ingestion Service] ──► [Object Storage (S3/MinIO)]
        │  enqueues job
        ▼
[Redis / Celery Task Queue]
        │
        ├──► [Preprocessing Worker]  (denoise, deskew, perspective-correct, quality gate F2)
        │
        ├──► [OCR Worker]            (header/clinical field extraction + confidence scores)
        │
        ├──► [Digitization Worker]   (grid detection → waveform extraction → calibrated signal)
        │
        ├──► [Inference Worker]      (ECG multi-label classifier / CTMT classifier, ONNX Runtime)
        │
        ├──► [Explainability Worker] (Grad-CAM / SHAP heatmap + feature-attribution generation)
        │
        └──► [Report-Generation Worker] (RAG retrieval from pgvector + LLM narrative draft)
        │
        ▼
[PostgreSQL] ◄── stores all structured results, statuses, audit events, model version links
        │
        ▼
[Review & Approval API] ──► [Clinician Review UI]
        │  (clinician approves)
        ▼
[FHIR Integration Service] ──► [Hospital EMR (FHIR R4 endpoint)]
        │
        ▼
[Immutable Audit Log] (every access/action, append-only)
```

### 3.2 Design principles (non-negotiable)
1. **Every pipeline stage is asynchronous and independently retryable** — a failure in digitization must not lose the OCR result already obtained.
2. **Every record carries a `model_version_id` for every AI-derived field** — full traceability from prediction back to the exact model artifact that produced it (brief §7.3).
3. **No stage silently proceeds past a low-confidence result** — it is flagged, not hidden (brief §6.5).
4. **The approval gate is enforced at the database layer**, not just the UI layer — an `Observation`/`DiagnosticReport` row cannot transition to `pushed_to_emr` status without a non-null `approved_by`, `approved_at`, and an associated audit-log row. This must be a DB constraint / transactional invariant, not just application logic that could be bypassed by a bug.

---

## 4. REPOSITORY & CODEBASE STRUCTURE

```
ecg-ctmt-platform/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/            # config, security, logging, celery app
│   │   ├── api/              # versioned routers: v1/uploads.py, v1/reviews.py, v1/fhir.py, ...
│   │   ├── models/           # SQLAlchemy models
│   │   ├── schemas/          # Pydantic request/response schemas
│   │   ├── services/         # business logic (ingestion, review workflow, audit)
│   │   ├── ml/
│   │   │   ├── preprocessing/
│   │   │   ├── ocr/
│   │   │   ├── digitization/
│   │   │   ├── classification/ecg/
│   │   │   ├── classification/ctmt/
│   │   │   ├── explainability/
│   │   │   └── rag/
│   │   ├── fhir/             # FHIR resource mappers, client
│   │   └── workers/          # Celery task definitions
│   ├── alembic/
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── pages/            # UploadPage, ReviewQueuePage, ReportReviewPage, DashboardPage, AdminPage, AuditLogPage
│   │   ├── components/       # EcgTraceViewer, ConfidenceBadge, HeatmapOverlay, RoleGate, ...
│   │   ├── api/               # generated OpenAPI client
│   │   ├── state/
│   │   └── styles/
│   └── package.json
├── ml/
│   ├── training/              # standalone training scripts (not served in prod)
│   │   ├── train_ecg_classifier.py
│   │   ├── train_ctmt_classifier.py
│   │   └── train_digitization_model.py
│   ├── datasets/               # dataset download/prep scripts (PTB-XL, CPSC2018, PhysioNet Challenge 2024)
│   ├── synthetic_ctmt/         # synthetic CTMT data generator (§7.5)
│   └── evaluation/             # retrospective/prospective validation harness (§15.4)
├── infra/
│   ├── docker-compose.yml       # Phase 1
│   ├── helm/                    # Final Phase Kubernetes charts
│   └── github-actions/
├── docs/
│   ├── architecture.md
│   ├── api/ (OpenAPI export)
│   ├── fhir-implementation-guide.md
│   ├── security-data-flow.md
│   └── model-validation-reports/
└── README.md
```

---

## 5. DATA MODEL / DATABASE SCHEMA

> All patient-identifying fields are stored **only** as an opaque `hospital_reference_key` (brief §6.2 — data minimization). No name, DOB, address, or contact info is ever stored in this system's own tables.

### 5.1 Core tables (fields listed are mandatory; extend, don't remove)

**`uploads`**
`id (uuid, pk)`, `hospital_reference_key (text)`, `source_format (enum: pdf | scan | photo)`, `storage_uri (the original, immutable, as-submitted file — a multi-page PDF or a zip of photos — retained unmodified for audit purposes, never edited after write)`, `uploaded_by (fk users)`, `uploaded_at`, `bundle_group_id (uuid, nullable — links multiple separate upload *events* that belong to the same clinical episode, e.g. the ECG uploaded today and a follow-up CTMT uploaded next week for the same visit workup; this is distinct from upload_documents below, which splits pages *within* a single upload event)`

**`upload_documents`** *(NEW — one upload may contain multiple physically distinct pages/photos; each is triaged, stored, and tracked independently, per §7.0)*
`id (uuid, pk)`, `upload_id (fk uploads)`, `page_index`, `storage_uri (this specific page's own image file — the working copy the pipeline actually reads from and writes derived artifacts against, split out from the parent upload's original file)`, `document_type (enum: ecg_rhythm_strip | tmt_summary_table | tmt_stage_median_capture | out_of_scope)`, `phase_name (nullable, enum: supine | standing | hypervent | stage_1 | stage_2 | stage_3 | stage_4 | peak_exercise | recovery_1 | recovery_2 | recovery_3 | recovery_4 | recovery_5 — only for tmt_stage_median_capture)`, `status (enum, see §8.1)`, `rejection_reason (nullable text)`

**`preprocessing_results`**
`id`, `upload_document_id (fk upload_documents)`, `denoise_applied (bool)`, `deskew_angle_deg (float)`, `perspective_corrected (bool)`, `quality_score (float 0-1)`, `quality_gate_passed (bool)`, `created_at`

**`extracted_fields`**
`id`, `upload_id (fk)`, `field_name`, `field_value`, `confidence (float 0-1)`, `requires_review (bool, auto-true if confidence < threshold)`, `source (ocr | manual_override)`

**`digitized_signals`**
`id`, `upload_document_id (fk upload_documents)`, `lead_name`, `sampling_rate_hz`, `calibration_mv_per_pixel`, `calibration_ms_per_pixel`, `calibration_source (enum: ocr_extracted | measured_from_grid — per §7.2 point 3, printed speed/gain/filter values are OCR'd, never assumed)`, `signal_data_uri` (stored as compressed array, not inline), `digitization_model_version_id (fk model_versions)`, `signal_quality_snr`

**`tmt_stage_measurements`** *(NEW — one row per phase, parsed from the tmt_summary_table document type, per §7.5)*
`id`, `upload_id (fk uploads)`, `phase_name (same enum as upload_documents.phase_name, now includes recovery_6 — [EVIDENCE-2])`, `total_time`, `stage_time`, `speed_kmh (nullable — not applicable to non-exercise phases)`, `grade_pct (nullable)`, `heart_rate_bpm`, `bp_systolic`, `bp_diastolic`, `rpp_x100`, `st_level_lead_ii_mm`, `st_level_lead_v1_mm`, `st_level_lead_v5_mm`, `st_level_by_lead (jsonb, nullable — all-12-lead superset for vendors that report every lead, not just II/V1/V5 — [EVIDENCE-2])`, `mets (nullable)`, `pvc_count (nullable int — [EVIDENCE-2])`, `target_hr_pct (nullable float — [EVIDENCE-2])`, `field_confidence (float, per-row OCR confidence)`

**`tmt_median_captures`** *(NEW — one row per per-phase linked-median image, per §7.5)*
`id`, `upload_document_id (fk upload_documents)`, `phase_name`, `digitized_signal_ids (array, fk digitized_signals — one per lead digitized from this capture)`, `st_deviation_by_lead (jsonb — the amplitude figures printed under each lead)`, `linked_to_tmt_stage_measurement_id (fk tmt_stage_measurements, nullable — reconciles this image's phase against the summary table's row for the same phase)`

**`ecg_findings`** / **`ctmt_findings`**
`id`, `upload_id (fk)`, `finding_label`, `probability (float)`, `is_primary_flag (bool)`, `model_version_id (fk)`, `explainability_artifact_uri (nullable)`

**`draft_reports`**
`id`, `upload_id (fk)`, `narrative_text`, `retrieved_case_ids (array, fk validated_cases)`, `generation_model_version_id`, `status (enum: pending_review | approved | rejected | edited_and_approved)`, `clinician_edits (nullable jsonb diff)`

**`review_actions`** *(hard gate table — see §8.3)*
`id`, `draft_report_id (fk)`, `reviewer_id (fk users)`, `action (enum: approve | reject | edit_and_approve)`, `timestamp`, `comment`

**`validated_cases`** *(RAG retrieval corpus — only clinician-approved reports ever enter this table)*
`id`, `source_report_id (fk draft_reports, must have status=approved)`, `embedding (vector)`, `finding_labels (array)`, `added_at`

**`fhir_push_log`**
`id`, `draft_report_id (fk)`, `fhir_resource_type`, `fhir_resource_id`, `pushed_at`, `pushed_by (fk users)`, `response_status`

**`model_versions`**
`id`, `model_name`, `version_tag`, `artifact_hash`, `training_dataset_description`, `validation_report_uri`, `created_at`, `is_active`

**`users`**
`id`, `role (enum: clinician | admin | viewer | system)`, `hospital_reference_key (nullable, for clinician identity)`, `auth_provider_id`

**`audit_log`** *(immutable, append-only — enforced via DB trigger disallowing UPDATE/DELETE)*
`id`, `actor_id`, `action`, `resource_type`, `resource_id`, `timestamp`, `ip_address`, `details (jsonb)`

> **FK convention note (post-evidence-update):** `extracted_fields`, `ecg_findings`, and `preprocessing_results` now key off `upload_document_id` rather than `upload_id`, since a single upload can contain multiple typed sub-documents (§7.0/§5.1's `upload_documents` table). `ctmt_findings` and `draft_reports` key off `upload_id` directly, since a CTMT finding/report is generated per patient visit by combining all of that visit's `tmt_stage_measurements` and `tmt_median_captures` rows together — not per individual page.

---

## 6. API SPECIFICATION

All endpoints versioned under `/api/v1/`. Full OpenAPI schema must be auto-generated by FastAPI and exported to `docs/api/openapi.json` as a deliverable.

### 6.1 Phase 1 endpoints
- `POST /uploads` — multipart upload (PDF/image/photo, one or more pages/files as a single patient-visit bundle) → returns `upload_id`, enqueues the pipeline starting with document triage (§7.0)
- `GET /uploads/{id}` — status + all pipeline results so far
- `GET /uploads/{id}/documents` — lists every `upload_documents` row for this upload with its classified `document_type`, `phase_name` (if applicable), and status — lets the review UI show "3 of 4 pages accepted, 1 rejected (out of scope: X-ray)"
- `GET /uploads/{id}/tmt-stage-measurements` — the parsed phase-by-phase TMT table (CTMT uploads only, §7.5)
- `GET /uploads/{id}/preprocessing`
- `GET /uploads/{id}/extracted-fields`
- `GET /uploads/{id}/digitized-signal` — returns calibrated waveform data
- `GET /uploads/{id}/findings` — ECG or CTMT findings with probabilities
- `GET /uploads/{id}/explainability` — heatmap/attribution artifact
- `GET /review-queue` — list of uploads in `pending_review`, filterable/paginated, role-gated to `clinician`
- `POST /draft-reports/{id}/review` — body: `{action: approve|reject|edit_and_approve, edited_text?, comment?}` — **writes to `review_actions`, hard-gated (§8.3)**
- `GET /dashboard/metrics` — throughput, turnaround time, confidence distributions
- `GET/POST /users`, `/auth/login`, `/auth/refresh` — auth & RBAC admin
- `GET /audit-log` — admin/compliance only, paginated, filterable

### 6.2 Final Phase additions
- `POST /draft-reports/generate` — triggers RAG-grounded narrative generation for a given upload (internally called by pipeline, exposed for re-generation)
- `POST /fhir/push/{draft_report_id}` — pushes approved report to hospital FHIR endpoint (only callable if `status=approved`; returns 409 otherwise)
- `GET /fhir/config` / `POST /fhir/config` — admin endpoint to configure hospital FHIR base URL, OAuth client credentials (stored via secrets manager, never plaintext in DB)
- `POST /validation/retrospective-run` — kicks off a retrospective validation batch job against a labeled hold-out set, produces the metrics report (§15.4)
- `GET /validation/reports/{run_id}` — per-finding-class sensitivity/specificity/PPV/NPV/AUROC with CIs
- `GET /pilot/metrics?phase=0|1|2|3` — dashboard data mapped to the client brief's Pilot 0–3 structure (§9 of the original project definition)
- `POST /model-versions` / `GET /model-versions` — model registry admin endpoints

---

## 7. ML/AI PIPELINE — FULL TECHNICAL DETAIL

> **Evidence update (real-world sample reviewed):** A real, India-lab-issued diagnostic bundle for a routine cardiac checkup was reviewed during design (redacted before any reuse — see the hard constraint added in §20). It confirmed and changed several assumptions below; each change is flagged inline as `[EVIDENCE]`. The bundle contained, as **four separate physical printouts photographed together**: (a) a chest X-ray report — out of scope, (b) a single resting 12-lead ECG rhythm strip with a **handwritten** clinical impression, (c) a one-page **tabular** TMT summary report (phase-by-phase HR/BP/RPP/ST-level/METS), and (d) **eleven separate 12-lead "linked median" capture printouts** — one per exercise phase (pretest supine, pretest standing, hyperventilation, stages 1–4, peak exercise, and four recovery timepoints) — each showing per-lead amplitude measurements, not just a rhythm strip. This is a materially richer CTMT artifact than the single-page assumption the brief's §7.2/§8.2 implied, and the build below is updated accordingly.

> **Evidence update 2 (four further real bundles, multi-vendor):** Four additional real diagnostic bundles from four different labs/machine vendors were structurally reviewed during implementation (same handling as above — never stored verbatim, no identifiers retained, redrawn fixtures only, see §20 item 9). Findings, flagged inline as `[EVIDENCE-2]`:
> - **Vendor diversity is real, not hypothetical.** Four bundles showed four distinct median-capture page layouts (RMS/software with `Trgt HR:x% of 170`/`BLC`/`Notch` fields; Schiller CS-20 with `Iso=R-60ms`/`J=R+60ms`/`Post J`; Schiller Spandan with a top-of-page `ST Level`/`ST Slope` grid; a fourth with a `Combined Medians` filled/hollow-square ST-deviation bar chart). The document-triage classifier (§7.0) must be built and tested against multiple vendor keyword sets from the start, not tuned to one lab's template.
> - **The TMT summary table has a PVC (premature ventricular contraction) count column** not previously captured in the schema.
> - **A per-phase target-HR percentage is printed on median-capture pages** (e.g. `Trgt HR:74% of 170`) — also not previously captured.
> - **ST-level is sometimes reported for all 12 leads**, not just II/V1/V5 — one vendor prints a separate full-page ST summary (mm and mV/Sec) plus a further page in µVs, decoupled from the main phase table.
> - **Recovery-phase count and labeling vary by vendor.** Observed 3 to 6 recovery captures across four bundles; some vendors label them by ordinal (`Recovery(1)`, `Recovery(2)`) and others by elapsed time (`Recovery(5:12)`, `Recovery : (00:03)`) with **no ordinal at all**. Conflating these is a real misassignment risk — an elapsed-time label must never be read as an ordinal index. `PhaseName` gains `recovery_6`; phase-name detection in the triage classifier now uses punctuation-tolerant regex for STAGE/RECOVERY ordinals with an explicit negative-lookahead so `Recovery(1:00)` is correctly left unresolved (§7.0 point 4) rather than misread as `recovery_1`.
> - **One vendor explicitly labels the resting ECG "Pre Test ECG"** rather than any ECG/EKG keyword — added to the triage keyword set.
> Schema changes made: `tmt_stage_measurements` gains `pvc_count`, `target_hr_pct`, `st_level_by_lead` (JSONB superset for the all-12-lead case); `PhaseName` gains `recovery_6` (Alembic migration `0003_evidence2_ctmt_fields`).

### 7.0 Document Triage & Type Classification (NEW — precedes 7.1)
Real diagnostic bundles are **not** guaranteed to contain only in-scope documents `[EVIDENCE]` — a patient's photographed bundle may include an X-ray report, a blood-panel, or other unrelated pages alongside the ECG/CTMT pages. Before any other processing:
1. Run a lightweight document-type classifier (a small CNN or even a rule-based header/layout heuristic is sufficient for Phase 1) on every uploaded page/image, classifying it into: `ecg_rhythm_strip`, `tmt_summary_table`, `tmt_stage_median_capture`, or `out_of_scope`.
2. `out_of_scope` pages are **rejected individually with a specific reason** ("this appears to be an X-ray/other report, not an ECG or CTMT report") — this is a direct extension of requirement F2, not a new requirement, but it must now be implemented as a real classification step, not just a blur/darkness quality check.
3. A single upload **may decompose into multiple typed sub-documents** (e.g., one upload containing an X-ray page + an ECG page must yield one accepted `ecg_rhythm_strip` record and one rejected `out_of_scope` record) — the `uploads` table schema below (§5) is updated to support this one-to-many relationship.
4. `tmt_stage_median_capture` pages are additionally tagged with a `phase_name` (see §7.5) either from OCR'd header text or, if illegible, flagged for manual clinician tagging in the review UI — never silently misassigned to the wrong exercise phase.

### 7.1 Preprocessing (F1, F2)
1. Accept PDF (render each page to image), JPEG/PNG.
2. Run: grayscale conversion → denoise (non-local-means or median filter) → deskew (Hough-line-based angle detection + rotation) → perspective correction (if a phone photo — detect the document quadrilateral, apply homography). `[EVIDENCE]` the real sample's ECG strip was a phone photo of a printed strip taped to a page, at a slight angle, with visible paper-edge and shadow artifacts — perspective correction and shadow-normalization are not edge cases, they are the expected common case.
3. Compute a **quality score** (blur metric via Laplacian variance + brightness histogram check + document-detection confidence). If below threshold → set `quality_gate_passed=false`, `status=rejected`, and return a **specific reason** (too blurry / too dark / wrong document type) — never a generic failure (F2).

### 7.2 OCR / Field Extraction (F3)
1. Detect the header/metadata region (top of page, structured layout) separately from the waveform region.
2. Run Tesseract on the header region; for low-confidence tokens, re-run through the TrOCR fallback.
3. Parse into structured fields: heart rate, PR/QRS/QT intervals, axes, blood pressure (CTMT), machine-interpretation text, **and the printed calibration metadata** (paper speed in mm/s, gain in mm/mV, filter bandwidth in Hz — e.g. "25 mm/s 10 mm/mV ~0.5–40Hz") `[EVIDENCE]` this exact string is printed directly on the real ECG strip and must be OCR'd and fed into the digitization calibration step (§7.3), never assumed as a fixed constant, since different clinics/machines print different values.
4. **Handwriting OCR is a mandatory path, not a fallback.** `[EVIDENCE]` the real ECG strip's clinical impression ("ECG WITHIN NORMAL LIMITS") was **handwritten** directly on the printout by the reporting doctor, not machine-printed — this is standard practice at many Indian diagnostic centers. The TrOCR fallback (§7.2.2 originally) must therefore be trained/fine-tuned specifically for short handwritten clinical phrases, and any handwritten-derived field must be flagged with a distinctly lower default confidence than printed text, per §7.2 point 5.
5. **Every extracted field gets its own confidence score.** Fields below threshold are flagged `requires_review=true` and surfaced distinctly in the review UI — never silently presented as high-confidence (brief §6.5).

### 7.3 ECG Digitization (F4)
1. Detect the printed grid using Hough-transform line detection (both fine mm-lines and bold cm-lines).
2. Use the detected grid spacing to derive `calibration_mv_per_pixel` and `calibration_ms_per_pixel` — **never assume a fixed calibration**; it must be measured from the actual image, per brief F4.
3. Segment each of the 12 lead traces (U-Net or classical color/contour separation, depending on single-color vs multi-color trace printouts).
4. Convert pixel-space trace to a calibrated digital signal per lead; resample to a standard rate (e.g., 500 Hz) for downstream model compatibility.
5. Compute signal-to-noise ratio (SNR) as a **digitization quality metric**, stored alongside the signal — this becomes an input to whether the downstream classification result should be flagged for extra scrutiny.

### 7.4 ECG Multi-Label Classification (F5)
- Architecture: ResNet-18 feature extractor → multiscale attention block → Transformer encoder → multi-label sigmoid output head.
- Trained initially on **PTB-XL** (public), fine-tunable later on hospital data (Final Phase).
- Label taxonomy must be **configurable**, not hard-coded — brief explicitly states the label set is finalized against the hospital's own diagnostic taxonomy, not assumed a priori. Build a label-mapping config file, not a hard-coded class list.
- Output: per-label probability + a designated "primary flagged finding" for explainability purposes (F9).

### 7.5 CTMT Classification (F6) — Real Bundle Structure and the Synthetic Data Strategy

**`[EVIDENCE]` The CTMT artifact is a multi-document bundle, not a single page.** A real CTMT test produces two structurally distinct document types that must both be modeled:
1. **The TMT summary table** — one page, phase-by-phase rows (Supine, Standing, Hypervent, Stage 1–4, Peak-Exercise, Recovery ×4–5) with columns: Total Time, Stage Time, Speed (km/hr), Grade (%), Heart Rate (bpm), Blood Pressure (mmHg), RPP (×100), ST-Level in mm for leads II/V1/V5, and METS — plus a free-text Results block (exercise duration, max heart rate, max BP, reason for termination, BP response, arrhythmia, HR response, and an Impressions line, e.g. "Negative for Provocable myocardial ischemia"). This is a **clean, printed, tabular OCR target** — high-value, high-confidence extraction is achievable here.
2. **Per-stage "linked median" 12-lead captures** — one separate printout **per exercise phase** (i.e., ~11 images for a typical Bruce-protocol test), each showing a 12-lead median-complex waveform grid plus per-lead amplitude figures (two numeric rows per lead) and an ST-deviation bar chart. Each capture also headers its own phase name, heart rate, BP, and timing — this is functionally a **second, phase-specific digitization target**, using the same grid-calibration approach as §7.3, applied 11 times per test.

**Updated Phase 1 approach — two coordinated models:**
- **`TMTTableExtractor`**: OCR/table-parsing model producing one `tmt_stage_measurements` row per phase (see updated schema, §5.1) directly from the summary table — a structured-table-extraction problem, not a computer-vision digitization problem.
- **`CTMTClassifier`**: the ischemia/chronotropic/arrhythmia classifier described below, which now consumes **both** the summary-table features **and**, where available, the digitized per-phase median-complex waveforms as additional input features (ST-segment deviation trajectory across phases is clinically the single most important CTMT signal, and the real sample shows it is directly measurable per phase without needing full waveform digitization if the summary table's ST-Level columns are reliably OCR'd).
- **Reality check (from literature review, Gap 2):** no public CTMT dataset of adequate size exists. Do not pretend otherwise.
- **Synthetic CTMT data generator** (`ml/synthetic_ctmt/`), updated to emit **both** document types realistically:
  - Programmatically composes P/QRS/T-wave feature vectors and a full phase-by-phase table (Total Time, Stage Time, Speed, Grade, HR, BP, RPP, ST-Level per lead, METS) matching the real schema above, based on published physiological ranges and the feature engineering described in Lit. Review [11].
  - Optionally renders synthetic per-phase median-complex images (reusing the ECG-Image-Kit-style distortion approach from §7.3/Lit. Review [6]) so the digitization pipeline can be exercised end-to-end on CTMT data too, not just the table extractor.
  - Labels synthetic cases according to documented clinical criteria (e.g., Duke Treadmill Score components, ST-depression thresholds) so the "ground truth" is clinically defensible, not arbitrary.
  - Is clearly and permanently labeled in the UI/reports as **synthetic/demonstration data**, never presented as if it were real validation.
- **Model:** classical ML ensemble (gradient boosting + logistic regression) on the engineered features — matches the literature's own finding that classical ML is more appropriate than deep learning at current CTMT sample sizes.
- **Final Phase:** the exact same interface (`CTMTClassifier.predict(features) -> findings`) must accept real hospital CTMT data through the hospital-data-adapter (§1.4) without changing calling code — swap the model artifact, not the pipeline.

### 7.6 Explainability (F9) — see §12 for full detail.

### 7.7 RAG-Grounded Report Generation (F7, F8) — see §13 for full detail.

---

## 8. CLINICAL SAFETY WORKFLOW

### 8.1 Upload status state machine
```
uploaded → preprocessing → (rejected | preprocessed)
preprocessed → ocr_in_progress → ocr_done
ocr_done → digitizing → digitized
digitized → classifying → classified
classified → generating_report → pending_review
pending_review → approved | rejected | edited_and_approved
approved | edited_and_approved → pushed_to_emr
```
Any stage may transition to `failed` with a logged reason; failed jobs are retryable from that stage, not from scratch.

### 8.2 Confidence-driven mandatory review
Any of the following forces `requires_manual_review=true` on the draft report, which the UI must visually distinguish from a normal pending review:
- Any extracted field confidence < configurable threshold (default 0.85)
- Digitization SNR < configurable threshold
- Any classification probability inside an "uncertain band" (e.g., 0.4–0.6) rather than clearly positive/negative
- CTMT findings when the underlying model is still the synthetic-data-trained version (Phase 1) — always flagged, never presented as clinically validated

### 8.3 The Hard Gate (non-negotiable, brief §6.5)
- The `POST /draft-reports/{id}/review` endpoint is the **only** code path permitted to set a `draft_reports.status` to `approved` or `edited_and_approved`.
- The `POST /fhir/push/{id}` endpoint must **reject** (HTTP 409) any request where `status` is not `approved`/`edited_and_approved`, **at the database-query level** (i.e., the push query itself filters on status, it does not trust an in-memory flag).
- Every approval and every FHIR push writes an `audit_log` row **in the same transaction** — if the audit write fails, the approval/push must roll back.
- Write an automated test that attempts to push an unapproved report directly via a crafted request and asserts it is rejected. This test is part of the Definition of Done for the review module (§21).

---

## 9. SECURITY, PRIVACY & COMPLIANCE (DPDP Act 2023)

1. **Data minimization:** only `hospital_reference_key` (opaque) is stored — never name/DOB/contact info. Document this explicitly in `docs/security-data-flow.md`.
2. **Encryption:** TLS 1.2+ in transit; AES-256 at rest for DB and object storage.
3. **AuthN/AuthZ:** OAuth2/JWT; RBAC enforced at the API-router-dependency level in FastAPI (a `require_role("clinician")` dependency on every clinically sensitive route), not just in the frontend.
4. **Least privilege:** DB roles scoped per service (the ingestion worker's DB user cannot, for example, write to `audit_log` directly — only via the audit service).
5. **Secrets:** never in source control, `.env` files are `.gitignore`d and only used for local dev with dummy values; production uses Vault/KMS-injected secrets.
6. **Audit trail:** append-only `audit_log` table (DB trigger blocks UPDATE/DELETE), covering every read and write to clinical data, retained per the hospital's records-retention policy (configurable).
7. **India hosting:** Final Phase Helm charts must default to an India cloud region and document how to pin storage/compute to that region.
8. **SaMD-readiness (forward-looking, not required to be complete in this build):** model versioning, locked artifacts, and full prediction-to-model-version traceability must exist from day one, per brief §7.3, so that a future CDSCO submission is not blocked by missing engineering history.

---

## 10. FHIR / EMR INTEGRATION SPECIFICATION (Final Phase)

### 10.1 Resources produced per approved report
- `DiagnosticReport` — top-level report resource, status `final`, `conclusion` = approved narrative text
- `Observation` (one per finding) — `code` mapped from the internal finding-label taxonomy to LOINC/SNOMED-CT where a mapping exists (document any unmapped labels explicitly — do not fabricate codes)
- `Provenance` — links the `DiagnosticReport` to: the AI model version(s) used, the reviewing clinician, and the approval timestamp — this is the FHIR-native realization of the audit/traceability requirement

### 10.2 Integration approach
- Build against a **local HAPI FHIR test server** in dev/staging first; integration tests run against this before any real endpoint is touched.
- SMART-on-FHIR OAuth2 client-credentials flow; endpoint/credentials configurable per hospital via the admin API (§6.2), stored via secrets manager.
- Produce `docs/fhir-implementation-guide.md` documenting every resource mapping — this is explicitly listed as a required deliverable in the original client brief (§11.2).

---

## 11. FRONTEND APPLICATION SPECIFICATION

### 11.1 Required pages
1. **Upload page** — drag-drop PDF/image/photo, shows real-time pipeline progress (websocket or polling)
2. **Review queue** — list of `pending_review` items, sortable by upload time / confidence / report type, with a clear visual flag for `requires_manual_review=true` items
3. **Report review & approve page** — side-by-side: original image, digitized waveform (`<EcgTraceViewer>`), extracted fields with per-field confidence badges, AI findings list, explainability heatmap overlay, editable narrative text box, Approve / Edit-and-Approve / Reject actions
4. **Dashboard** — throughput, average turnaround time, confidence distributions, pilot-phase metrics (Final Phase)
5. **Admin page** — user/role management, FHIR endpoint config, model version registry view
6. **Audit log viewer** — searchable/filterable, admin/compliance-only

### 11.2 Key components
- `<EcgTraceViewer>` — custom canvas renderer, must render the standard clinical grid (1mm/5mm lines) and correctly scale to the calibration values from `digitized_signals`, not a generic line chart
- `<HeatmapOverlay>` — overlays Grad-CAM attribution onto the original image or trace
- `<ConfidenceBadge>` — color-coded (green/amber/red) per confidence thresholds, used consistently across OCR fields and findings
- `<RoleGate>` — wrapper component hiding/disabling actions not permitted for the current user's role

---

## 12. EXPLAINABILITY (XAI) REQUIREMENTS

- Every **primary flagged finding** must have an associated Grad-CAM (or Integrated Gradients) heatmap over the region of the signal/image that drove the prediction (F9).
- For the CTMT classical-ML model, use SHAP values presented as a **feature-importance bar** rather than a heatmap (matches model type).
- Per the literature review's Gap 4 finding, **do not stop at generating explanations — evaluate them.** Build a lightweight internal evaluation harness (`ml/evaluation/xai_eval.py`) that checks explanation outputs against literature-documented diagnostic criteria (e.g., does the AFib heatmap concentrate on RR-interval-irregular regions) as an automated sanity check, not a full clinical study.

---

## 13. RAG-GROUNDED REPORT GENERATION SPECIFICATION

### 13.1 Retrieval
- Only reports with `status IN (approved, edited_and_approved)` are ever inserted into `validated_cases` — never a raw AI draft (brief F7: "Only clinician-approved prior cases are eligible as retrieval context").
- Embed the case's structured findings + narrative using a clinical sentence-transformer model; store in `pgvector`.
- At generation time, embed the current case's findings, retrieve top-k similar `validated_cases` by cosine similarity, filtered to the same `report_type` (ECG vs CTMT).

### 13.2 Generation
- **Pluggable LLM interface** — define an abstract `ReportGenerator` with a single method `generate(findings, retrieved_cases) -> draft_text`; implement at least one local/open-weight backend for offline dev and one HTTP-API backend (OpenAI-compatible) for production, selected via config, never hard-coded.
- **Grounding constraints:** the prompt template must instruct the model to (a) only state findings present in the structured `findings` list passed in, (b) explicitly reference retrieved case patterns rather than inventing clinical reasoning, and (c) flag uncertainty rather than asserting confidently when finding-probabilities are in the "uncertain band" (§8.2).
- **Never auto-finalize.** Every generated draft enters `pending_review` — this is enforced by the state machine (§8.1), not by convention.
- **Hallucination guardrail:** after generation, run a lightweight consistency check comparing entities mentioned in the generated text against the structured findings list; flag (don't silently fix) any mismatch for the reviewing clinician.

---

## 14. NON-FUNCTIONAL REQUIREMENTS

| Category | Phase 1 target | Final Phase target |
|---|---|---|
| Upload → draft-ready turnaround | Measured and reported, no fixed target yet (matches brief §6.4 — not assumed up front) | Target agreed jointly after Pilot 1 data; instrumented via Prometheus |
| Availability | Best-effort, single-instance dev deployment | 99.5% target, documented maintenance windows, multi-replica Kubernetes deployment |
| Concurrency | Handle at least 10 concurrent uploads without queue collapse (load-test with Locust) | Horizontally scalable Celery workers, autoscaling policy documented |
| Observability | Structured logs + basic Prometheus metrics | Full Grafana dashboards + OpenTelemetry tracing + alerting rules |

---

## 15. TESTING & VALIDATION STRATEGY

1. **Unit tests** — every service function, every Pydantic schema edge case, every state-machine transition (including illegal transitions, which must raise).
2. **Integration tests** — full pipeline run against a small fixture set of real (public, de-identified) PTB-XL samples rendered to synthetic images via ECG-Image-Kit-style distortion, asserting the pipeline produces a `pending_review` draft end-to-end.
2a. **Real-format fixture set (NEW, `[EVIDENCE]`-derived)** — build a small, hand-curated set of **fully de-identified, redrawn** fixtures that mimic the exact real-world layout patterns observed in a genuine Indian-diagnostic-lab bundle: (i) a phone-photographed rhythm strip with a handwritten impression line, (ii) a printed TMT phase-by-phase summary table with the exact column set in §7.5, and (iii) a set of per-phase linked-median captures. **Never use the real uploaded sample itself or any of its identifiers (patient name, ID, lab name, doctor name) anywhere in the codebase, fixtures, or documentation** — redraw the layout/structure with placeholder data (e.g., `Patient Name: TEST PATIENT 001`) before it becomes a fixture. This fixture set is what actually exercises the document-triage (§7.0) and handwriting-OCR (§7.2) code paths realistically — PTB-XL-derived synthetic images alone do not, since PTB-XL has no handwritten annotations and no multi-document bundle structure.
3. **Security tests** — attempt unauthorized role access on every clinically sensitive endpoint; attempt to push an unapproved report to FHIR (§8.3); attempt SQL injection / auth bypass via automated scanning (e.g., `bandit`, `safety`, OWASP ZAP baseline scan in CI).
4. **Model validation harness (`ml/evaluation/`)** — implements exactly the methodology from brief §7.3:
   - **Retrospective validation:** run the trained model against a held-out labeled test split; report **per-finding-class sensitivity, specificity, PPV, NPV, AUROC with 95% confidence intervals** — not an aggregate accuracy number.
   - **Prospective shadow-mode simulation (Phase 1 stand-in):** since no real hospital workflow exists yet, simulate shadow-mode by running the pipeline against a held-out PTB-XL/synthetic-CTMT stream and comparing to "independent" ground truth, documenting this explicitly as a **simulated** prospective run, not a real one — do not overstate what Phase 1 can actually prove.
   - Output format: a versioned `docs/model-validation-reports/{model_version}.md` report, auto-generated by the harness — this becomes the "Model validation report" deliverable required by the original brief (§11.4).
5. **Frontend tests** — Vitest/RTL for every page and the `<EcgTraceViewer>`/`<HeatmapOverlay>` components specifically (visual regression is acceptable via snapshot testing).

---

## 16. PHASE 1 — DETAILED SCOPE, DELIVERABLES & ACCEPTANCE CRITERIA

### 16.1 In scope for Phase 1
- Full backend skeleton per §4, deployed via docker-compose
- Upload → preprocessing → OCR → digitization → classification (ECG **and** CTMT, CTMT on synthetic data) → explainability → **rule-based/template report draft** (full LLM-RAG generation is Final Phase — Phase 1 may use a simpler templated narrative assembled from structured findings, clearly labeled as such)
- Review queue + approve/reject workflow (§8.3 hard gate must be implemented and tested in Phase 1, not deferred)
- Full RBAC + audit log
- No real FHIR/EMR integration yet — a **stub** `fhir/` module with the resource-mapping logic unit-tested against a local HAPI FHIR server, but no live hospital connection
- Frontend: Upload, Review Queue, Report Review & Approve, Admin, Audit Log pages — fully functional against the Phase 1 backend
- Model training scripts for the ECG classifier (on PTB-XL) and CTMT classifier (on synthetic data), with MLflow tracking
- Retrospective validation harness producing a real metrics report against the PTB-XL held-out split

### 16.2 Explicitly out of scope for Phase 1
- Real hospital data of any kind
- Real FHIR/EMR push
- LLM-based RAG report generation (templated draft only)
- Kubernetes/production deployment
- CDSCO/regulatory submission artifacts beyond the model-versioning scaffolding

### 16.3 Phase 1 acceptance criteria (all must be true)
- [ ] A PDF or photo of a PTB-XL-derived synthetic ECG image can be uploaded and reaches `pending_review` with populated findings, explainability heatmap, and a templated draft report, entirely through the automated pipeline.
- [ ] A synthetic CTMT case — including a synthetic multi-phase summary table AND at least one synthetic per-phase median capture image — produces classified findings clearly labeled as synthetic-data-trained.
- [ ] A bundled upload containing a mix of document types (e.g., a redrawn-placeholder ECG page + a redrawn-placeholder out-of-scope page, per the real-format fixture set in §15 item 2a) results in the ECG page reaching `pending_review` and the out-of-scope page being individually rejected with a specific reason, visible via `GET /uploads/{id}/documents` (tested, §7.0).
- [ ] The handwriting-OCR path correctly extracts a short handwritten clinical-impression phrase from a real-format fixture at a distinctly lower confidence score than a printed field on the same page (tested, §7.2).
- [ ] A clinician-role user can approve/reject/edit a draft; a non-clinician role is blocked (tested).
- [ ] Attempting to bypass the approval gate (direct API call) fails with 409 and is logged (tested, §8.3).
- [ ] Retrospective validation report exists for the ECG classifier with per-class sensitivity/specificity/AUROC + CIs.
- [ ] `docker-compose up` brings up the entire stack from a clean clone with a documented `README.md` quick-start.
- [ ] OpenAPI schema exports cleanly; Swagger UI is browsable.
- [ ] Backend test coverage ≥ 80% on non-ML code; all security tests (§15.3) pass.

---

## 17. FINAL PHASE — DETAILED SCOPE, DELIVERABLES & ACCEPTANCE CRITERIA

### 17.1 In scope
- Real FHIR integration against a HAPI test server (and pluggable for a real hospital endpoint later) — full `Provenance`/`DiagnosticReport`/`Observation` push, gated correctly (§8.3, §10)
- LLM-based RAG report generation replacing the Phase 1 template, with the pluggable-provider interface (§13.2) and hallucination guardrail
- Hospital-data-adapter interface implemented and documented (even if exercised only with a mocked "hospital-shaped" dataset, since real data isn't available) — must demonstrate that swapping in real data requires no pipeline code changes, only data-loader configuration
- Kubernetes/Helm production deployment, India-region default, with documented DR/backup strategy
- Full observability stack (Grafana dashboards, alerting)
- Pilot-metrics dashboard mapped to the client brief's Pilot 0–3 structure
- Prospective "shadow-mode" simulation harness, clearly distinguished from Phase 1's simpler retrospective-only harness
- Security hardening pass: dependency scanning, secrets audit, penetration-test-style checklist run against OWASP Top 10

### 17.2 Final Phase acceptance criteria (all must be true)
- [ ] An approved report produces a valid FHIR `DiagnosticReport` + `Observation` + `Provenance` bundle, verified by posting to and reading back from the HAPI test server.
- [ ] The RAG report generator produces narratives grounded only in retrieved, clinician-approved cases and structured findings; the hallucination guardrail flags at least one deliberately injected inconsistency in a test case.
- [ ] Helm chart deploys the full stack to a Kubernetes cluster (local `kind`/`minikube` acceptable for demo) with all services healthy.
- [ ] Grafana dashboard shows live pipeline metrics during a demo run.
- [ ] `docs/security-data-flow.md` and `docs/fhir-implementation-guide.md` are complete deliverables, matching brief §11.2–§11.3.
- [ ] A full model-validation report (retrospective + simulated-prospective) exists per finding class with CIs, matching brief §7.3/§10 format exactly.
- [ ] Demonstrated (via automated test + a short demo script) that the hard approval gate cannot be bypassed anywhere in the Final Phase codebase.

---

## 18. DEVOPS, CI/CD & DEPLOYMENT

- GitHub Actions pipeline: lint (`ruff`, `mypy`, `eslint`) → unit tests → integration tests → security scan (`bandit`, `npm audit`) → build Docker images → (Final Phase) deploy to staging Kubernetes namespace on merge to `main`.
- Every image tagged with git SHA; no `:latest` in any deployment manifest.
- Alembic migrations run automatically as a pre-deploy job, never manually against production.

---

## 19. CODING STANDARDS & ENGINEERING CONVENTIONS

- Python: `ruff` + `black` formatting, `mypy` strict mode on `app/` (not required on `ml/training` scripts), full type hints, Google-style docstrings on every public function.
- TypeScript: `eslint` + `prettier`, strict mode, no `any` without a `// justified:` comment.
- Commit convention: Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Every module (`app/services/*.py`, `app/ml/*`) gets a module-level docstring explaining its role in the pipeline and which brief requirement (Fx) it satisfies — this traceability matters for your academic evaluation as much as for engineering hygiene.
- README per top-level directory (`backend/`, `frontend/`, `ml/`, `infra/`) explaining what it contains and how to run it standalone.

---

## 20. HARD CONSTRAINTS — THE AI AGENT MUST NEVER DO THE FOLLOWING

1. Never write an AI-generated finding to the `pushed_to_emr` state without a logged, transactional clinician approval (§8.3).
2. Never store direct patient identifiers (name, DOB, contact info) anywhere in this system's database — only the opaque `hospital_reference_key`.
3. Never log PHI-adjacent content (raw extracted field values, narrative text) in plaintext application logs — log references (IDs), not content.
4. Never hard-code secrets, API keys, or credentials in source code or Docker images.
5. Never present synthetic-CTMT-trained model output as clinically validated — the UI and generated reports must carry a persistent, visible "synthetic/demonstration data" label until real hospital-trained weights replace it.
6. Never claim a fixed diagnostic-performance number in documentation before an actual validation run has produced it — pull metrics from the validation harness output, don't invent plausible-sounding numbers.
7. Never bypass the state machine (§8.1) — no service should directly set a terminal status without passing through its required predecessor states.
8. Never commit real patient data of any kind to this repository, at any point, even for a demo — use only PTB-XL/CPSC2018/synthetic data as specified.
9. **(NEW)** If a real patient report (from a client, a personal sample, or any other source) is ever shared with the development team for reference — as happened during design of §7.0/§7.5 above — it must be (a) used only to observe layout/schema/format, never stored verbatim in any repo, fixture, prompt log, training set, or document, (b) redrawn with placeholder data before becoming a fixture (§15, item 2a), and (c) deleted from any scratch/working location once its structural information has been captured in this specification. The specification may describe *what a real document contains structurally* (as §7.0/§7.5 do) without retaining *whose* data it was or the identifying values themselves.

---

## 21. DEFINITION OF DONE (Per Module & Per Phase)

A module is "done" only when: (a) it satisfies its listed brief requirement(s), (b) it has passing unit + integration tests, (c) it has a docstring/README explaining itself, (d) it appears correctly in the OpenAPI schema (if API-facing) or Storybook/UI (if frontend-facing), and (e) any security-relevant path (auth, approval gate, FHIR push) has an explicit negative test proving it *cannot* be bypassed.

A **phase** is "done" only when every checkbox in its acceptance-criteria section (§16.3, §17.2) is checked and demonstrable live, not just theoretically implemented.

---

## 22. SUGGESTED TIMELINE (Academic Semester Mapping)

| Weeks | Focus |
|---|---|
| 1–2 | Repo scaffolding, DB schema, docker-compose skeleton, CI pipeline |
| 3–5 | Preprocessing + OCR + digitization pipeline (ECG) |
| 6–7 | ECG classifier training (PTB-XL) + explainability integration |
| 8 | Synthetic CTMT data generator + CTMT classifier |
| 9 | Review workflow, RBAC, audit log, hard-gate implementation + tests |
| 10 | Templated report generation, Phase 1 frontend complete, retrospective validation harness |
| 11 | **Phase 1 demo / mid-semester evaluation checkpoint** |
| 12 | FHIR integration against HAPI test server |
| 13 | RAG report generation (LLM + retrieval + guardrails) |
| 14 | Kubernetes/Helm deployment, observability stack |
| 15 | Security hardening pass, full validation report, documentation polish |
| 16 | **Final Phase demo, submission, viva preparation** |

---

## 23. FINAL SUBMISSION / DELIVERABLES CHECKLIST

- [ ] Full source code (backend, frontend, ml, infra) in a Git repository with clean commit history
- [ ] `README.md` with one-command local setup instructions
- [ ] OpenAPI/Swagger export + FHIR implementation guide
- [ ] Security & data-flow documentation
- [ ] Model validation report(s), per model version
- [ ] Architecture diagram (exported image, not just this document's text version)
- [ ] Demo video (upload → review → approve → FHIR push, end-to-end)
- [ ] This build prompt + the literature review document, both included as academic supporting material tying implementation back to the identified research gaps

---

## 24. OPEN QUESTIONS PROTOCOL

If, while building, the agent encounters a genuine ambiguity not resolved by §1.4 or elsewhere in this document — especially anything touching the approval gate, data storage of identifiers, or security boundaries — it must **stop and ask**, stating: (a) the specific decision needed, (b) the options considered, and (c) which option it recommends and why. Do not silently choose the most convenient option for anything in this category.

---

## 25. GLOSSARY OF DOMAIN & TECHNICAL TERMS

For an AI agent or reviewer unfamiliar with the medical/regulatory domain. Every term used elsewhere in this document is defined here — do not infer meaning from context alone.

| Term | Definition |
|---|---|
| **ECG (Electrocardiogram)** | A recording of the heart's electrical activity, typically captured as 12 "leads" (I, II, III, aVR, aVL, aVF, V1–V6), each showing the same heartbeat from a different electrical angle. Printed/displayed on graph paper with a standard grid (1mm/5mm lines). |
| **CTMT (Cardiac Treadmill Test)** | Also called TMT or exercise stress test. The patient walks/runs on a treadmill at increasing speed/incline (a "protocol," e.g. Bruce protocol) while ECG, heart rate, and blood pressure are recorded continuously, to detect exercise-induced heart problems (mainly ischemia) not visible at rest. |
| **Bruce protocol** | The most common standardized CTMT protocol: fixed stages (Stage 1–4+) each increasing treadmill speed and incline (grade %) every ~3 minutes. |
| **Ischemia** | Reduced blood flow to heart muscle, often revealed during a CTMT by ST-segment changes on the ECG under exercise stress. |
| **ST-segment / ST-level** | A specific portion of the ECG waveform between two landmark points (S and T waves); its deviation (up or down, in mm) from baseline is a key indicator clinicians use to detect ischemia — this is why the TMT summary table reports ST-level per lead per exercise phase. |
| **METS (Metabolic Equivalents)** | A measure of exercise workload/intensity achieved during the CTMT — higher METS generally indicates better cardiovascular fitness. |
| **RPP (Rate-Pressure Product)** | Heart rate × systolic blood pressure ÷ 100 — an indicator of cardiac workload, reported per phase in the TMT table. |
| **Chronotropic response** | How appropriately the heart rate rises in response to exercise — an abnormal (blunted) response can itself be a clinical finding. |
| **Duke Treadmill Score** | A validated clinical formula combining exercise duration, ST-deviation, and angina symptoms into a single risk score — referenced in §7.5 as the basis for labeling synthetic CTMT training data defensibly. |
| **Multi-label classification** | A prediction task where a single input (one ECG) can simultaneously belong to multiple output categories (e.g., both "sinus rhythm" and "left ventricular hypertrophy" at once) — as opposed to single-label classification, where only one category applies. |
| **OCR (Optical Character Recognition)** | Software that reads printed or handwritten text out of an image. This project needs both printed-text OCR (Tesseract) and handwriting OCR (TrOCR), per §7.2. |
| **Digitization (in this project's context)** | Converting a printed/photographed ECG waveform image back into a calibrated numeric time-series signal (millivolts over time) — not the same as OCR, which extracts text, not waveforms. |
| **SNR (Signal-to-Noise Ratio)** | A quality metric for a digitized signal — how much of it is genuine waveform versus noise/artifact from the scanning/photography process. |
| **Grad-CAM / SHAP** | Explainability (XAI) techniques. Grad-CAM produces a visual heatmap showing which part of an image/signal most influenced a deep-learning model's prediction. SHAP assigns a numeric importance value to each input feature for models like the classical CTMT classifier. |
| **RAG (Retrieval-Augmented Generation)** | An AI report-generation technique where the system first retrieves relevant, similar, previously-validated examples, then generates new text grounded in those examples — reduces hallucination compared to generating from scratch. |
| **LLM (Large Language Model)** | The AI model type used for the narrative report-generation step (§13) — e.g., GPT-style or Llama-style models. |
| **FHIR (Fast Healthcare Interoperability Resources)** | The international standard format hospitals' EMR systems use to exchange structured clinical data. `DiagnosticReport`, `Observation`, and `Provenance` are specific FHIR "resource types" this project must produce (§10). |
| **HL7** | The standards organization that publishes FHIR (among other healthcare data standards); "HL7 FHIR" is the common full name. |
| **EMR (Electronic Medical Record)** | The hospital's own patient-record system that this platform integrates with — this project never replaces the EMR, it only writes approved results into it. |
| **SMART on FHIR** | A specific OAuth2-based authentication/authorization standard for securely connecting third-party apps (like this platform) to a hospital's FHIR-based EMR. |
| **SaMD (Software as a Medical Device)** | A regulatory classification (used by India's CDSCO and other regulators like the US FDA) for standalone software that performs a medical function. This project is architected to be SaMD-submission-ready (model versioning, audit trails) without assuming that submission is complete (§7.3). |
| **CDSCO** | Central Drugs Standard Control Organisation — India's medical device/drug regulator, the body that would grant SaMD clearance if this platform is ever submitted for regulatory approval. |
| **DPDP Act 2023** | India's Digital Personal Data Protection Act — the primary data-privacy law this platform must comply with (data minimization, purpose limitation, India data residency where required). |
| **PHI (Protected Health Information)** | Any data that could identify a patient and relates to their health — name, ID, DOB, contact info, and (in context) their medical findings. This project's hard rule (§20) is to never store direct identifiers, only an opaque reference key. |
| **Sensitivity / Specificity / PPV / NPV / AUROC** | Standard diagnostic-performance metrics. Sensitivity = the model's ability to correctly flag true positive cases; specificity = its ability to correctly clear true negative cases; PPV/NPV = how trustworthy a positive/negative result actually is given the model's real-world hit rate; AUROC = an overall discrimination-quality score across all thresholds. The brief (§7.3) requires all of these per finding class, not one aggregate accuracy number. |
| **Retrospective / Prospective / Shadow-mode validation** | Three stages of the clinical-validation pathway (§7.3, §15.4). Retrospective = testing against already-diagnosed historical cases. Prospective shadow-mode = running live alongside real clinical workflow without influencing care, to compare blind. Live use = the system's output actually enters patient care, always still clinician-gated here. |
| **Model version / Model registry** | Every trained model artifact (a specific ECG classifier, a specific CTMT classifier, etc.) is given an immutable version identifier and logged (via MLflow, §2.2) so every prediction can be traced back to exactly which model produced it — required for audit and regulatory traceability. |
| **Hard gate (clinician-approval gate)** | The non-negotiable rule (§8.3) that no AI-generated finding can reach the hospital EMR without an explicit, logged clinician approval action — enforced at the database/query level, not just in application code. |

---

## 26. END-TO-END OPERATIONAL WALKTHROUGH (WORKED EXAMPLE)

This section exists so an AI coding agent (or a human reviewer) can validate its understanding of the whole system against one concrete, realistic scenario, rather than only reasoning about it in the abstract from the section-by-section spec above. **This scenario uses placeholder data only — never real patient information (see the hard constraint in §20, item 9).**

**Scenario:** A diagnostic center's technician photographs and uploads a patient's cardiac-checkup bundle in one batch: a chest X-ray report, a resting 12-lead ECG rhythm strip, a one-page TMT summary table, and eleven per-exercise-phase "linked median" waveform captures — 14 physical pages/photos submitted as a single upload.

1. **Upload received (§6.1, §7.0).** The upload is stored in Object Storage (Layer 6 of the Architecture Document), a row is created in `uploads` with a new `bundle_group_id`, and a processing job is enqueued to Redis/Celery. The technician sees a live progress indicator; nothing blocks their browser.

2. **Document triage (§7.0).** A worker classifies each of the 14 pages. The X-ray page is tagged `out_of_scope` and immediately rejected with the reason "this appears to be an X-ray/other report, not an ECG or CTMT report" — a row in `upload_documents` records this, but processing continues for the other 13 pages. The ECG page is tagged `ecg_rhythm_strip`. The table page is tagged `tmt_summary_table`. The eleven waveform captures are each tagged `tmt_stage_median_capture` with a `phase_name` (supine, standing, hypervent, stage_1..4, peak_exercise, recovery_1..5) read from each capture's own header text.

3. **Preprocessing (§7.1).** Each accepted page is denoised, deskewed, and perspective-corrected — the ECG page in particular, since it was a phone photo at a slight angle with visible paper-edge shadow. A quality score is computed per page; all pass the gate in this scenario (in a real run, a badly blurred page would be rejected here with a specific reason, per F2).

4. **OCR / field extraction (§7.2).** The ECG page's printed header fields (heart rate, calibration string "25 mm/s 10 mm/mV ~0.5–40Hz") are extracted via Tesseract at high confidence. Its handwritten clinical-impression line is extracted via the TrOCR handwriting path at a distinctly lower confidence score and flagged `requires_review=true`. The TMT summary table's rows are parsed into thirteen `tmt_stage_measurements` records (one per phase), each with HR, BP, RPP, ST-level per lead, and METS.

5. **Digitization (§7.3).** The ECG rhythm strip's twelve leads are segmented and converted to calibrated digital signals using the grid spacing detected in the image (cross-checked against the OCR'd "25mm/s 10mm/mV" string). Each of the eleven per-phase median captures is separately digitized the same way, producing per-phase, per-lead signals stored as `tmt_median_captures` rows linked back to their matching `tmt_stage_measurements` row via `phase_name`.

6. **Classification (§7.4, §7.5).** The digitized resting ECG is passed through the ECG multi-label classifier, producing findings (e.g., "sinus rhythm — normal") each with a probability and a `model_version_id`. In parallel, `CTMTClassifier` consumes the thirteen phase rows (and, where available, the digitized per-phase waveforms) and produces CTMT-specific findings (e.g., ischemia risk, chronotropic response), clearly tagged as synthetic-data-trained if this is a Phase 1 demo run.

7. **Explainability (§12).** For the primary flagged finding on the resting ECG, a Grad-CAM heatmap is generated over the digitized waveform. For the CTMT classifier's primary finding, a SHAP feature-importance chart is generated instead, since that model is classical ML, not deep learning.

8. **Draft report generation (§13).** The system embeds this case's findings, retrieves the most similar clinician-approved historical cases from `validated_cases`, and generates a draft narrative — in Phase 1, a templated summary assembled from the structured findings; in the Final Phase, an LLM-generated narrative explicitly grounded in the retrieved cases, with a hallucination guardrail checking the generated text against the structured findings list. The draft enters `pending_review`. **No data has reached any patient record yet.**

9. **Clinician review (§11, §8.2).** A cardiologist opens the review queue, sees this case flagged for manual review (because of the low-confidence handwritten field), and opens the review screen: the original ECG image and TMT table side by side with the digitized waveform viewer, every extracted field with its confidence badge, the AI findings with probabilities, the Grad-CAM/SHAP explainability views, and the editable draft narrative.

10. **Decision (§8.3, hard gate).** The clinician corrects the low-confidence field, lightly edits the narrative for phrasing, and clicks "Edit and Approve." This writes a `review_actions` row (reviewer ID, timestamp, action) and — in the same transaction — flips `draft_reports.status` to `edited_and_approved`. If they had clicked Reject instead, the case would return to the queue and **nothing further below would happen.**

11. **FHIR push (§10, Final Phase only).** Because the status is now `edited_and_approved`, the Integration Layer constructs a `DiagnosticReport` (conclusion = the approved narrative), one `Observation` per finding, and a `Provenance` resource (linking to the exact model versions and the approving clinician), and pushes them via the SMART-on-FHIR client to the hospital's EMR endpoint. A `fhir_push_log` row records the result. If someone tried to call this endpoint for a still-`pending_review` case, it would return HTTP 409 and refuse — this is tested explicitly (§8.3).

12. **Audit trail (§9).** Every action above — the upload, the X-ray rejection, each field extraction, each classification, the review, the approval, the FHIR push — has already been written to the immutable `audit_log` table as it happened, not reconstructed after the fact. A compliance admin could replay this entire visit's history at any later point.

**What differs in Phase 1 vs. the Final Phase, concretely, in this same scenario:** in Phase 1, step 11 doesn't happen against a real hospital — it runs against the local HAPI FHIR test server only, and step 8 produces a templated (not LLM-generated) narrative. Everything else — triage, preprocessing, OCR (including handwriting), digitization, classification, explainability, the review UI, and the hard approval gate — is fully real and fully tested in Phase 1, on public/synthetic and redrawn-placeholder fixture data only, never on any real patient's information.

---

*End of Master Build Prompt. This document is designed to be pasted in full as the system/task prompt for an AI coding agent, or handed to a development team as a formal SRS. Keep it version-controlled alongside the codebase (`docs/MASTER_BUILD_PROMPT.md`) and update it — not just the code — whenever a real design decision diverges from what's written here.*
