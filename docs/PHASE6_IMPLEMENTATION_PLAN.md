# Phase 6 Implementation Plan: ECG-CTMT Multimodal Model Integration & Research Validation

**Document Status**: APPROVED & ACTIVE  
**Date**: October 26, 2026  
**Auditor & Engineer**: Senior ML Engineer, QA Engineer, DevOps Engineer  

---

## 1. Executive Summary & Governance Notice

This document defines the technical execution plan for **Phase 6: ECG-CTMT Multimodal Model Integration and Research Validation**.

### Critical Governance Notice
In strict accordance with project safety guidelines (§1.4, §7.5, §20.5), **supervised clinical model training is blocked** because:
1. The repository contains zero real patient PDFs and zero real clinical waveforms.
2. Clinical label policies remain unfinalized (`docs/label_policy.template.json` is `DRAFT_NOT_APPROVED`).
3. No human-verified ground truth annotations exist (`ml/evaluation/page_labels_draft.csv` is marked `human_verified=false`).

Therefore, all model integration, training, and evaluation in Phase 6 will use a deterministic, reproducible **Synthetic Multimodal Research Benchmark**. All generated artifacts, runs, and checkpoints will be stamped with `research_only=true, clinical_use=false` and tagged `SYNTHETIC_DATA_RESEARCH_BENCHMARK`. Under no circumstances will synthetic benchmark metrics be cited as clinical evidence, and `CLINICAL_PREDICTIONS_ENABLED=false` remains unconditionally active.

---

## 2. Baseline Inventory & Architectural Gaps

| Component | Current State | Target State in Phase 6 |
| :--- | :--- | :--- |
| **ECG Signal Extraction** | Rhythm strip digitizer (`digitize.py`) outputs single-lead mV array at 500 Hz | Formalized 12-lead signal tensor contract `(batch, 12, n_samples)` for 1D deep encoder |
| **ECG 1D Architecture** | `ml/training/ecg_model.py` (ResNet-18 + Attention + Transformer) outputs raw logits | Added `extract_embedding(x)` method returning 256-d latent representations |
| **ECG Encoder Contract** | `backend/app/ml_contracts/ecg_encoder.py` (interfaces only) | Implemented `PyTorchEcgFeatureExtractor` adhering to `EcgEncoder` protocol |
| **CTMT 2D Stage Modeling** | Heuristic triage classifier only | Implemented `CtmtStageModel` with 2D CNN backbone + `BiLSTMAggregator` (128-d output) |
| **CTMT Encoder Contract** | `backend/app/ml_contracts/ctmt_encoder.py` (`MaskedMeanAggregator` only) | Implemented `BiLSTMAggregator` with stage-masking and `Conv2DStageBackbone` |
| **Multimodal Fusion** | `backend/app/ml_contracts/fusion.py` (`FusionHead` protocol only) | Implemented `ConcatenationFusionHead`, `GatedFusionHead`, and `MultimodalPredictor` |
| **Benchmarking Pipeline** | None | Implemented `ml/experiments/multimodal_experiment.py` comparing Unimodal ECG vs Unimodal CTMT vs Multimodal Fusion |
| **Safety & Access Gates** | Enforced at FastAPI and DB level | Hard gate preserved: unvalidated models rejected, unapproved drafts blocked from FHIR |

---

## 3. Detailed Component Architecture

### A. ECG Research Branch (`256-d` embedding)
- **Input Contract**: Shape `(batch, 12, 5000)` representing a 10.0-second 12-lead ECG recording at 500 Hz in millivolts.
- **Backbone**: 1D ResNet-18 with stem conv (`kernel_size=15, stride=2`) followed by 4 residual stages (64, 128, 256, 512 channels).
- **Multiscale Attention**: Squeeze-and-excitation temporal pooling at scales 1, 4, 16.
- **Transformer Encoder**: 2-layer `TransformerEncoder` with `d_model=256`, 8 attention heads, and feedforward dimension 1024.
- **Feature Extraction**: Global adaptive average pooling maps token sequence `(batch, T, 256)` to fixed-dimension latent vector `(batch, 256)`.

### B. CTMT Research Branch (`128-d` embedding)
- **Input Contract**: Ordered `StageSequence` representing exercise phases (`supine`, `standing`, `stage_1` ... `recovery`).
- **Stage Backbone**: 2D CNN mapping image crops `(H, W)` to stage feature vectors `(n_stages, 64)`.
- **Masked BiLSTM Aggregator**: Bidirectional LSTM (`hidden_dim=64`) processing valid stage tokens while ignoring missing/uncertain stages via boolean masking.
- **Output Embedding**: Forward and backward final hidden states concatenated to produce a `128-d` representation.

### C. Multimodal Fusion Heads
1. **Concatenation Fusion (`ConcatenationFusionHead`)**:
   - Concatenates ECG vector (256-d) and CTMT vector (128-d) -> 384-d joint representation.
   - Classification head: `Linear(384, 128) -> ReLU -> Dropout(0.2) -> Linear(128, n_classes)`.
2. **Gated Multimodal Fusion (`GatedFusionHead`)**:
   - Linear projections: `W_e(ecg) -> 128-d`, `W_c(ctmt) -> 128-d`.
   - Modality gate: `alpha = Sigmoid(Linear([h_ecg, h_ctmt]))`.
   - Fused representation: `h = alpha * h_ecg + (1 - alpha) * h_ctmt`.
   - Classification head: `Linear(128, n_classes)`.
3. **Missing Modality Handling (`MultimodalPredictor`)**:
   - ECG-only input: Uses ECG projection head without zero-filling missing CTMT.
   - CTMT-only input: Uses CTMT projection head without zero-filling missing ECG.
   - Paired input: Uses multimodal fusion head.
   - Explicitly populates `modality_mask` in `FusionResult`.

---

## 4. Implementation Steps & Deliverables

1. **Model Contract Extensions**:
   - Update `backend/app/ml_contracts/ecg_encoder.py` with `PyTorchEcgFeatureExtractor`.
   - Update `backend/app/ml_contracts/ctmt_encoder.py` with `BiLSTMAggregator` and `Conv2DStageBackbone`.
   - Update `backend/app/ml_contracts/fusion.py` with `ConcatenationFusionHead`, `GatedFusionHead`, and `MultimodalPredictor`.
2. **Model Implementations in `ml/training/`**:
   - Update `ml/training/ecg_model.py` with `extract_embedding()`.
   - Author `ml/training/ctmt_model.py` with `CtmtStageModel`.
   - Author `ml/training/fusion_model.py` with `MultimodalCardiacModel`.
3. **Research Benchmarking Experiment**:
   - Author `ml/experiments/multimodal_experiment.py` running in `backend/.ml-test-venv`.
   - Enforce patient-level split isolation (zero leakage).
   - Train and compare Unimodal ECG, Unimodal CTMT, and Multimodal Fusion.
   - Log AUROC, Average Precision, F1, Sensitivity, Specificity, and confusion matrices.
4. **Verification & Test Suites**:
   - Author `backend/tests/ml_contracts/test_multimodal_fusion.py`.
   - Author `ml/tests/test_multimodal_pipeline.py`.
   - Run full backend regression suite (155+ passed).
5. **Readiness Report**:
   - Deliver `docs/PHASE6_READINESS_REPORT.md`.
