# Phase 13C Milestone 3 — External Dependency Tracker & Project Freeze

> **Project State:** **FROZEN** at Phase 13C Milestone 3 (Pre-Execution).
> **Prerequisite Audit:** **0 / 8** external dependency items met (`NO-GO`; items #1–#6 govern data/annotation prerequisites, items #7–#8 govern read-only lock and execution authorization).
> **Clinical Predictions Gate:** `CLINICAL_PREDICTIONS_ENABLED=false` (unchanged).
> **Phase 13D:** Not started.
> **Production Database (`ecg_ctmt`):** Untouched and never accessed.

---

## External Dependency Tracker

| # | Dependency Item | Owner | Required Evidence | Status | Completion Date |
| :- | :--- | :--- | :--- | :--- | :--- |
| 1 | **IRB / Ethics Approval & Executed DUA** | Institutional Ethics Committee / Privacy Officer & Project Owner | Signed IRB/ethics approval reference (protocol ID + valid dates) and executed institutional Data-Use Agreement (`00_governance/`) | **PENDING** | — |
| 2 | **De-Identification Attestation** | Data Custodian / Privacy Officer | Written confirmation of HIPAA/institutional de-identification prior to staging (`00_governance/`) | **PENDING** | — |
| 3 | **Biostatistician Sample-Size & Clustering Sign-Off** | Biostatistician / Statistical Reviewer | Signed approval specifying minimum held-out `N` per template (`rms_vega_201`, `ge_cardiosoft`, negative controls), stratum minimums, and cluster-adjusted CI method (`biostatistician_sample_size_signoff.md`) | **PENDING** | — |
| 4 | **Authorized Held-Out Real PDFs (`rms_vega_201` & `ge_cardiosoft`)** | Data Custodian / Project Owner | De-identified real clinical PDFs + negative controls staged in `02_heldout_pdfs_deidentified/` with `manifest_sha256.json` (`0` overlap with dev PDFs, `0` duplicate visits) | **BLOCKED** *(on #1, #2, #3)* | — |
| 5 | **Full 64-Character SHA-256 Development Blocklist** | Engineering Lead / Evaluation Operator | `01_quarantined_dev_do_not_use/dev_sha12_blocklist.json` populated with full 64-char SHA-256 digests for `2490e7ec4193`, `18905e76ebc7`, and all Phase 12 inspected PDFs | **PENDING** | — |
| 6 | **Dual Annotations, 3rd-Reviewer Reconciliation & Frozen Ground Truth** | Annotator A, Annotator B & Senior Reviewer C (Clinicians / Trained Annotators) | Blinded `annotator_a/` and `annotator_b/` transcriptions (`phase13c_ctmt_gt_v1`), reconciled JSONs in `adjudicated_reconciled/`, and `annotation_manifest.sha256` | **BLOCKED** *(on #4)* | — |
| 7 | **Read-Only Permissions for Frozen Annotations** | Evaluation Operator / System Admin | OS/filesystem read-only lock verified on `03_annotations_blinded/adjudicated_reconciled/` after checksum recording | **BLOCKED** *(on #6)* | — |
| 8 | **Explicit Project-Owner Execution Authorization** | Project Owner | Written authorization to run frozen `rms_vega_201` and `ge_cardiosoft` parsers once against the verified held-out set | **PENDING** *(on #1–#7)* | — |

---

## Active Freeze Restrictions

Until all 8 items above are satisfied and verified:
- **No parser modifications or tuning** (`backend/ctmt_extraction/*` frozen at Milestone 2).
- **No held-out validation execution** (synthetic-only evidence remains `68 passed, 0 failed, 0 skipped`, which is not clinical validation).
- **No Phase 13D work** (no combined ECG–CTMT modeling or clinical training).
- **No database migrations or production `ecg_ctmt` access**.
- **`CLINICAL_PREDICTIONS_ENABLED=false`** remains enforced.
