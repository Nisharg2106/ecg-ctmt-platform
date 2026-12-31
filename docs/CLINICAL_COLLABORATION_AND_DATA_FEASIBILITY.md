# Clinical Collaboration & Data Feasibility Requirements

**Document ID**: `DOC-CLIN-FEASIBILITY-001`  
**Status**: `DRAFT — PROVISIONAL COLLABORATION DOCUMENT (FOR DISCUSSION ONLY)`  
**Platform Version**: `ECG-CTMT Platform v1.0.0-rc1`  
**Date**: October 29, 2026  
**Audience**: Clinical Investigators, Cardiology Collaborators, Hospital Research Officers, IT/PACS Custodians  

---

> [!WARNING]
> **PROVISIONAL STATUS NOTICE**:  
> This document specifies candidate clinical parameters, technical requirements, and study criteria for discussion with potential clinical and hospital research partners. **All specifications, temporal matching windows, inclusion/exclusion criteria, reference standards, and cohort sizes are provisional** and must be reviewed, refined, and formally approved by the partner hospital's clinical research team, Institutional Review Board (IRB), and Data Protection Officer before any data receipt.  
> **No clinical data has been ingested, no hospital access has been granted, and clinical predictions remain strictly disabled (`CLINICAL_PREDICTIONS_ENABLED=false`).**

---

## 1. Clinical Research Objective & Target Definition

### 1.1 Clinical Problem Statement
Coronary artery disease (CAD) resulting in myocardial ischemia remains the leading cause of cardiovascular mortality worldwide. In clinical practice, evaluating patients with suspected CAD typically begins with:
1. **Resting 12-lead ECG**: Widely accessible and inexpensive, but exhibits low sensitivity (~30–50%) for detecting stable obstructive CAD in the absence of prior infarction or acute resting ischemia.
2. **Computerized Treadmill Exercise Testing (CTMT / Bruce Protocol)**: Stresses the cardiovascular system to provoke inducible ischemia. However, standard exercise ECG demonstrates only moderate diagnostic sensitivity (~65–70%) and specificity (~75–80%). Diagnostic accuracy is frequently degraded by non-diagnostic submaximal workloads, non-ischemic ST-T abnormalities (e.g., early repolarization, digitalis effect, left ventricular strain), or subjective manual measurements of ST depression.

### 1.2 Primary Clinical Research Objective
**Primary Objective**: To evaluate whether a deep-learning multimodal fusion model combining baseline resting 12-lead digital ECG waveforms with multi-stage computerized treadmill exercise test (CTMT) sequence recordings provides statistically superior diagnostic accuracy for detecting **inducible myocardial ischemia / significant obstructive CAD** compared to:
- A unimodal 1D deep-learning baseline evaluated solely on the resting 12-lead ECG.
- A unimodal 2D-temporal deep-learning baseline evaluated solely on the CTMT exercise stage sequence.
- Standard clinical score baselines (e.g., Duke Treadmill Score, visual ST-segment depression criteria).

---

## 2. Required Data Modalities & Technical Specifications (Provisional)

```mermaid
flowchart TD
    subgraph Hospital PACS & Cardiology Systems
        ECG_RAW["Modality 1: 12-Lead Resting ECG\n(XML, DICOM-ECG, raw voltage)"]
        CTMT_RAW["Modality 2: Computerized Treadmill Test\n(Bruce Stages, ST logs, rhythm strips)"]
        REF_RAW["Diagnostic Reference Standard\n(Angiography, SPECT, or Adjudication)"]
    end

    subgraph Validation & Ingestion Gateway
        V_ECG["ECG Quality Check\n(12 leads, >=500Hz, 10s, 0 flatline)"]
        V_CTMT["CTMT Quality Check\n(>=3 verified Bruce stages, ST tables)"]
        V_LINK["Index Temporal Pairing\n(<= 24-48 hours window)"]
    end

    ECG_RAW --> V_ECG
    CTMT_RAW --> V_CTMT
    V_ECG --> V_LINK
    V_CTMT --> V_LINK
    REF_RAW --> V_LINK
    V_LINK --> ELIGIBLE["Eligible Multimodal Cohort (eligible.csv)"]
```

### 2.1 Modality 1: 12-Lead Resting Digital ECG

| Technical Parameter | Provisional Specification | Clinical Rationale / Quality Threshold |
| :--- | :--- | :--- |
| **Native Format** | XML (HL7 aECG / FDA XML), DICOM-ECG (Supplement 30), or uncompressed voltage arrays ($\mu\text{V}$). | Paper PDFs with rasterized background grids introduce optical distortion, non-linear skew, and OCR noise. Native digital voltage arrays preserve exact high-frequency QRS morphology. |
| **Sampling Frequency** | Minimum $500\text{ Hz}$ (or $1,000\text{ Hz}$ resampled to $500\text{ Hz}$ via anti-aliasing polyphase filter). | $500\text{ Hz}$ resolves $2\text{ ms}$ intervals, necessary for subtle Q-wave, J-point, and high-frequency QRS analysis. |
| **Duration** | Exactly $10.0\text{ seconds}$ ($5,000$ discrete samples per lead). | Standard clinical diagnostic 12-lead acquisition duration. |
| **Lead Set** | Standard 12 leads: I, II, III, aVR, aVL, aVF, V1, V2, V3, V4, V5, V6. | Full anatomical coverage (inferior, lateral, anterior, septal). Incomplete lead sets ($<12$) are excluded. |
| **Amplitude Scale** | Calibrated in millivolts ($\text{mV}$); standard $10\text{ mm/mV}$ ($0.1\text{ mV/mm}$). | Baseline drift filter ($0.05\text{ Hz}$ high-pass) and AC interference filter ($50/60\text{ Hz}$ notch) must preserve ST-segment fidelity. |
| **Signal Quality Gates** | Zero lead disconnection, zero flatline $>2.0\text{ s}$, zero digitizer saturation/clipping. | Artifact-laden waveforms trigger an automated review flag or immediate exclusion. |

### 2.2 Modality 2: Computerized Treadmill Test (CTMT)

| Technical Parameter | Provisional Specification | Clinical Rationale / Quality Threshold |
| :--- | :--- | :--- |
| **Stress Protocol** | Standard Bruce Protocol or Modified Bruce Protocol. | Standardized workload progression with validated metabolic equivalent (MET) stages. |
| **Stage Captures** | Sequential recording of: Pre-exercise resting baseline (supine/standing), intermediate exercise stages (Stage 1..N), peak exercise, and recovery (1 min, 3 min, 5 min). | Ischemic ST depression and ventricular arrhythmias frequently manifest or persist into early recovery (1–3 minutes post-exercise). |
| **Minimum Usable Stages** | Minimum of $3$ verified sequential stages (e.g., baseline, $\ge 1$ exercise stage, and recovery). | Encounters with $<3$ stages (e.g., aborted before completing Stage 1) lack dynamic workload comparison. |
| **Hemodynamic Telemetry** | Stage-by-stage heart rate (HR), blood pressure (BP), rate-pressure product (RPP), workload (METs), treadmill speed (mph/kph), and grade (% elevation). | Hemodynamic response provides vital clinical context for chronotropic incompetence and exercise capacity. |
| **Data Format** | Digital telemetry files or high-resolution PDF stage reports containing 12-lead rhythm strips and ST-segment trend tables. | Must have page manifest extraction identifying summary tables, stage capture strips, and ST-segment trends. |

---

## 3. Patient-Level Pairing & Temporal Matching Window (Provisional)

1. **Injective Encounter Linking**:
   - Pairing between ECG, CTMT, and clinical outcomes exists **exclusively through the hospital-supplied mapping** (`hospital_reference_key`, `encounter_ref`).
   - Pairing is never inferred from filename similarity, chronological proximity guessing, visual similarity, or stage count.
2. **Provisional Temporal Proximity Window**:
   - *Index Episode Window*: The resting 12-lead ECG and CTMT must be acquired within **$\le 24\text{ to }48\text{ hours}$** of each other during the same diagnostic evaluation.
   - *Rationale*: A resting ECG acquired months prior to an exercise test may reflect a different clinical state (e.g., interval myocardial infarction, progressive ischemia, or medical therapy adjustment with beta-blockers/calcium channel blockers).
3. **Multi-Encounter Handling**:
   - If a patient underwent multiple evaluations over time, all encounters from that patient are transitively linked via union-find and bound strictly to a single train, validation, or test partition.

---

## 4. Candidate Inclusion and Exclusion Criteria (Provisional)

```mermaid
flowchart TD
    ALL["Adult Patients Referred for CTMT & Resting 12-Lead ECG"] --> CHK1{"Baseline Exclusions:\n- Baseline LBBB / Ventricular Pacing?\n- Resting ST Depression > 1.0 mm?\n- Acute Unstable Coronary Syndrome?"}
    CHK1 -- Yes --> EXCLUDE1["Excluded: Confounded Baseline ECG"]
    CHK1 -- No --> CHK2{"Quality & Performance Exclusions:\n- Bruce Protocol Stage < 1 completed?\n- Submaximal HR < 85% without ischemia?\n- Severe Motion Artifact > 50%?"}
    CHK2 -- Yes --> EXCLUDE2["Excluded: Inadequate Test Effort / Artifact"]
    CHK2 -- No --> CHK3{"Reference Standard Verified:\n- Invasive Angiography (ICA / FFR)\n- Non-Invasive SPECT / Stress Echo\n- Consensus Clinical Adjudication"}
    CHK3 -- No --> EXCLUDE3["Excluded: Unverified Diagnostic Outcome"]
    CHK3 -- Yes --> INCLUDED["Included in Research Study Cohort"]
```

### 4.1 Provisional Inclusion Criteria
1. Adult patients ($\ge 18$ years of age).
2. Referred for diagnostic evaluation of suspected stable coronary artery disease, exertional chest pain, dyspnea on exertion, or intermediate pre-test risk.
3. Completed both a resting 12-lead ECG and a computerized treadmill test within the designated temporal matching window ($\le 24\text{--}48\text{ hours}$).
4. Presence of an independently verified diagnostic reference standard (invasive angiography, functional imaging, or 30-day clinical outcome adjudication).

### 4.2 Provisional Exclusion Criteria
1. **Confounded Baseline Electrocardiogram**:
   - Pre-existing Left Bundle Branch Block (LBBB) or Wolff-Parkinson-White (WPW) pre-excitation (precludes standard exercise ST-segment analysis).
   - Ventricular paced rhythm.
   - Significant baseline ST-segment depression ($>1.0\text{ mm}$ at rest) secondary to severe left ventricular hypertrophy (LVH), digitalis effect, or electrolyte imbalance.
2. **High-Risk Unstable Presentation**:
   - Ongoing acute coronary syndrome (ACS) or acute myocardial infarction requiring emergent catheterization without exercise testing.
   - Severe symptomatic aortic stenosis or high-risk cardiac arrhythmia (hemodynamically unstable ventricular tachycardia).
3. **Submaximal / Non-Diagnostic Effort**:
   - Treadmill test terminated early for non-cardiac reasons (orthopedic limitation, peripheral vascular claudication, patient uncooperativeness) with peak heart rate $<85\%$ of age-predicted maximum ($220 - \text{age}$) AND absence of ischemic ST changes.
4. **Technical Inadequacy**:
   - Severe baseline drift or motion artifact rendering $\ge 50\%$ of ECG complexes unreadable.
   - Missing either resting ECG or CTMT exercise captures.

---

## 5. Candidate Diagnostic Reference Standards & Clinical Adjudication

Determining whether myocardial ischemia / CAD is truly present requires an objective, verifiable reference standard. Three candidate reference standard options are proposed for clinical discussion:

| Reference Standard Option | Diagnostic Definition & Threshold | Clinical Strengths & Limitations | Recommended Study Role |
| :--- | :--- | :--- | :--- |
| **Option A: Invasive Coronary Angiography (ICA) + Physiology (Gold Standard)** | $\ge 70\%$ luminal diameter stenosis in $\ge 1$ major epicardial coronary artery ($\ge 50\%$ in Left Main), OR Fractional Flow Reserve (FFR) $\le 0.80$ / iFR $\le 0.89$. | **Strengths**: Definitive anatomical and physiological gold standard.<br>**Limitations**: Subject to referral bias (only high-risk patients proceed to catheterization; catheterization rate often $<30\%$ in stress test cohorts). | **Primary Reference Standard** for the angiographic subgroup. |
| **Option B: Non-Invasive Functional Imaging** | Myocardial Perfusion Imaging (SPECT / PET) or Stress Echocardiography demonstrating reversible regional ischemia (stress-induced perfusion defect or new regional wall motion abnormality). | **Strengths**: Broad clinical availability; validates inducible functional ischemia without invasive risks.<br>**Limitations**: Inter-reader variability in wall motion scoring; radiation exposure for SPECT. | **Secondary Reference Standard** for non-catheterized cohorts. |
| **Option C: Blinded Consensus Clinical Adjudication** | Review by a panel of two independent board-certified cardiologists with third-party arbitrator consensus, integrating clinical presentation, exercise telemetry, cardiac biomarkers (hs-cTn), and 30-day Major Adverse Cardiac Events (MACE). | **Strengths**: Applicable across the entire consecutive outpatient cohort; reflects real-world clinical judgment.<br>**Limitations**: Inherently subjective; requires formal measurement of inter-rater agreement (Cohen's $\kappa$). | **Cohort-Wide Reference Standard** for comprehensive consecutive cohorts. |

### 5.1 Clinical Adjudication Protocol
If Option C is utilized:
1. **Blinding**: Adjudicators must remain strictly blinded to all deep-learning model predictions, experimental embeddings, and research outputs.
2. **Independent Review**: Cardiologist 1 and Cardiologist 2 independently review patient records and record binary outcomes (`ischemia_present`, `ischemia_absent`, or `indeterminate`).
3. **Arbitration**: In cases of discordance, a third senior cardiologist reviews the case. The majority consensus ($2\text{ of }3$) determines the reference label.
4. **Inter-Rater Reliability**: Cohen's $\kappa$ (two raters) or Fleiss' $\kappa$ (three raters) must be computed and reported in all study publications.

---

## 6. Expected Data-Quality Issues & Missing-Modality Scenarios

| Data Quality Scenario | Clinical Manifestation | Engineering / Pipeline Handling |
| :--- | :--- | :--- |
| **Exercise Motion Artifact** | High-frequency skeletal muscle noise during vigorous running; erratic baseline wander from hyperventilation. | Bandpass polyphase filtering ($0.5\text{--}40\text{ Hz}$); automated Signal-to-Noise Ratio (SNR) estimation; flag encounters with $>25\%$ review-required pages. |
| **Early Test Termination** | Patient stops at Stage 1 or 2 due to leg fatigue or shortness of breath. | Dynamic stage masking via `MaskedBiLSTMAggregator`; valid stages processed; unreached stages masked (not zero-filled). |
| **Sweat / Lead Disconnection** | Sudden baseline jump or $0\text{ mV}$ flatline in limb/chest leads during peak exertion. | Lead saturation check ($>2.0\text{ s}$ clipping triggers artifact flag); lead-loss detection. |
| **Missing ECG Waveform** | Hospital PACS has CTMT report, but resting digital ECG was recorded on a standalone machine not networked to PACS. | Modality tracked as `ecg: "absent"`, `paired: false`. Handled via unimodal CTMT fallback. **Never imputed**. |
| **Missing CTMT Record** | Patient underwent resting ECG, but treadmill test was cancelled, rescheduled, or substituted with pharmacologic echo. | Modality tracked as `ctmt: "absent"`, `paired: false`. Handled via unimodal ECG fallback. **Never imputed**. |

---

## 7. Actionable Questionnaires for Hospital Collaborators

These structured questions are prepared for the initial multidisciplinary meeting with the clinical contact and hospital department heads:

### 7.1 For the Cardiology Clinical Research Team
1. **Diagnostic Target Alignment**: Does the clinical team agree with defining the primary endpoint as *inducible myocardial ischemia* (combining angiographic stenosis $\ge 70\%$, FFR $\le 0.80$, or reversible SPECT/stress echo perfusion defects)?
2. **Medication Withholding**: What is the hospital's standard protocol regarding beta-blocker and anti-anginal medication withholding prior to treadmill testing (e.g., held for 24–48 hours vs. continued)? How will medication status be extracted from the EHR?
3. **Temporal Window**: Is the proposed $\le 24\text{--}48\text{ hour}$ matching window between resting ECG and treadmill testing compatible with outpatient clinic workflow, or are resting ECGs commonly performed up to 7–14 days prior?
4. **Adjudication Feasibility**: Are two board-certified cardiologists available to participate in blinded consensus adjudication for cases without invasive catheterization?

### 7.2 For the Institutional Ethics Committee / IRB
1. **Review Classification**: Does the proposed secondary research on de-identified resting ECGs and treadmill test records qualify for an Expedited Review or an Institutional Waiver of Informed Consent under 45 CFR § 46.116?
2. **Historical vs. Prospective Data**: What are the specific requirements for utilizing retrospective historical cohorts (e.g., past 3–5 years) versus prospectively accrued consecutive patients?
3. **Re-Identification Restrictions**: Does the hospital IRB impose specific cohort size floors (e.g., minimum cell counts $\ge 10$) or geographic masking restrictions?

### 7.3 For the Hospital Privacy & Legal Officers
1. **Agreement Templates**: Does the institution require the use of its proprietary Data Transfer Agreement (DTA) template, or can the platform's standardized research DTA be submitted for legal review?
2. **HIPAA / GDPR Alignment**: Does the institution operate under HIPAA (US), GDPR (EU), or regional health data statutes? What are the specific requirements for institutional key custody?
3. **Cloud Processing Restrictions**: Does institutional policy permit processing de-identified research records in an encrypted cloud enclave (e.g., AWS/GCP/Azure with BAA), or must all ingestion occur strictly on-premises behind the hospital firewall?

### 7.4 For the Hospital IT, EHR & PACS Custodians
1. **Digital ECG Export**: What vendor system manages the resting 12-lead ECGs (e.g., GE MUSE, Philips IntelliSpace, Mortara, Nihon Kohden)? Can native digital vector files (XML or DICOM-ECG) be exported in batch, or are only scanned PDFs archived?
2. **Treadmill System Export**: What system records the treadmill exercise tests (e.g., GE CASE, Welch Allyn, Quinton, Schiller)? Can raw multi-stage telemetry and hemodynamic metrics be exported as structured CSV/JSON, or are they embedded within multi-page PDF reports?
3. **Data Transfer Infrastructure**: Can an automated, encrypted SFTP tunnel or dedicated S3/GCS bucket be established for secure transmission, accompanied by cryptographic SHA-256 manifest files?

---

## 8. Required Documentary Approvals & Blocker Traceability

No clinical data can be transferred or processed until the following chain of documentary evidence is complete, directly aligning with the **Phase 8 Blocker Register**:

```mermaid
flowchart LR
    BLK01["BLK-01: IRB Approval Certificate\n(Signed Protocol ID)"] --> BLK02["BLK-02: Executed DTA & BAA\n(Signed Legal Contracts)"]
    BLK02 --> BLK03["BLK-03: Approved Label Policy\n(Signed label_policy/1 by Lead Clinician)"]
    BLK03 --> BLK05["BLK-05: HSM Master Key\n(CISO Certified FIPS 140-3)"]
    BLK05 --> BLK04["BLK-04: Authorized Data Access\n(Signed PACS Export Manifest)"]
    BLK04 --> PROCEED["Authorized Clinical Data Receipt (State C)"]
```

---

## 9. Conclusion & Discussion Next Steps

This document serves as the formal technical and clinical foundation for engagement with the clinical partner. The designated next steps are:
1. Schedule a technical discovery session with the Lead Cardiologist and PACS Administrator.
2. Review and adjust provisional parameters (temporal window, reference standard, inclusion criteria) based on hospital clinical practice.
3. Submit the study protocol and data governance plan to the Hospital IRB for ethics review.
