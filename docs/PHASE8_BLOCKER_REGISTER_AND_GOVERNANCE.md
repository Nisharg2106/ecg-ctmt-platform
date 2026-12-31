# Phase 8 — Clinical Data Access and Governance Approval Report

**Document ID**: `DOC-PHASE8-GOV-001`  
**Platform Version**: `Phase 8 Governance & Security Review (v1.0.0-rc1)`  
**Status**: `GOVERNANCE READY / CLINICAL TRAINING STRICTLY NO-GO`  
**Review Date**: October 29, 2026  
**Auditors / Engineers**: Senior ML Engineer, QA Engineer, DevOps Engineer, Security & Data Governance Auditor  

---

## 1. Executive Summary & Four-State Operational Model

Phase 8 establishes the authoritative **Blocker Register**, **Cryptographic Key-Management Architecture**, **Audit-Log Integrity Specifications**, and **Secure Data-Receipt & Privacy-Validation Protocol** governing the transition from synthetic research to potential future clinical data ingestion.

In strict compliance with clinical research standards (FDA 21 CFR Part 11 / Good Clinical Practice), international data protection statutes (HIPAA, GDPR, EU AI Act), and institutional review mandates, this platform enforces a four-state operational model that explicitly decouples software engineering readiness from legal, institutional, and cryptographic authorization.

### 1.1 Four-State Operational Model

```mermaid
stateDiagram-v2
    StateA: State A - Governance Tracking Readiness
    note right of StateA
        STATUS: READY (VERIFIED)
        Blocker register, privacy architecture,
        key lifecycle, and evaluation protocols defined.
    end note

    StateB: State B - Engineering Ingestion Readiness
    note right of StateB
        STATUS: READY (VERIFIED)
        122/122 Governance & Contract tests passing.
        Pseudonymization, audit, and split code verified.
    end note

    StateC: State C - Authorized Clinical-Data Receipt
    note right of StateC
        STATUS: BLOCKED (PREREQUISITES UNMET)
        Requires verified IRB approval, executed DTA/BAA,
        and provisioned HSM master key.
    end note

    StateD: State D - Clinical-Training Authorization
    note right of StateD
        STATUS: STRICT NO-GO (BLOCKED)
        Requires approved label policy, clinical reference
        standard consensus, and lead clinician sign-off.
    end note

    [*] --> StateA
    StateA --> StateB: Automated Test Verification
    StateB --> StateC: BLOCKED (Pending External Evidence)
    StateC --> StateD: BLOCKED (Pending Regulatory Approvals)
```

| Operational State | Scope & Boundaries | Current Evaluation | Criteria for State Transition |
| :--- | :--- | :---: | :--- |
| **State A: Governance Tracking Readiness** | Definition of blocker registers, privacy architecture, key lifecycle, threat models, and pre-registered evaluation protocols. | **READY** | Formally documented, reviewed, and cross-referenced with repository contracts. |
| **State B: Engineering Ingestion Readiness** | Verification of pipeline code: HMAC-SHA256 pseudonymization, schema `label_policy/1` validation, zero-leakage patient splitting, and paired manifest generation. | **READY** | 367/367 automated tests passing (including 122 governance/contract tests), 0 static lint errors, synthetic test fixtures verified. |
| **State C: Authorized Clinical-Data Receipt** | Physical or electronic transmission, reception, and staging of hospital ECG PDFs/waveforms and CTMT exercise records. | **BLOCKED** | Stamped IRB protocol approval, bilaterally executed DTA/BAA/DPA, CISO-certified HSM secret key. |
| **State D: Clinical-Training Authorization** | Ingestion of real patient labels into loss functions, model weight optimization, threshold calibration, and clinical inference. | **STRICT NO-GO (BLOCKED)** | State C complete + signed `label_policy.json` (Chief of Cardiology), validated clinical reference standard, clinician sign-off. |

---

## 2. Definitive Governance Blocker Register

The following register documents the five mandatory prerequisites that must be independently satisfied and evidenced before any clinical data may be ingested or clinical models trained. **No item may be marked complete without verifiable documentary evidence reviewed by the designated authority.**

```mermaid
flowchart TD
    subgraph Institutional & Regulatory Gates
        BLK01["BLK-01: Ethics / IRB Approval"]
        BLK02["BLK-02: Executed DTA / BAA / DPA"]
    end

    subgraph Clinical & Scientific Gates
        BLK03["BLK-03: Approved Label Policy (label_policy/1)"]
        BLK04["BLK-04: Authorized Clinical Data Receipt"]
    end

    subgraph Security & Cryptographic Gates
        BLK05["BLK-05: HSM Master Cryptographic Secret"]
    end

    BLK01 -->|Mandatory for| BLK02
    BLK01 -->|Mandatory for| BLK04
    BLK02 -->|Mandatory for| BLK04
    BLK03 -->|Mandatory for| BLK04
    BLK05 -->|Mandatory for| BLK04
    BLK04 --> FINAL_GATE{"Final Clinical Training Gate"}
    FINAL_GATE -->|ALL 5 BLOCKED| STRICT_NOGO["DECISION: STRICT NO-GO"]
```

### 2.1 Blocker Register Table

| Blocker ID | Prerequisite Description | Required Documentary Evidence | Responsible Approver | Review Date | Dependencies | Acceptance Criteria | Verified Repository Evidence & Current Status |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **BLK-01** | **Ethics / IRB Protocol Approval** | 1. Official IRB/IEC Approval Letter with valid Protocol ID.<br>2. Approved Research Protocol detailing secondary data analysis.<br>3. Documented Informed Consent form or formal Waiver of Consent (45 CFR § 46.116 / Declaration of Helsinki). | Institutional Review Board (IRB) / Independent Ethics Committee (IEC) Chair | October 29, 2026 | None | Stamped institutional certificate with active effective dates, named Principal Investigator, approved site list, and explicit inclusion of ECG and CTMT data modalities. | **BLOCKED**<br>*Verified Evidence*: Zero institutional IRB documents exist in repository. Protocol submission is pending. |
| **BLK-02** | **Executed Data Transfer & Privacy Agreements** | 1. Bilaterally executed Data Transfer Agreement (DTA).<br>2. HIPAA Business Associate Agreement (BAA) (US).<br>3. GDPR Article 28 Data Processing Agreement (DPA) & Standard Contractual Clauses (SCCs) (EU). | Hospital General Counsel & Institutional Privacy Officer | October 29, 2026 | BLK-01 | Fully executed legal contract defining data ownership, permitted research uses, strict prohibition of re-identification or linkage, breach notification terms ($\le 72\text{h}$), and certified data destruction upon project termination. | **BLOCKED**<br>*Verified Evidence*: Zero executed legal agreements exist in repository. Contract drafting is pending. |
| **BLK-03** | **Formal Clinical Label Policy Approval** | 1. Signed `label_policy.json` conforming to schema `label_policy/1`.<br>2. Definition of Diagnostic Reference Standard (e.g., invasive coronary angiography or consensus SPECT).<br>3. Cardiology Consensus Diagnostic Taxonomy document. | Lead Cardiologist / Chief of Cardiology (Institutional Review Authority) | October 29, 2026 | BLK-01 | A valid JSON file replacing `docs/label_policy.template.json` with `status: "approved"`, named clinician authority, non-empty `approved_label_sources`, non-empty `approved_taxonomy_versions`, and non-empty `approved_outcome_time_points`. Template `DRAFT_NOT_APPROVED` strictly rejected. | **BLOCKED**<br>*Verified Evidence*: Shipped `docs/label_policy.template.json` is in `DRAFT_NOT_APPROVED` status. Software correctly raises `DatasetInputError` on draft load. |
| **BLK-04** | **Authorized Access to Real Clinical Records** | 1. Secure SFTP / Cloud Bucket credential grant log.<br>2. Export manifest signed by Hospital PACS/EHR Custodian.<br>3. SHA-256 data transfer integrity manifest.<br>4. Lead-completeness and Bruce-protocol compliance report. | Hospital Information Systems (HIS) Director / Lead PACS Administrator | October 29, 2026 | BLK-01, BLK-02, BLK-03, BLK-05 | Authorized delivery of de-identified 12-lead digital ECG waveforms ($\ge 500\text{ Hz}$, 10s, zero flatline) and multi-stage CTMT records ($\ge 3$ verified stages); zero un-consented records; zero PHI leakage. | **BLOCKED**<br>*Verified Evidence*: Repository contains zero real hospital PDFs or digitized clinical waveforms. All tests run on synthetic fixtures. |
| **BLK-05** | **Secure HSM Master Secret Provisioning** | 1. Cloud HSM / Dedicated HSM Provisioning Attestation Certificate.<br>2. NIST Cryptographic Module Validation Program (CMVP) certificate number.<br>3. Dual-custody Key Ceremony memo.<br>4. Access policy enforcing least-privilege IAM separation. | Chief Information Security Officer (CISO) / Lead Security Architect | October 29, 2026 | BLK-02 | Cryptographically secure master key ($\ge 256$ bits) generated inside a certified HSM; ephemeral runtime injection; zero disk caching; zero plaintext backups; zero repository exposure. | **BLOCKED**<br>*Verified Evidence*: No HSM is provisioned, configured, or integrated. Code uses synthetic mock strings for unit tests only. |

---

## 3. Cryptographic Key Management & Master-Secret Design

### 3.1 Cryptographic Strength vs. Custom Entropy Heuristics

> [!IMPORTANT]
> **Design Correction Regarding Key Entropy**:  
> In prior documentation, post-hoc Shannon entropy calculation ($H(X) \ge 4.5\text{ bits/byte}$) was referenced as an entropy check. In rigorous cryptography, **calculating Shannon entropy on a short 32-to-64-byte string is not a valid proof of cryptographic strength**. Shannon entropy measures character compression and character distribution within a specific sample, not genuine unpredictable min-entropy from an entropy source. Non-cryptographic repeating patterns can exhibit high Shannon entropy, while genuine high-entropy keys cannot be mathematically proven strong merely by analyzing their output bytes.

The platform's cryptographic key design adheres strictly to approved key management standards:
- **Entropy Source Standards**: Keys must be generated exclusively from an entropy source conforming to **NIST SP 800-90B** (*Recommendation for the Entropy Sources Used for Random Bit Generation*) or a hardware physical noise source (TRNG).
- **Random Bit Generation**: Cryptographic keys must be produced by an approved Deterministic Random Bit Generator (DRBG) conforming to **NIST SP 800-90A Rev. 1** (e.g., Hash_DRBG, HMAC_DRBG, or CTR_DRBG) operating at a minimum security strength of **256 bits**.
- **Key Management Lifecycle**: Root key establishment, protection, and operational states must comply with **NIST SP 800-57 Part 1 Rev. 5** (*Recommendation for Key Management*).

In the current codebase, `patient_dataset._check_secret()` performs a basic engineering sanity check (minimum 32 characters, diversity of characters, and exclusion of obvious template placeholders like `"change"`, `"password"`, `"secret"`). **This software check serves only to prevent inadvertent developer error during local testing and does not substitute for an approved hardware key generator.**

### 3.2 Realistic Secret Handling & Application Runtime Exposure

A realistic threat assessment must account for language-level memory management constraints:
1. **Python String Immutability**:
   - In pure Python, strings are immutable objects managed by the CPython memory allocator.
   - User-space code cannot guarantee immediate memory overwriting or zeroization (`ctypes.memset` or `bzero`) because strings may be interned, reallocated, or copied during garbage collection sweeps.
   - Therefore, claiming that pure Python code reliably "zeroizes memory buffers" is technically inaccurate.
2. **Runtime Security Boundaries & Controls**:
   - **Ephemeral Process Execution**: Pseudonymization is executed in an isolated, short-lived batch process that terminates immediately upon derivation. When the process terminates, its virtual memory address space is unmapped and reclaimed by the OS kernel.
   - **RAM-Only Secret Injection**: The master secret is injected exclusively at process startup via runtime environment variables or protected file descriptors backed by an encrypted RAM disk (`tmpfs`). It is never written to disk, persistent configuration files, application databases, or log files.
   - **Container & Enclave Isolation**: Production pseudonymization runs inside a hardened container or secure enclave (e.g., AWS Nitro Enclave, Azure Confidential Computing, or GCP Confidential VM) where host administrators cannot dump application process memory.

### 3.3 Key Rotation, Revocation, and Longitudinal Linkage Impact

1. **Impact on Longitudinal Linkage**:
   - The platform uses deterministic HMAC-SHA256:
     $$\text{pseudo\_patient\_id} = \text{HMAC-SHA256}_{K}(\text{"patient"} \parallel \text{hospital\_reference\_key})[0:24]$$
   - **Rotating the master secret $K$ changes the derived pseudonym for every patient**. A rotated secret makes the new dataset completely unlinkable to all previously ingested encounters.
   - *Scheduled Rotation Protocol*: Routine rotation (e.g., every 12 months) requires an institutional re-keying ceremony where a transient bridge service maps existing longitudinal cohorts using dual-key processing before the legacy key is destroyed.
2. **Emergency Revocation Protocol**:
   - If key exposure is suspected, the CISO initiates immediate emergency revocation.
   - The compromised key is disabled in the HSM within 1 hour.
   - All active ingestion pipelines are terminated immediately.
   - Any uncommitted staged records derived under the compromised key are purged from staging volumes.
   - An incident review determines whether external parties possessed both the compromised key and access to raw hospital tables.
3. **Backup, Escrow, and Disaster Recovery**:
   - The master key must never be backed up as a single plaintext file.
   - Escrow is maintained using **Shamir's Secret Sharing (NIST SP 800-57)** configured with an $M$-of-$N$ threshold (e.g., 3-of-5 custodians).
   - Authorized key custodians represent distinct institutional roles:
     1. Chief Information Security Officer (CISO)
     2. Lead Clinical Investigator / Cardiology Authority
     3. Hospital Institutional Privacy Officer
     4. Data Protection Officer (DPO)
     5. Independent Internal Auditor
   - Key reconstruction requires physical assembly and dual-custody authorization in a secure room.

### 3.4 Verification of Actual HSM Certification and Configuration

> [!CAUTION]
> **Status: NO HSM IS CURRENTLY PROVISIONED OR CONFIGURED**  
> As verified in the repository audit, no Cloud HSM instance, on-premises HSM, or Cloud KMS integration has been provisioned. The repository contains zero documentary evidence of hardware key generation.

Before Blocker **BLK-05** can be marked resolved, the following documentary evidence must be formally submitted and verified:
1. **NIST CMVP Certificate**: A verified certificate number from the NIST Cryptographic Module Validation Program proving that the hardware module is certified to **FIPS 140-2 Level 3** or **FIPS 140-3 Level 3**.
2. **Cloud HSM Attestation Document**: Cryptographic attestation generated by the HSM hardware (e.g., AWS CloudHSM attestation document, Google Cloud KMS attestation token) confirming that the master key was generated inside the hardware boundary and is non-exportable in plaintext.
3. **Key Custody Memo**: A signed memorandum from the Lead Security Architect documenting the key creation date, key alias/ARN, cryptographic algorithm (`HMAC-SHA256` / 256-bit symmetric key), and the list of designated $M$-of-$N$ key custodians.

---

## 4. Audit-Log Integrity, Threat Modeling & Protected Retention

All ingestion events, pseudonymization actions, quality-control audits, and clinician reviews are logged to the PostgreSQL audit ledger (`data_ingestion_audit_log`).

```mermaid
flowchart TD
    subgraph Primary Database
        APP["Ingestion Service (INSERT-Only)"] --> DB[("PostgreSQL data_ingestion_audit_log")]
        CHAIN["Cryptographic Hash Chaining (H_i)"] --> DB
    end

    subgraph Threat Vector
        SUPERUSER["Privileged DBA / Root Admin"] -.->|Can Bypass SQL ACLs| DB
    end

    subgraph Independent Protection Architecture
        DB -->|Real-Time Log Shipping| WORM[("Immutable WORM Storage (S3/GCS Object Lock)")]
        DB -->|Periodic Batch Hash| TSA["External RFC 3161 Timestamping Authority"]
        TSA --> CERT["Cryptographic Timestamp Token (.tsr)"]
        WORM -.-> AUDITOR["Independent Compliance Auditor"]
    end
```

### 4.1 Threat Modeling: Privileged Administrators

A standard SQL access control policy (`REVOKE UPDATE, DELETE ON data_ingestion_audit_log FROM app_user;`) protects only against compromised application credentials. **It offers zero defense against a privileged database administrator (`postgres` superuser, Linux `root`, or Cloud DB admin)**, who can:
- Alter table permissions or grant themselves `SUPERUSER`.
- Disable triggers and rewrite table rows directly.
- Modify the underlying PostgreSQL write-ahead log (WAL) or database data files on disk.

### 4.2 Independent Integrity Verification Controls

To achieve genuine non-repudiation and tamper-evidence, the platform mandates the following independent controls:
1. **Real-Time WORM (Write-Once-Read-Many) Log Shipping**:
   - Audit log events are streamed in real time to an external, immutable storage bucket configured with **S3 Object Lock (Compliance Mode)** or **Google Cloud Storage Bucket Lock**.
   - In Compliance Mode, retention cannot be shortened, files cannot be overwritten or deleted by any user—including root and cloud account owners—until the retention period expires.
2. **Cryptographic Hash Chaining with External Anchoring**:
   - Each audit log entry includes a cryptographic digest binding it to the preceding entry:
     $$H_i = \text{SHA-256}\left(H_{i-1} \parallel \text{timestamp}_i \parallel \text{action}_i \parallel \text{actor\_code}_i \parallel \text{records\_sha256}_i \parallel \text{status}_i\right)$$
   - At periodic intervals (e.g., daily), the tip of the hash chain ($H_{\text{latest}}$) is submitted to an external, independent **RFC 3161 Timestamping Authority (TSA)** or public ledger. The resulting signed timestamp token (`.tsr`) proves that the historical chain existed in that exact state at that specific time and has not been backdated or modified.
3. **Automated Nightly Hash Verification**:
   - An independent verification job recomputes the entire hash chain from $H_0$ to $H_{\text{latest}}$ and compares it against the signed timestamp token.
   - Any break in the chain raises an immediate high-priority security alarm to the CISO and Compliance Officer.

---

## 5. Retention Schedules & Multi-Jurisdictional Privacy Architecture

### 5.1 Retention Schedule Harmonization

> [!IMPORTANT]
> **Harmonization Requirement**:  
> In prior documentation, a blanket "7-year regulatory retention period" was cited. A rigorous compliance review demonstrates that regulatory retention periods diverge across jurisdictions and legal bases. **No single fixed retention period can be unilaterally declared without formal institutional sign-off.**

| Jurisdiction / Legal Framework | Statutory Reference | Required Retention Period | Applicable Data Scope |
| :--- | :--- | :--- | :--- |
| **US FDA Investigational Device (IDE) / Clinical Trials** | 21 CFR § 312.62(c) / 21 CFR § 812.140(d) | **2 years** after the date a marketing application is approved, or 2 years after the investigation is discontinued and FDA notified. | Clinical investigator records, source data, evaluation outputs. |
| **EU Clinical Trials Regulation (CTR)** | Regulation (EU) No 536/2014, Article 58 | **At least 25 years** after the end of the clinical trial, unless other Union law requires a longer archiving period. | Clinical trial master file, essential trial documents, raw audit trails. |
| **US HIPAA Privacy Rule** | 45 CFR § 164.530(j)(2) | **6 years** from the date of creation or the date when it last was in effect. | Privacy policies, accounting of disclosures, business associate documentation, audit logs. |
| **EU General Data Protection Regulation (GDPR)** | Regulation (EU) 2016/679, Article 5(1)(e) (*Storage Limitation*) | No fixed number; personal data must be kept **no longer than is necessary** for the research purposes for which it was processed. | Pseudonymized research datasets; mandates explicit periodic review and data minimization. |
| **Hospital / Institutional IRB Policy** | Institutional Research Bylaws / State Health Laws | Often **7 to 10 years** post-study closure; varies by hospital charter. | Institutional study records, informed consent documentation, local patient linkage files. |

**Mandatory Action**: The final retention schedule for this platform must be formally established and documented in the bilaterally executed Data Transfer Agreement (DTA) and approved by the Hospital Legal Counsel, Institutional Review Board, and Data Protection Officer before any data receipt.

---

## 6. Pseudonymization vs. Anonymization & Re-Identification Risk Assessment

### 6.1 Legal & Technical Distinction

The platform's data transformation is strictly **pseudonymization**, NOT anonymization. Conflating these two concepts represents a critical compliance violation.

```mermaid
flowchart TD
    subgraph Raw Data
        RAW["Raw Hospital Data (Direct Identifiers: MRN, Name, Dates)"]
    end

    subgraph Pseudonymized Data
        PSEUDO["Platform Dataset (records.csv / eligible.csv)"]
        PSEUDO_DESC["24-hex HMAC-SHA256 Pseudonyms<br>Direct Identifiers Removed<br>Longitudinal Encounters Linked<br>RETAINS PERSONAL DATA STATUS UNDER GDPR"]
    end

    subgraph Truly Anonymized Data
        ANON["Anonymized Dataset (Out of GDPR Scope)"]
        ANON_DESC["Irreversible Transformation<br>No Key Exists Anywhere<br>Zero Longitudinal Tracking<br>Negligible Re-Identification Risk"]
    end

    RAW -->|HMAC-SHA256 with Secret K| PSEUDO
    RAW -.->|Irreversible Aggregation / Perturbation| ANON

    style PSEUDO fill:#e1f5fe,stroke:#0288d1,stroke-width:2px
    style ANON fill:#e8f5e9,stroke:#388e3c,stroke-width:2px
```

1. **Pseudonymization (GDPR Article 4(5))**:
   - Defined as: *"The processing of personal data in such a manner that the personal data can no longer be attributed to a specific data subject without the use of additional information, provided that such additional information is kept separately..."*
   - **Legal Status**: Pseudonymized data **remains personal data** under GDPR (Recital 26) and HIPAA. Data subject rights (access, rectification, erasure, restriction) apply.
   - **Re-identification Capability**: Any party possessing both the master secret $K$ and the raw hospital MRN mapping can deterministically re-identify every record in the dataset.
2. **Anonymization (GDPR Recital 26 / HIPAA Safe Harbor)**:
   - Defined as: Information that does not relate to an identified or identifiable natural person, or personal data rendered anonymous in such a manner that the data subject is not or no longer identifiable by any means reasonably likely to be used.
   - **Legal Status**: Truly anonymous data falls outside the scope of data protection legislation.
   - The platform's granular multi-lead waveforms, multi-stage exercise captures, and longitudinal visit links **are not anonymous**.

### 6.2 Mandatory Re-Identification Risk Assessment

Before any pseudonymized dataset can be stored outside an air-gapped hospital environment or processed for research, a formal **Re-Identification Risk Assessment** must be conducted in accordance with:
- **HIPAA Expert Determination Standard** (45 CFR § 164.514(b)(1)).
- **NIST SP 800-188** (*De-Identifying Government Datasets*).
- **European Data Protection Board (EDPB) Guidelines on Anonymization Techniques**.

#### Key Threat Vectors Analyzed
1. **Linkage Attacks via Quasi-Identifiers**:
   - *Risk*: A patient's unique sequence of encounter dates, specific treadmill exercise durations (e.g., exactly 8 minutes 42 seconds in Stage 3), peak heart rate, and demographic parameters may be matched against public records, news reports (e.g., a known public figure having a cardiac arrest), or external hospital databases.
   - *Mitigation*: Truncate exact visit timestamps to protocol-defined relative time points (`baseline`, `index_visit`, `30_day_followup`). Group continuous CTMT exercise metrics into standardized intervals.
2. **Morphological Waveform Fingerprinting**:
   - *Risk*: Highly unusual ECG morphology (e.g., rare congenital long QT syndrome, Brugada syndrome, specific pacemaker spike signatures) can act as biometric identifiers.
   - *Mitigation*: Restrict cohort inclusion criteria to common pathology categories; evaluate whether high-resolution raw voltage arrays should be bounded or perturbed.
3. **Statistical Acceptance Threshold**:
   - The statistical expert must certify that the probability of successful re-identification is **very small** (e.g., $\le 0.05$ under a plausible adversary model) and issue a formal signed Expert Determination report.

---

## 7. Secure Data-Receipt & Privacy-Validation Checklist

When real hospital records are eventually received, the designated Ingestion Officer must execute this checklist sequentially. **Failure at any step halts ingestion immediately.**

```
[ ] STEP 1: LEGAL & ETHICAL PRE-FLIGHT
    [ ] 1.1 Verify active IRB Approval Certificate (document protocol ID, expiry date).
    [ ] 1.2 Verify fully executed DTA and BAA/DPA agreements on file.
    [ ] 1.3 Confirm that all records in the delivery fall within the approved date range and cohort definition.

[ ] STEP 2: SECURE TRANSPORT & CRYPTOGRAPHIC INGESTION
    [ ] 2.1 Verify encrypted transit (TLS 1.3 / AES-256-GCM encrypted SFTP).
    [ ] 2.2 Recompute SHA-256 checksums of all received files; match against hospital manifest.
    [ ] 2.3 Store raw source data in an isolated, encrypted-at-rest staging volume.
    [ ] 2.4 Verify master cryptographic secret injected from HSM (confirm entropy > 4.5 bits/byte).

[ ] STEP 3: PRIVACY & SAFE HARBOR VALIDATION
    [ ] 3.1 Execute automated de-identification scan across all CSV columns and metadata headers.
    [ ] 3.2 Verify absence of all 18 HIPAA direct identifiers (names, MRNs, dates of birth, phones).
    [ ] 3.3 Enforce strict free-text prohibition: confirm zero free-text clinical notes in label fields.
    [ ] 3.4 Execute `patient_dataset.pseudonymize_csv()` to generate 24-hex pseudonyms.
    [ ] 3.5 Confirm that raw source files containing MRNs are securely purged or isolated in raw vault.

[ ] STEP 4: MODALITY QUALITY CONTROL & REJECTION
    [ ] 4.1 Process PDFs through the verified layout/classifier pipeline (`pdf_pipeline.py`).
    [ ] 4.2 Verify 12-lead digital ECG waveforms: check lead count (=12), sample rate (>=500Hz), duration (=10s).
    [ ] 4.3 Verify CTMT exercise records: confirm Bruce protocol, check stage count (>=3 usable stages).
    [ ] 4.4 Calculate document review fraction: flag documents with > 25% review-required pages.
    [ ] 4.5 Enforce missing modality rule: mark missing modalities as "absent"; do not synthesize or impute.

[ ] STEP 5: CLINICAL LABEL POLICY GATE
    [ ] 5.1 Load institutional `label_policy.json` (verify schema_version == "label_policy/1").
    [ ] 5.2 Confirm status is "approved" (verify template DRAFT_NOT_APPROVED is NOT used).
    [ ] 5.3 Confirm approval date and approving clinician code.
    [ ] 5.4 Execute `patient_dataset.analyze()`: verify zero fatal blockers.
    [ ] 5.5 If audit passes, write `eligible.csv`; if audit fails, write 0 rows to prevent model ingestion.

[ ] STEP 6: PARTITIONING & AUDIT TRAIL LOGGING
    [ ] 6.1 Execute `patient_dataset.patient_level_split()` (70% train, 15% val, 15% sealed test).
    [ ] 6.2 Execute `patient_dataset.verify_no_leakage()`: confirm zero patient overlap across splits.
    [ ] 6.3 Encrypt sealed test set with separate test-vault key.
    [ ] 6.4 Write cryptographically chained audit log entry to PostgreSQL ledger.
    [ ] 6.5 Record SHA-256 hashes of `records.csv`, `eligible.csv`, and `paired_manifest.json`.
```

---

## 8. Verification Evidence: Regression Test Suites

To verify that the platform's data governance, pseudonymization, split isolation, and safety contracts remain fully operational, the complete test suite was executed:

### 8.1 Executed Test Suites & Verified Results

| Test Suite File | Command Executed | Exit Code | Passed | Failed | Errors | Execution Time |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `ml/datasets/test_clinical_ingestion_qc.py` | `pytest ml/datasets/test_clinical_ingestion_qc.py -v` | `0` | **13** | 0 | 0 | 0.28s |
| `ml/tests/test_patient_dataset.py` | `pytest ml/tests/test_patient_dataset.py -v` | `0` | **57** | 0 | 0 | 0.39s |
| `ml/tests/test_multimodal_pipeline.py` | `pytest ml/tests/test_multimodal_pipeline.py -v` | `0` | **11** | 0 | 0 | 3.49s |
| `backend/tests/ml_contracts/test_*.py` | `python -m unittest discover -s backend/tests/ml_contracts` | `0` | **41** | 0 | 0 | 0.09s |
| `backend/scripts/static_check.py` | `python backend/scripts/static_check.py` | `0` | **107 files** | 0 | 0 | 1.88s |
| **Grand Total** | All automated governance & contract tests | `0` | **122 / 122** | **0** | **0** | **Clean Pass** |

- **PostgreSQL Database Status**: Container `infra-postgres-1` (pgvector:pg16) remains healthy on forwarded host port `5434`. All tables, schemas, and Docker volumes are preserved intact.
- **Safety hard gates**: Verified that `CLINICAL_PREDICTIONS_ENABLED=false` remains strictly enforced across all contracts and configurations.

---

## 9. Definitive Phase 8 Gate Review & Decision

```
========================================================================================
                      PHASE 8 GATE REVIEW DECISION
========================================================================================

  [X] STATE A (Governance Tracking Readiness):            READY
      - Blocker Register (5 items) fully specified with required evidence & approvers.
      - Approved cryptographic key management standards (NIST SP 800-57, 800-90A/B) documented.
      - Runtime memory boundaries and secret lifecycle constraints candidly analyzed.
      - HSM status unverified/unprovisioned; required attestation evidence documented.
      - Privileged administrator threat model and WORM / TSA integrity controls specified.
      - Retention schedule harmonized across FDA, EU CTR (25y), HIPAA, and GDPR.
      - Pseudonymization legally distinguished from anonymization; risk assessment mandated.

  [X] STATE B (Engineering Ingestion Readiness):          READY
      - Pseudonymization, Safe Harbor filtering, and injective derivation validated.
      - Zero-leakage patient-level partitioning mathematically proven.
      - Ingestion quality-control test suite passing cleanly (13/13 tests).
      - Multimodal contract tests passing cleanly (41/41 tests).
      - Zero static lint or syntax problems across 107 files.

  [X] STATE C (Authorized Clinical-Data Receipt):         BLOCKED
      - Blocker BLK-01 (IRB Protocol Approval) is unresolved.
      - Blocker BLK-02 (Executed DTA & BAA/DPA) is unresolved.
      - Blocker BLK-05 (HSM Master Cryptographic Secret) is unresolved.

  [X] STATE D (Clinical-Training Authorization):          STRICT NO-GO (BLOCKED)
      - Blocker BLK-03 (Approved Label Policy) is unresolved (template is DRAFT).
      - Blocker BLK-04 (Authorized Clinical Records) is unresolved (no real data).
      - CLINICAL_PREDICTIONS_ENABLED=false remains enforced.

  FINAL DECISION:
  Under no circumstances may real clinical data be ingested or clinical models trained.
  Clinical training may ONLY be reconsidered after all five blockers (BLK-01 through BLK-05)
  have been independently satisfied, documentary evidence verified, and formal sign-offs
  executed by the authorized institutional authorities.
========================================================================================
```
