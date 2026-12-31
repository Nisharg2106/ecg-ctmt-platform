# Phase 7 — Clinical Readiness & Data Governance Preparation Report

**Document ID**: `DOC-PHASE7-GOV-001`  
**Platform Version**: `Phase 7 Preparation (v1.0.0-rc1)`  
**Status**: `GOVERNANCE READY / CLINICAL TRAINING BLOCKED`  
**Target Environment**: Research & Hospital Partnership Ingestion Gateway  
**Date**: October 29, 2026  
**Auditors / Engineers**: Senior ML Engineer, QA Engineer, DevOps Engineer, Security & Data Governance Auditor  

---

## 1. Executive Summary & Phase 6 Traceability Audit

Phase 6 established and audited a software integration benchmark for multimodal ECG-CTMT fusion using synthetic fixtures, deterministic pipelines, and patient-level partition isolation. Prior to any preparation for real clinical data ingestion, all findings and metrics reported in `docs/PHASE6_READINESS_REPORT.md` were audited for mathematical and algorithmic traceability against the raw experiment outputs (`ml/experiments/multimodal_experiment_results.json`), model definitions, split manifests, and unit test suites.

### 1.1 Traceability Verification Matrix

| Evaluation Domain | Benchmark Metric / Finding | Verified Source Artifact | Mathematical & Algorithmic Traceability Confirmation |
| :--- | :--- | :--- | :--- |
| **Model Architectures** | 1D-CNN (ECG), Conv2D+BiLSTM (CTMT), Concat & Gated Fusion | `ml/training/ecg_model.py`<br>`ml/training/ctmt_model.py`<br>`ml/training/fusion_model.py` | Confirmed. Gradient backpropagation verified through both branches (`test_multimodal_pipeline.py`); deterministic forward/backward pass verified under fixed seeds. |
| **Multi-Seed Stability** | Seeds `42`, `123`, `999` across 120 synthetic patients (240 encounters) | `ml/experiments/multimodal_experiment_results.json` | Confirmed. All seeds executed on identical patient splits (70/15/15 ratio; 84 train, 18 val, 18 test patients). Zero patient overlap between splits. |
| **Seed 42 Metric Audit** | Multimodal Concat vs Unimodal CTMT AUROC | `multimodal_experiment_results.json` (Seed 42 block) | Confirmed. In Phase 6 draft report, Seed 42 unimodal CTMT and multimodal concat columns were transposed. Verified raw values: **Concat AUROC = 0.9206**, **CTMT AUROC = 0.8210**. Report updated. |
| **Variance Reporting** | Sample SD ($s$, $N-1$) vs Population SD ($\sigma$, $N$) | `docs/PHASE6_READINESS_REPORT.md` Section 3.2 | Confirmed. For $N=3$ runs, both sample standard deviation ($s = \sqrt{\frac{1}{2}\sum (x-\bar{x})^2}$) and population standard deviation ($\sigma = \sqrt{\frac{1}{3}\sum (x-\bar{x})^2}$) are fully reported. |
| **Unlearnable Targets** | Synthetic Classes 3 & 4 AUROC $\approx 0.49 - 0.51$ | `multimodal_experiment_results.json` per-class metrics | Confirmed. Synthetic label generation injected pure Bernoulli noise for classes 3 and 4; models appropriately converged to random chance, proving absence of target leakage. |
| **Safety hard gates** | `CLINICAL_PREDICTIONS_ENABLED=false` | `backend/app/core/config.py`<br>`backend/app/ml_contracts/fusion.py` | Confirmed. Setting is enforced unconditionally across API and backend contracts. Clinical calls fail closed with HTTP 403 or raise `RuntimeError`. |

---

## 2. Clinical Data Readiness Checklist

Before any real patient data (PDFs, digitized waveforms, or clinical EHR records) can be transferred, stored, or processed, all legal, ethical, and clinical prerequisites must be satisfied.

```mermaid
flowchart TD
    subgraph Regulatory & Legal
        IRB["IRB / Ethics Committee Protocol Approval"]
        DTA["Signed Data Transfer Agreement (DTA)"]
        BAA["Business Associate Agreement (BAA) / GDPR DPA"]
    end

    subgraph Clinical Governance
        LABEL_POL["Formally Approved Label Policy (label_policy/1)"]
        TAX["Cardiology Consensus Taxonomy"]
        ADJ["Two-Cardiologist Adjudication Protocol"]
    end

    subgraph Technical Ingestion Gate
        SECRET["High-Entropy Master Secret (>=256-bit)"]
        DEID["Safe Harbor Pseudonymization Pipeline"]
        QC["Modality Quality Control & Waveform Validation"]
    end

    IRB --> Technical Gate
    DTA --> Technical Gate
    BAA --> Technical Gate
    LABEL_POL --> Technical Gate
    TAX --> Technical Gate
    ADJ --> Technical Gate
    SECRET --> Technical Gate
    DEID --> Technical Gate
    QC --> Training Ready["Training Ready Eligible Set (eligible.csv)"]
```

### 2.1 Governance & Compliance Checklist

| Item ID | Requirement | Description | Current Repository Status | Blocking Status |
| :--- | :--- | :--- | :--- | :--- |
| **REQ-GOV-01** | **IRB / Ethics Approval** | Formal protocol approval from the Institutional Review Board or Ethics Committee covering secondary research use of de-identified ECG and CTMT data. | Not Provided / External | **FATAL BLOCKER** |
| **REQ-GOV-02** | **Data Transfer Agreement (DTA)** | Executed institutional DTA specifying permitted data uses, prohibited re-identification attempts, and data destruction terms. | Not Provided / External | **FATAL BLOCKER** |
| **REQ-GOV-03** | **Business Associate Agreement (BAA)** | HIPAA BAA or GDPR Data Protection Agreement defining secure transmission and custodial responsibilities. | Not Provided / External | **FATAL BLOCKER** |
| **REQ-GOV-04** | **Approved Labeling Policy** | Replacement of `docs/label_policy.template.json` (`status: "DRAFT_NOT_APPROVED"`) with an institutional `label_policy/1` signed by the Lead Clinician. | Shipped as Draft Template | **FATAL BLOCKER** |
| **REQ-GOV-05** | **Reference Standard Protocol** | Explicit definition of the diagnostic reference standard (e.g., coronary angiography, nuclear SPECT/PET, or consensus adjudication). | Not Finalized | **FATAL BLOCKER** |
| **REQ-GOV-06** | **Master Salt / Secret Key** | Cryptographically secure $\ge 256$-bit secret stored in an isolated Hardware Security Module (HSM) or Secret Manager for HMAC-SHA256 derivation. | Engineering Mock Used | **FATAL BLOCKER** |

### 2.2 Technical Modality Specifications

#### Modality A: 12-Lead Electrocardiogram (ECG)
- **Raw Format**: Standard digital format (XML/HL7 aECG, DICOM-ECG Supplement 30, or raw 16-bit binary voltages).
- **Sampling Frequency**: $\ge 500\text{ Hz}$ (resampled to exactly 500 Hz via anti-aliasing polyphase filtering if acquired at 1000 Hz).
- **Duration**: Exactly 10.0 seconds (5,000 discrete samples per lead).
- **Leads**: 12 standard leads (I, II, III, aVR, aVL, aVF, V1, V2, V3, V4, V5, V6) in fixed anatomical sequence.
- **Amplitude Scale**: Calibrated in millivolts ($\text{mV}$); baseline drift and AC interference filtered without attenuating ST-segment morphology.
- **Exclusion Criteria**: Incomplete lead counts ($<12$), lead disconnection artifacts ($>2.0\text{ s}$ saturation or zero flatline), or digitizer clipping.

#### Modality B: Computerized Treadmill Test (CTMT)
- **Exercise Protocol**: Standard Bruce Protocol or Modified Bruce Protocol (documented in encounter metadata).
- **Stage Captures**: Pre-exercise baseline (rest, supine/standing), intermediate exercise stages (Stage 1..N), peak exercise, and recovery (1 min, 3 min, 5 min post-exercise).
- **Minimum Usable Stages**: At least 3 verified stages per encounter (minimum 1 rest, 1 exercise, 1 recovery).
- **Page Manifest Signals**: Page-level classification identifying summary tables, stage capture strips, and ST-segment trends. Documents with review fraction $>0.25$ require manual human quality review.
- **Exclusion Criteria**: Unordered stages, unverified treadmill speed/elevation, missing recovery captures, or non-exercise pharmacologic stress tests mislabeled as treadmill.

---

## 3. Clinical Data Schema & Governance Architecture

The platform enforces a four-stage progressive de-identification and data lineage pipeline implemented in `ml/datasets/patient_dataset.py` and validated by `ml/datasets/test_clinical_ingestion_qc.py`.

```mermaid
flowchart LR
    subgraph Hospital Boundary
        RAW["raw.csv (MRN, Name, Dates, PDFs)"]
    end

    subgraph Ingestion Gateway
        PSEUDO["HMAC-SHA256 Derivation"]
        RECORDS["records.csv (24-hex IDs, Coded Labels)"]
        DOCS["Page Manifest Extraction (manifest.json)"]
    end

    subgraph Governance Core
        AUDIT["Audit & Policy Gate (AuditPolicy)"]
        ELIGIBLE["eligible.csv (Training-Ready Set)"]
        SPLIT["Union-Find Patient-Level Split"]
        MANIFEST["paired_manifest.json (ecg_ctmt_paired_manifest/1.0)"]
    end

    RAW -->|pseudonymize_csv| PSEUDO
    PSEUDO --> RECORDS
    RECORDS --> AUDIT
    DOCS --> AUDIT
    AUDIT -->|select_eligible| ELIGIBLE
    ELIGIBLE --> SPLIT
    SPLIT --> MANIFEST
```

### 3.1 Progressive Schema Contracts

#### 1. Ingestion Contract (`records.csv`)
Strictly rejects raw identifiers, free-text clinical notes, and malformed strings:
```csv
pseudo_patient_id,encounter_id,source_doc_id,label,label_source,label_status,label_taxonomy_version,label_reviewer,label_reference,outcome_time_point
```
- `pseudo_patient_id`: 24-character hexadecimal HMAC-SHA256 digest (`^[0-9a-f]{24}$`).
- `encounter_id`: 24-character hexadecimal injective digest (`^[0-9a-f]{24}$`).
- `source_doc_id`: 16-character hexadecimal content hash of the original PDF (`^[0-9a-f]{16}$`).
- `label`: Short standardized diagnostic token (`^[a-z0-9_-]{1,64}$`).
- `label_source`: Approved source registry code (`hospital_cardiology_emr`, `expert_panel_adjudication`).
- `label_status`: Strict verification status (`verified` only; `pending` or blank rejected).
- `label_taxonomy_version`: Protocol version code matching approved policy.
- `label_reviewer`: Opaque reviewer authority identifier (e.g., `REV_401`; clinician names strictly forbidden).
- `label_reference`: Source document and page anchor (`<source_doc_id>:p<page_number>`).
- `outcome_time_point`: Protocol time point (`baseline`, `index_visit`, `30_day_followup`).

#### 2. Eligible Set Contract (`eligible.csv`)
Produced solely by `pd.select_eligible()` when `analysis.report["training_ready"] == True`. If any fatal blocker exists (such as an unapproved policy or missing manifests), `eligible.csv` is written as 0 rows, completely preventing contaminated training.

#### 3. Canonical Paired Manifest (`paired_manifest.json`)
Adheres to schema `ecg_ctmt_paired_manifest/1.0`. Guarantees pairing strictly by hospital-supplied encounter keys:
- Never pairs by filename similarity, chronological proximity guessing, or visual inspection.
- Encounters missing either ECG or CTMT are marked with modality `"absent"` and `"paired": false`.
- Ambiguous multi-document encounters are flagged `"needs_review"`.

### 3.2 HIPAA Safe Harbor & De-Identification Rules
1. **Zero Direct Identifiers**: Patient names, medical record numbers (MRNs), social security numbers, telephone numbers, and street addresses are permanently stripped at the hospital boundary.
2. **Domain-Separated Pseudonymization**:
   $$\text{PatientID} = \text{HMAC-SHA256}_{K}(\text{"patient"} \parallel \text{MRN})[0:24]$$
   $$\text{EncounterID} = \text{HMAC-SHA256}_{K}(\text{"encounter"} \parallel \text{len(MRN)} \parallel \text{MRN} \parallel \text{len(EncRef)} \parallel \text{EncRef})[0:24]$$
   Length-prefix injection guarantees that concatenation boundaries cannot produce hash collisions across encounters.
3. **Free-Text Exclusion**: Free-text diagnostic interpretations, unstructured PDF text, physician names, and patient notes are forbidden. Any occurrence of whitespace-separated prose in label fields triggers an immediate `DatasetInputError`.
4. **Audit Trail Immutability**: All ingestion runs record an HMAC checksum chain and SHA-256 manifest hash in the PostgreSQL audit trail table `data_ingestion_audit_log`.

### 3.3 Patient-Level Partition Isolation Architecture
To prevent data leakage across train, validation, and test cohorts:
1. **Union-Find Transitive Closure**: If any source document or encounter is shared across records, the union-find disjoint-set algorithm binds all related records to a single patient component.
2. **Deterministic Partitioning**: Partitions are allocated at the patient level using cryptographic hashing of `(pseudo_patient_id, partition_salt)` modulo 100.
3. **Partition Invariant Verification**: `pd.verify_no_leakage()` runs prior to any model ingestion, verifying that:
   $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Val}) = \emptyset$$
   $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Test}) = \emptyset$$
   $$\text{Patients}(\text{Val}) \cap \text{Patients}(\text{Test}) = \emptyset$$
   $$\text{Documents}(\text{Train}) \cap \text{Documents}(\text{Test}) = \emptyset$$

---

## 4. Pre-Registered Real-Data Evaluation Protocol

To prevent $p$-hacking, selective reporting, or data snooping, the evaluation of multimodal models on future authorized clinical data is governed by the following pre-registered protocol.

### 4.1 Endpoints & Decision Rules

```mermaid
flowchart TD
    subgraph Data Partitioning
        ALL["Eligible Real Clinical Cohort"]
        TRAIN["Training Split (70%)"]
        VAL["Validation Split (15%)"]
        TEST["Vault-Sealed Test Split (15%)"]
    end

    subgraph Iteration Phase
        TRAIN --> ModelTrain["Model Training & Fusion Optimization"]
        VAL --> ModelTrain
        VAL --> Calib["Validation Threshold Calibration & Boundary Check"]
    end

    subgraph Final Lock Gate
        Calib --> Lock["Freeze Model Weights, Fusion Gates & Thresholds"]
    end

    subgraph Final Evaluation
        Lock --> SealedRun["Single Blinded Forward Pass on Vault Test Set"]
        TEST --> SealedRun
        SealedRun --> Primary["Primary Endpoint: Multilabel AUROC & 95% Bootstrap CI"]
        SealedRun --> Secondary["Secondary: AUPRC, Macro F1, Brier Score, ECE"]
        SealedRun --> Subgroup["Modality Fallback Stress Matrix (Paired vs Unimodal)"]
    end
```

#### Primary Endpoint
- **Metric**: Patient-level Macro-Averaged AUROC across all approved target classes.
- **Success Criterion**: Multimodal fusion must demonstrate a statistically significant superiority over the best unimodal baseline:
  $$\Delta \text{AUROC} = \text{AUROC}_{\text{multimodal}} - \max(\text{AUROC}_{\text{ecg}}, \text{AUROC}_{\text{ctmt}}) > 0$$
  with the lower bound of the 95% bootstrap confidence interval exceeding $0.00$.

#### Secondary Endpoints
1. **Precision-Recall Performance**: Macro-Averaged Area Under the Precision-Recall Curve (AUPRC).
2. **Calibrated Classification**: Macro F1-score evaluated using thresholds calibrated exclusively on the validation cohort.
3. **Probability Calibration**: Expected Calibration Error (ECE $\le 0.08$) and Brier Score per class.
4. **Clinical Safety Criterion**: For high-acuity targets (e.g., acute myocardial ischemia), sensitivity must exceed $\ge 90.0\%$ at the calibrated threshold.

### 4.2 Sealed Test Cohort Protocol
- **Vault Isolation**: The 15% test cohort is encrypted with a distinct key and designated as an untouched vault.
- **Single Execution Gate**: The test split may only be accessed once. All hyperparameters, neural architectures, loss weightings, and decision thresholds must be frozen and registered before unlocking the test vault.
- **Audit Logging**: Any access to the test set generates an automated immutable entry in the PostgreSQL audit log.

### 4.3 Validation-Only Threshold Calibration
- **Threshold Grid**: Evaluated across $\tau \in [0.05, 0.95]$ in increments of $0.01$ maximizing Youden's $J = \text{Sensitivity} + \text{Specificity} - 1$ or $F_1$-score on the validation cohort.
- **Boundary Penalty**: If optimal validation $\tau$ hits the boundary ($\le 0.05$ or $\ge 0.95$), the model is flagged as poorly calibrated and rejected.
- **Dual Reporting**: All publications and clinical reports must present both fixed-0.5 and tuned-threshold performance side-by-side.

### 4.4 Uncertainty & Confidence Interval Specification
- **Proportions & Accuracies**: Calculated using two-sided Wilson score intervals with continuity correction at $\alpha = 0.05$.
- **AUROC / AUPRC**: Calculated using stratified patient-level bootstrapping with $B = 1,000$ resamples.
- **Seed Variance**: Minimum of 3 independent training runs with distinct initialization seeds (`42`, `123`, `999`); both sample ($s$) and population ($\sigma$) standard deviations must be reported.

### 4.5 Modality Fallback Stress Matrix
The evaluation suite must evaluate and report performance across three subsets:
1. **Full Paired Subset**: Both ECG waveform and CTMT stage images available.
2. **ECG-Only Fallback**: CTMT missing or degraded; evaluates whether the fusion gating module reverts to unimodal ECG without crashing or hallucinating CTMT signals.
3. **CTMT-Only Fallback**: ECG missing or degraded; evaluates whether the fusion gating module reverts to unimodal CTMT without crashing or hallucinating ECG signals.

---

## 5. Governance Matrix: Roles, Approvers, and Blockers

| Domain | Required Artifact / Gate | Responsible Authority | Acceptance Criteria | Current Platform Status | Gate Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Legal / Compliance** | IRB / IEC Protocol Approval | Hospital Institutional Review Board | Formal written approval certificate | None provided | **BLOCKED** |
| **Data Governance** | Executed DTA & BAA | Hospital Legal & Compliance Officer | Fully signed institutional agreements | None provided | **BLOCKED** |
| **Clinical Standard** | Approved Label Policy (`label_policy.json`) | Lead Clinician / Chief of Cardiology | Valid `label_policy/1` schema signed, non-draft | `docs/label_policy.template.json` is `DRAFT_NOT_APPROVED` | **BLOCKED** |
| **Data Integrity** | HMAC Master Key Injection | Security Admin / DevOps Lead | $\ge 256$-bit secret in cloud HSM / Key Vault | Engineering mock secret | **BLOCKED** |
| **Software Readiness** | Ingestion & QC Test Suite | Senior ML & QA Engineer | 100% test pass on de-identification and split gates | 13/13 passed (`test_clinical_ingestion_qc.py`) | **READY** |
| **Model Contracts** | Multimodal Fusion Contracts | ML Architect | 100% test pass on missing modality & safety gates | 41/41 passed (`backend/tests/ml_contracts`) | **READY** |
| **Code Quality** | Static Code Analysis | Senior DevOps Engineer | 0 syntax, typing, or lint violations across codebase | 107 files checked, 0 errors | **READY** |
| **Safety hard gates** | Clinical Prediction Hard Gate | System Architect | `CLINICAL_PREDICTIONS_ENABLED=false` enforced | Enforced; HTTP 403 / fail-closed | **READY** |

---

## 6. Official Phase 7 Gate Decision

```
========================================================================================
                      PHASE 7 GATE REVIEW DECISION
========================================================================================

  [X] ENGINEERING & GOVERNANCE PIPELINE:   READY
      - De-identification and injective encounter pseudonymization validated.
      - Safe Harbor compliance and free-text prohibition verified.
      - Patient-level split isolation mathematically proven with zero leakage.
      - Ingestion quality-control test suite passing (13/13 tests).
      - Pre-registered evaluation protocol formally specified.
      - Safety hard gates active: CLINICAL_PREDICTIONS_ENABLED=false.

  [X] CLINICAL DATA TRAINING & INFERENCE:  BLOCKED (FATAL GATES ACTIVE)
      - Fatal Blocker 1: No IRB / Ethics Committee protocol approval.
      - Fatal Blocker 2: No executed Data Transfer Agreement (DTA) or BAA.
      - Fatal Blocker 3: Label policy remains in DRAFT_NOT_APPROVED status.
      - Fatal Blocker 4: No real hospital digital waveforms or CTMT records present.
      - Fatal Blocker 5: Master cryptographic secret not provisioned.

  CONCLUSION:
  The software and data governance architecture is 100% prepared to safely ingest,
  audit, and partition hospital data whenever institutional agreements are secured.
  Under no circumstances may real clinical training or patient-facing inference be
  attempted until all fatal blockers are resolved and signed off by authorized personnel.
========================================================================================
```

---

## 7. Next Governance Phase

For the authoritative 5-item Blocker Register, multi-jurisdictional privacy requirements (HIPAA, GDPR, EU AI Act), master-secret lifecycle management, and WORM audit-log specifications, see:
[`docs/PHASE8_BLOCKER_REGISTER_AND_GOVERNANCE.md`](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase5/docs/PHASE8_BLOCKER_REGISTER_AND_GOVERNANCE.md).

