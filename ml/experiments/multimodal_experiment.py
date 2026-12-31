"""
Multimodal ECG-CTMT Research Experiment and Benchmarking Pipeline — §7.4 / §7.5.

Compares:
  1. Unimodal ECG Model (1D ResNet-18 + Multiscale Attention + Transformer -> 256-d)
  2. Unimodal CTMT Model (2D CNN Stage Feature Extractor + Masked BiLSTM -> 128-d)
  3. Multimodal Concatenation Fusion Head (384-d -> MLP -> Logits)
  4. Multimodal Gated Cross-Modality Fusion Head (Sigmoid Gated -> Logits)

Benchmarked on the Synthetic Multimodal Research Benchmark with strict
patient-level split isolation (zero data leakage across splits).
Supports multi-seed stability evaluation (seeds 42, 123, 999) and
validation-based threshold calibration.
All outputs tagged research_only=True, clinical_use=False.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

# Add ml/training and ml/datasets to sys.path
root_dir = Path(__file__).resolve().parent.parent
training_dir = root_dir / "training"
datasets_dir = root_dir / "datasets"

for d in (root_dir, training_dir, datasets_dir):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

from ctmt_model import CtmtStageModel
from ecg_model import EcgMultiLabelClassifier
from fusion_model import ConcatenationFusionHead, GatedFusionHead, MultimodalCardiacModel

CLASSES = [
    "sinus_rhythm_normal",
    "myocardial_infarction",
    "st_t_changes",
    "conduction_disturbance",
    "hypertrophy",
]
N_CLASSES = len(CLASSES)


# ---------------------------------------------------------------------------
# Statistical Confidence Interval (Wilson Score)
# ---------------------------------------------------------------------------


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n <= 0:
        return None
    p = k / n
    d = 1.0 + z * z / n
    c = (p + z * z / (2.0 * n)) / d
    h = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))


# ---------------------------------------------------------------------------
# Synthetic Multimodal Research Dataset
# ---------------------------------------------------------------------------


@dataclass
class MultimodalEncounter:
    encounter_id: str
    patient_id: str
    ecg_signal: np.ndarray  # (12, 1000)
    ctmt_stages: np.ndarray  # (max_stages, 1, 32, 32)
    ctmt_mask: np.ndarray  # (max_stages,) bool
    labels: np.ndarray  # (n_classes,) float32


def generate_synthetic_multimodal_corpus(
    n_patients: int = 80,
    encounters_per_patient: int = 2,
    max_stages: int = 5,
    seed: int = 42,
) -> list[MultimodalEncounter]:
    """
    Generates a deterministic synthetic paired corpus with patient IDs,
    12-lead ECG waveforms, and multi-stage CTMT exercise crops.
    """
    rng = np.random.RandomState(seed)
    encounters: list[MultimodalEncounter] = []

    for p_idx in range(n_patients):
        patient_id = f"PAT_{p_idx + 1:04d}"
        # Patient-level baseline risk profile
        patient_risk = rng.uniform(0.1, 0.9)

        for enc_idx in range(encounters_per_patient):
            encounter_id = f"ENC_{p_idx + 1:04d}_{enc_idx + 1:02d}"

            # Label assignment with clinical consistency
            labels = np.zeros(N_CLASSES, dtype=np.float32)
            if patient_risk < 0.35:
                labels[0] = 1.0  # Normal sinus rhythm
            else:
                # Pathologies
                if rng.rand() < 0.45:
                    labels[1] = 1.0  # Myocardial Infarction
                if rng.rand() < 0.60:
                    labels[2] = 1.0  # ST-T Changes
                if rng.rand() < 0.35:
                    labels[3] = 1.0  # Conduction Disturbance
                if rng.rand() < 0.30:
                    labels[4] = 1.0  # Hypertrophy

                # If no pathology triggered, assign normal
                if labels[1:].sum() == 0:
                    labels[0] = 1.0

            # 1. Generate 12-lead ECG waveform (12 leads, 1000 time steps)
            t = np.linspace(0, 10, 1000)
            ecg = np.zeros((12, 1000), dtype=np.float32)
            # Base rhythm
            freq = 1.2 if labels[0] == 1.0 else 1.5  # higher HR in pathology
            for lead in range(12):
                baseline = 0.5 * np.sin(2 * np.pi * freq * t + lead * 0.2)
                # QRS spike approximation
                qrs = np.exp(-((((t * freq) % 1.0) - 0.2) ** 2) / 0.001) * (1.5 if lead in (1, 7, 8) else 1.0)
                # Pathology signals
                if labels[1] == 1.0:  # MI: deep Q / elevated ST in anterior leads
                    baseline += 0.4 * np.exp(-((((t * freq) % 1.0) - 0.28) ** 2) / 0.005)
                if labels[2] == 1.0:  # ST-T changes: inverted T-wave
                    baseline -= 0.3 * np.exp(-((((t * freq) % 1.0) - 0.4) ** 2) / 0.01)

                noise = rng.normal(0, 0.05, 1000)
                ecg[lead] = (baseline + qrs + noise).astype(np.float32)

            # 2. Generate CTMT Stage Sequence (up to max_stages)
            n_valid_stages = rng.randint(2, max_stages + 1)
            ctmt_stages = np.zeros((max_stages, 1, 32, 32), dtype=np.float32)
            ctmt_mask = np.zeros(max_stages, dtype=bool)

            for s in range(n_valid_stages):
                ctmt_mask[s] = True
                # Stage intensity rises with exercise stage
                stage_workload = (s + 1) / max_stages
                base_img = np.full((32, 32), 0.2 * stage_workload, dtype=np.float32)
                # If ST-T ischemia, introduce depression pattern in later stages
                if labels[2] == 1.0 and s >= 2:
                    base_img[10:22, 10:22] += 0.5 * (s / max_stages)
                if labels[1] == 1.0 and s >= 1:
                    base_img[12:20, 12:20] -= 0.3

                noise_img = rng.normal(0, 0.05, (32, 32))
                ctmt_stages[s, 0] = np.clip(base_img + noise_img, 0.0, 1.0).astype(np.float32)

            encounters.append(
                MultimodalEncounter(
                    encounter_id=encounter_id,
                    patient_id=patient_id,
                    ecg_signal=ecg,
                    ctmt_stages=ctmt_stages,
                    ctmt_mask=ctmt_mask,
                    labels=labels,
                )
            )

    return encounters


def assert_zero_patient_leakage(
    train_encs: list[MultimodalEncounter],
    val_encs: list[MultimodalEncounter],
    test_encs: list[MultimodalEncounter],
) -> dict[str, Any]:
    """
    Programmatic audit verifying strict patient-level partition isolation.
    Guarantees no patient, encounter, or stage crop appears across splits.
    """
    train_patients = {e.patient_id for e in train_encs}
    val_patients = {e.patient_id for e in val_encs}
    test_patients = {e.patient_id for e in test_encs}

    train_enc_ids = {e.encounter_id for e in train_encs}
    val_enc_ids = {e.encounter_id for e in val_encs}
    test_enc_ids = {e.encounter_id for e in test_encs}

    leak_train_val = train_patients & val_patients
    leak_train_test = train_patients & test_patients
    leak_val_test = val_patients & test_patients

    leak_enc_train_val = train_enc_ids & val_enc_ids
    leak_enc_train_test = train_enc_ids & test_enc_ids
    leak_enc_val_test = val_enc_ids & test_enc_ids

    assert len(leak_train_val) == 0, f"Patient leakage between Train and Val: {leak_train_val}"
    assert len(leak_train_test) == 0, f"Patient leakage between Train and Test: {leak_train_test}"
    assert len(leak_val_test) == 0, f"Patient leakage between Val and Test: {leak_val_test}"

    assert len(leak_enc_train_val) == 0, f"Encounter leakage between Train and Val: {leak_enc_train_val}"
    assert len(leak_enc_train_test) == 0, f"Encounter leakage between Train and Test: {leak_enc_train_test}"
    assert len(leak_enc_val_test) == 0, f"Encounter leakage between Val and Test: {leak_enc_val_test}"

    audit_summary = {
        "verified_zero_leakage": True,
        "n_train_patients": len(train_patients),
        "n_val_patients": len(val_patients),
        "n_test_patients": len(test_patients),
        "n_train_encounters": len(train_encs),
        "n_val_encounters": len(val_encs),
        "n_test_encounters": len(test_encs),
        "overlap_train_val": list(leak_train_val),
        "overlap_train_test": list(leak_train_test),
        "overlap_val_test": list(leak_val_test),
    }
    return audit_summary


def patient_level_split(
    encounters: list[MultimodalEncounter],
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    seed: int = 42,
) -> tuple[list[MultimodalEncounter], list[MultimodalEncounter], list[MultimodalEncounter]]:
    """
    Splits encounters strictly by patient_id with zero patient leakage.
    """
    unique_patients = sorted(list({e.patient_id for e in encounters}))
    rng = random.Random(seed)
    rng.shuffle(unique_patients)

    n_total = len(unique_patients)
    n_train = int(n_total * train_ratio)
    n_val = int(n_total * val_ratio)

    train_patients = set(unique_patients[:n_train])
    val_patients = set(unique_patients[n_train : n_train + n_val])
    test_patients = set(unique_patients[n_train + n_val :])

    train_encs = [e for e in encounters if e.patient_id in train_patients]
    val_encs = [e for e in encounters if e.patient_id in val_patients]
    test_encs = [e for e in encounters if e.patient_id in test_patients]

    assert_zero_patient_leakage(train_encs, val_encs, test_encs)
    return train_encs, val_encs, test_encs


class TorchMultimodalDataset(Dataset):
    def __init__(self, encounters: list[MultimodalEncounter]) -> None:
        self.encounters = encounters

    def __len__(self) -> int:
        return len(self.encounters)

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor]:
        enc = self.encounters[idx]
        return {
            "encounter_id": enc.encounter_id,
            "patient_id": enc.patient_id,
            "ecg": torch.from_numpy(enc.ecg_signal).float(),
            "ctmt": torch.from_numpy(enc.ctmt_stages).float(),
            "mask": torch.from_numpy(enc.ctmt_mask).bool(),
            "labels": torch.from_numpy(enc.labels).float(),
        }


# ---------------------------------------------------------------------------
# Training & Evaluation Helpers
# ---------------------------------------------------------------------------


def train_epoch(
    model: nn.Module,
    loader: DataLoader,
    optimizer: torch.optim.Optimizer,
    criterion: nn.Module,
    modality_mode: str = "paired",  # "paired", "ecg_only", "ctmt_only"
) -> float:
    model.train()
    total_loss = 0.0
    for batch in loader:
        optimizer.zero_grad()
        labels = batch["labels"]

        if modality_mode == "ecg_only":
            if isinstance(model, EcgMultiLabelClassifier):
                logits = model(batch["ecg"])
            else:
                out = model(ecg_signals=batch["ecg"])
                logits = out["logits"]
        elif modality_mode == "ctmt_only":
            if isinstance(model, CtmtStageModel):
                logits = model(batch["ctmt"], mask=batch["mask"])
            else:
                out = model(ctmt_stages=batch["ctmt"], ctmt_mask=batch["mask"])
                logits = out["logits"]
        else:  # paired
            out = model(
                ecg_signals=batch["ecg"],
                ctmt_stages=batch["ctmt"],
                ctmt_mask=batch["mask"],
            )
            logits = out["logits"]

        loss = criterion(logits, labels)
        loss.backward()
        optimizer.step()
        total_loss += loss.item() * labels.size(0)

    return total_loss / len(loader.dataset)


def evaluate_model(
    model: nn.Module,
    loader: DataLoader,
    modality_mode: str = "paired",
) -> tuple[np.ndarray, np.ndarray]:
    model.eval()
    all_probs: list[np.ndarray] = []
    all_targets: list[np.ndarray] = []

    with torch.no_grad():
        for batch in loader:
            labels = batch["labels"].numpy()

            if modality_mode == "ecg_only":
                if isinstance(model, EcgMultiLabelClassifier):
                    logits = model(batch["ecg"])
                else:
                    logits = model(ecg_signals=batch["ecg"])["logits"]
            elif modality_mode == "ctmt_only":
                if isinstance(model, CtmtStageModel):
                    logits = model(batch["ctmt"], mask=batch["mask"])
                else:
                    logits = model(ctmt_stages=batch["ctmt"], ctmt_mask=batch["mask"])["logits"]
            else:
                logits = model(
                    ecg_signals=batch["ecg"],
                    ctmt_stages=batch["ctmt"],
                    ctmt_mask=batch["mask"],
                )["logits"]

            probs = torch.sigmoid(logits).cpu().numpy()
            all_probs.append(probs)
            all_targets.append(labels)

    return np.vstack(all_probs), np.vstack(all_targets)


# ---------------------------------------------------------------------------
# Validation-Based Threshold Selection
# ---------------------------------------------------------------------------


def calibrate_thresholds_on_validation(
    y_true_val: np.ndarray,
    y_prob_val: np.ndarray,
    classes: list[str] = CLASSES,
) -> dict[str, float]:
    """
    Selects optimal binary decision thresholds per class exclusively on the
    VALIDATION split to maximize per-class F1. Frozen before test evaluation.
    """
    n_classes = len(classes)
    calibrated_thresholds: dict[str, float] = {}
    candidate_thresholds = np.linspace(0.10, 0.90, 17)  # 0.10, 0.15, ..., 0.90

    for c in range(n_classes):
        yt = y_true_val[:, c]
        yp = y_prob_val[:, c]

        # If all negative or all positive in validation set, default to 0.5
        if yt.sum() == 0 or yt.sum() == len(yt):
            calibrated_thresholds[classes[c]] = 0.50
            continue

        best_th = 0.50
        best_f1 = -1.0
        for th in candidate_thresholds:
            y_pred_th = (yp >= th).astype(int)
            f1_candidate = float(f1_score(yt, y_pred_th, zero_division=0))
            if f1_candidate > best_f1:
                best_f1 = f1_candidate
                best_th = round(float(th), 2)

        calibrated_thresholds[classes[c]] = best_th

    return calibrated_thresholds


class IncomparableEvaluationError(ValueError):
    """Raised when attempting to compare two evaluations that evaluated different class sets."""
    pass


def assert_comparable_evaluations(
    metrics_a: dict[str, Any],
    metrics_b: dict[str, Any],
    model_a_name: str = "Model A",
    model_b_name: str = "Model B",
) -> dict[str, Any]:
    """
    Verifies that two model evaluation results evaluated strictly identical class sets.
    Prevents silent comparison of evaluations where one omitted undefined or rare classes.
    """
    supp_a = metrics_a.get("macro_auroc_support") or {}
    supp_b = metrics_b.get("macro_auroc_support") or {}

    omitted_a = set(supp_a.get("omitted_classes", []))
    omitted_b = set(supp_b.get("omitted_classes", []))

    if omitted_a != omitted_b:
        diff_a = omitted_a - omitted_b
        diff_b = omitted_b - omitted_a
        raise IncomparableEvaluationError(
            f"Cannot compare {model_a_name} and {model_b_name}: evaluated class sets differ. "
            f"{model_a_name} omitted {sorted(list(diff_a)) if diff_a else 'none'}; "
            f"{model_b_name} omitted {sorted(list(diff_b)) if diff_b else 'none'}."
        )

    return {
        "comparable": True,
        "classes_evaluated": supp_a.get("classes_evaluated"),
        "omitted_classes": sorted(list(omitted_a)),
    }


def compute_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    thresholds: float | dict[str, float] = 0.5,
    classes: list[str] | None = None,
) -> dict[str, Any]:
    """
    Computes per-class and macro metrics.
    Thresholds can be a fixed float (e.g. 0.5) or a class-to-threshold mapping
    selected on validation data.
    """
    n_samples, n_classes = y_true.shape
    class_names = classes or CLASSES
    if len(class_names) != n_classes:
        raise ValueError(
            f"Length of classes ({len(class_names)}) does not match y_true columns ({n_classes})"
        )

    per_class = {}
    macro_auroc_list = []
    macro_ap_list = []
    macro_f1_list = []
    macro_prec_list = []
    macro_rec_list = []

    for c in range(n_classes):
        class_name = class_names[c]
        yt = y_true[:, c]
        yp = y_prob[:, c]

        # Determine threshold
        if isinstance(thresholds, dict):
            th = thresholds.get(class_name, 0.50)
        else:
            th = float(thresholds)

        y_bin = (yp >= th).astype(int)

        # Check positive/negative representation and sample support
        pos_count = int((yt == 1).sum())
        neg_count = int((yt == 0).sum())
        total_count = len(yt)
        has_pos = bool(pos_count > 0)
        has_neg = bool(neg_count > 0)
        is_defined = has_pos and has_neg

        if is_defined:
            auroc = float(roc_auc_score(yt, yp))
            ap = float(average_precision_score(yt, yp))
            macro_auroc_list.append(auroc)
            macro_ap_list.append(ap)
            undefined_reason = None
        else:
            auroc = None
            ap = None
            undefined_reason = "no_positive_samples" if not has_pos else "no_negative_samples"

        # Precision, Recall, F1
        prec = float(precision_score(yt, y_bin, zero_division=0))
        rec = float(recall_score(yt, y_bin, zero_division=0))
        f1 = float(f1_score(yt, y_bin, zero_division=0))

        macro_f1_list.append(f1)
        macro_prec_list.append(prec)
        macro_rec_list.append(rec)

        # Confusion Matrix
        tp = int(((yt == 1) & (y_bin == 1)).sum())
        tn = int(((yt == 0) & (y_bin == 0)).sum())
        fp = int(((yt == 0) & (y_bin == 1)).sum())
        fn = int(((yt == 1) & (y_bin == 0)).sum())

        sens = float(tp / pos_count) if pos_count > 0 else None
        spec = float(tn / neg_count) if neg_count > 0 else None

        sens_ci = wilson_interval(tp, pos_count) if pos_count > 0 else None
        spec_ci = wilson_interval(tn, neg_count) if neg_count > 0 else None

        per_class[class_name] = {
            "threshold_used": th,
            "support_pos": pos_count,
            "support_neg": neg_count,
            "support_total": total_count,
            "metrics_defined": {"auroc": is_defined, "pr_auc": is_defined},
            "undefined_reason": undefined_reason,
            "auroc": round(auroc, 4) if auroc is not None else None,
            "pr_auc": round(ap, 4) if ap is not None else None,
            "f1": round(f1, 4),
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "sensitivity": round(sens, 4) if sens is not None else None,
            "sensitivity_ci95": sens_ci,
            "specificity": round(spec, 4) if spec is not None else None,
            "specificity_ci95": spec_ci,
            "confusion_matrix": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        }

    macro_auroc = round(float(np.mean(macro_auroc_list)), 4) if macro_auroc_list else None
    macro_ap = round(float(np.mean(macro_ap_list)), 4) if macro_ap_list else None
    macro_f1 = round(float(np.mean(macro_f1_list)), 4) if macro_f1_list else None
    macro_prec = round(float(np.mean(macro_prec_list)), 4) if macro_prec_list else None
    macro_rec = round(float(np.mean(macro_rec_list)), 4) if macro_rec_list else None

    omitted_classes = [
        class_names[c] for c in range(n_classes)
        if not (bool((y_true[:, c] == 1).any()) and bool((y_true[:, c] == 0).any()))
    ]

    return {
        "threshold_policy": "fixed_0.5" if isinstance(thresholds, (int, float)) else "val_calibrated",
        "macro_auroc": macro_auroc,
        "macro_auroc_support": {
            "classes_evaluated": len(macro_auroc_list),
            "classes_total": n_classes,
            "fully_defined": len(macro_auroc_list) == n_classes,
            "omitted_classes": omitted_classes,
        },
        "macro_pr_auc": macro_ap,
        "macro_pr_auc_support": {
            "classes_evaluated": len(macro_ap_list),
            "classes_total": n_classes,
            "fully_defined": len(macro_ap_list) == n_classes,
            "omitted_classes": omitted_classes,
        },
        "macro_f1": macro_f1,
        "macro_precision": macro_prec,
        "macro_recall": macro_rec,
        "per_class": per_class,
    }


# ---------------------------------------------------------------------------
# Single Experiment Pipeline
# ---------------------------------------------------------------------------


def run_single_experiment(seed: int = 42) -> dict[str, Any]:
    print(f"\n--- Running Experiment (Seed: {seed}) ---")
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    corpus = generate_synthetic_multimodal_corpus(n_patients=80, encounters_per_patient=2, seed=seed)
    train_encs, val_encs, test_encs = patient_level_split(corpus, train_ratio=0.70, val_ratio=0.15, seed=seed)
    leakage_audit = assert_zero_patient_leakage(train_encs, val_encs, test_encs)

    train_loader = DataLoader(TorchMultimodalDataset(train_encs), batch_size=8, shuffle=True)
    val_loader = DataLoader(TorchMultimodalDataset(val_encs), batch_size=8, shuffle=False)
    test_loader = DataLoader(TorchMultimodalDataset(test_encs), batch_size=8, shuffle=False)

    criterion = nn.BCEWithLogitsLoss()
    n_epochs = 5

    # 1. ECG Unimodal
    ecg_model = EcgMultiLabelClassifier(n_labels=N_CLASSES, transformer_d_model=256)
    opt_ecg = torch.optim.Adam(ecg_model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_history_ecg = []
    for ep in range(1, n_epochs + 1):
        loss_ep = train_epoch(ecg_model, train_loader, opt_ecg, criterion, modality_mode="ecg_only")
        loss_history_ecg.append(round(loss_ep, 4))

    # Evaluate on val and test
    y_prob_ecg_val, y_true_val = evaluate_model(ecg_model, val_loader, modality_mode="ecg_only")
    y_prob_ecg_test, y_true_test = evaluate_model(ecg_model, test_loader, modality_mode="ecg_only")
    th_ecg_val = calibrate_thresholds_on_validation(y_true_val, y_prob_ecg_val)
    metrics_ecg_fixed = compute_metrics(y_true_test, y_prob_ecg_test, thresholds=0.50)
    metrics_ecg_tuned = compute_metrics(y_true_test, y_prob_ecg_test, thresholds=th_ecg_val)

    # 2. CTMT Unimodal
    ctmt_model = CtmtStageModel(n_labels=N_CLASSES, stage_feature_dim=128, lstm_hidden_dim=64)
    opt_ctmt = torch.optim.Adam(ctmt_model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_history_ctmt = []
    for ep in range(1, n_epochs + 1):
        loss_ep = train_epoch(ctmt_model, train_loader, opt_ctmt, criterion, modality_mode="ctmt_only")
        loss_history_ctmt.append(round(loss_ep, 4))

    y_prob_ctmt_val, _ = evaluate_model(ctmt_model, val_loader, modality_mode="ctmt_only")
    y_prob_ctmt_test, _ = evaluate_model(ctmt_model, test_loader, modality_mode="ctmt_only")
    th_ctmt_val = calibrate_thresholds_on_validation(y_true_val, y_prob_ctmt_val)
    metrics_ctmt_fixed = compute_metrics(y_true_test, y_prob_ctmt_test, thresholds=0.50)
    metrics_ctmt_tuned = compute_metrics(y_true_test, y_prob_ctmt_test, thresholds=th_ctmt_val)

    # 3. Multimodal Concat Fusion
    concat_model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128, fusion_type="concat")
    opt_concat = torch.optim.Adam(concat_model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_history_concat = []
    for ep in range(1, n_epochs + 1):
        loss_ep = train_epoch(concat_model, train_loader, opt_concat, criterion, modality_mode="paired")
        loss_history_concat.append(round(loss_ep, 4))

    y_prob_concat_val, _ = evaluate_model(concat_model, val_loader, modality_mode="paired")
    y_prob_concat_test, _ = evaluate_model(concat_model, test_loader, modality_mode="paired")
    th_concat_val = calibrate_thresholds_on_validation(y_true_val, y_prob_concat_val)
    metrics_concat_fixed = compute_metrics(y_true_test, y_prob_concat_test, thresholds=0.50)
    metrics_concat_tuned = compute_metrics(y_true_test, y_prob_concat_test, thresholds=th_concat_val)

    # 4. Multimodal Gated Fusion
    gated_model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128, fusion_type="gated")
    opt_gated = torch.optim.Adam(gated_model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_history_gated = []
    for ep in range(1, n_epochs + 1):
        loss_ep = train_epoch(gated_model, train_loader, opt_gated, criterion, modality_mode="paired")
        loss_history_gated.append(round(loss_ep, 4))

    y_prob_gated_val, _ = evaluate_model(gated_model, val_loader, modality_mode="paired")
    y_prob_gated_test, _ = evaluate_model(gated_model, test_loader, modality_mode="paired")
    th_gated_val = calibrate_thresholds_on_validation(y_true_val, y_prob_gated_val)
    metrics_gated_fixed = compute_metrics(y_true_test, y_prob_gated_test, thresholds=0.50)
    metrics_gated_tuned = compute_metrics(y_true_test, y_prob_gated_test, thresholds=th_gated_val)

    # 5. Missing Modality Evaluation on Multimodal Concat
    y_prob_miss_ctmt_test, _ = evaluate_model(concat_model, test_loader, modality_mode="ecg_only")
    y_prob_miss_ecg_test, _ = evaluate_model(concat_model, test_loader, modality_mode="ctmt_only")
    metrics_miss_ctmt_fixed = compute_metrics(y_true_test, y_prob_miss_ctmt_test, thresholds=0.50)
    metrics_miss_ctmt_tuned = compute_metrics(y_true_test, y_prob_miss_ctmt_test, thresholds=th_concat_val)
    metrics_miss_ecg_fixed = compute_metrics(y_true_test, y_prob_miss_ecg_test, thresholds=0.50)
    metrics_miss_ecg_tuned = compute_metrics(y_true_test, y_prob_miss_ecg_test, thresholds=th_concat_val)

    # Verify both-missing raises ValueError
    both_missing_rejected = False
    try:
        concat_model()
    except ValueError:
        both_missing_rejected = True

    return {
        "seed": seed,
        "leakage_audit": leakage_audit,
        "models": {
            "unimodal_ecg": {
                "loss_history": loss_history_ecg,
                "val_thresholds": th_ecg_val,
                "metrics_fixed_05": metrics_ecg_fixed,
                "metrics_val_calibrated": metrics_ecg_tuned,
            },
            "unimodal_ctmt": {
                "loss_history": loss_history_ctmt,
                "val_thresholds": th_ctmt_val,
                "metrics_fixed_05": metrics_ctmt_fixed,
                "metrics_val_calibrated": metrics_ctmt_tuned,
            },
            "multimodal_concat": {
                "loss_history": loss_history_concat,
                "val_thresholds": th_concat_val,
                "metrics_fixed_05": metrics_concat_fixed,
                "metrics_val_calibrated": metrics_concat_tuned,
            },
            "multimodal_gated": {
                "loss_history": loss_history_gated,
                "val_thresholds": th_gated_val,
                "metrics_fixed_05": metrics_gated_fixed,
                "metrics_val_calibrated": metrics_gated_tuned,
            },
        },
        "missing_modality_robustness": {
            "concat_ctmt_withheld_ecg_only": {
                "fixed_05": metrics_miss_ctmt_fixed,
                "val_calibrated": metrics_miss_ctmt_tuned,
            },
            "concat_ecg_withheld_ctmt_only": {
                "fixed_05": metrics_miss_ecg_fixed,
                "val_calibrated": metrics_miss_ecg_tuned,
            },
            "both_modalities_missing_rejected": both_missing_rejected,
        },
        "summary": {
            "ecg_auroc": metrics_ecg_fixed["macro_auroc"],
            "ctmt_auroc": metrics_ctmt_fixed["macro_auroc"],
            "concat_auroc": metrics_concat_fixed["macro_auroc"],
            "gated_auroc": metrics_gated_fixed["macro_auroc"],
            "ecg_f1_fixed": metrics_ecg_fixed["macro_f1"],
            "ctmt_f1_fixed": metrics_ctmt_fixed["macro_f1"],
            "concat_f1_fixed": metrics_concat_fixed["macro_f1"],
            "gated_f1_fixed": metrics_gated_fixed["macro_f1"],
            "ecg_f1_calibrated": metrics_ecg_tuned["macro_f1"],
            "ctmt_f1_calibrated": metrics_ctmt_tuned["macro_f1"],
            "concat_f1_calibrated": metrics_concat_tuned["macro_f1"],
            "gated_f1_calibrated": metrics_gated_tuned["macro_f1"],
            "classes_evaluated": {
                "ecg": metrics_ecg_fixed["macro_auroc_support"]["classes_evaluated"],
                "ctmt": metrics_ctmt_fixed["macro_auroc_support"]["classes_evaluated"],
                "concat": metrics_concat_fixed["macro_auroc_support"]["classes_evaluated"],
                "gated": metrics_gated_fixed["macro_auroc_support"]["classes_evaluated"],
            },
            "omitted_classes": {
                "ecg": metrics_ecg_fixed["macro_auroc_support"]["omitted_classes"],
                "ctmt": metrics_ctmt_fixed["macro_auroc_support"]["omitted_classes"],
                "concat": metrics_concat_fixed["macro_auroc_support"]["omitted_classes"],
                "gated": metrics_gated_fixed["macro_auroc_support"]["omitted_classes"],
            },
        },
    }


# ---------------------------------------------------------------------------
# Multi-Seed Stability Benchmark Routine
# ---------------------------------------------------------------------------


def run_multi_seed_benchmark(
    seeds: list[int] = (42, 123, 999),
    output_path: Path | None = None,
) -> dict[str, Any]:
    print("=" * 70)
    print("PHASE 6: MULTI-SEED BENCHMARK AUDIT & FUSION QUALITY VERIFICATION")
    print(f"Seeds: {list(seeds)}")
    print("=" * 70)

    per_seed_results = []
    for s in seeds:
        res = run_single_experiment(seed=s)
        per_seed_results.append(res)
        print(f"   [Seed {s} Done] AUROCs -> ECG: {res['summary']['ecg_auroc']}, CTMT: {res['summary']['ctmt_auroc']}, Concat: {res['summary']['concat_auroc']}, Gated: {res['summary']['gated_auroc']}")
        print(f"                   F1 (Calibrated) -> ECG: {res['summary']['ecg_f1_calibrated']}, CTMT: {res['summary']['ctmt_f1_calibrated']}, Concat: {res['summary']['concat_f1_calibrated']}, Gated: {res['summary']['gated_f1_calibrated']}")

    # Compute cross-seed aggregations with explicit support tracking
    def agg_stats(values: list[float | None]) -> dict[str, Any]:
        valid = [v for v in values if v is not None]
        if not valid:
            return {
                "mean": None,
                "std": None,
                "n_valid_seeds": 0,
                "n_total_seeds": len(values),
                "aggregation_policy": "all_seeds_undefined",
            }
        return {
            "mean": round(float(np.mean(valid)), 4),
            "std": round(float(np.std(valid)), 4),
            "n_valid_seeds": len(valid),
            "n_total_seeds": len(values),
            "aggregation_policy": "mean_over_defined_runs",
        }

    models_list = ["ecg", "ctmt", "concat", "gated"]
    cross_seed_summary: dict[str, Any] = {}
    for m in models_list:
        model_key = f"unimodal_{m}" if m in ("ecg", "ctmt") else f"multimodal_{m}"
        aurocs = [r["summary"][f"{m}_auroc"] for r in per_seed_results]
        f1_fixed = [r["summary"][f"{m}_f1_fixed"] for r in per_seed_results]
        f1_calib = [r["summary"][f"{m}_f1_calibrated"] for r in per_seed_results]

        # Audit class set consistency across all seeds
        per_seed_omitted = [
            r["models"][model_key]["metrics_fixed_05"]["macro_auroc_support"]["omitted_classes"]
            for r in per_seed_results
        ]
        per_seed_classes_eval = [
            r["models"][model_key]["metrics_fixed_05"]["macro_auroc_support"]["classes_evaluated"]
            for r in per_seed_results
        ]
        consistent_classes = all(set(om) == set(per_seed_omitted[0]) for om in per_seed_omitted)

        # Per-class cross-seed aggregation
        per_class_stats = {}
        for c_name in CLASSES:
            c_aurocs = [
                r["models"][model_key]["metrics_fixed_05"]["per_class"][c_name]["auroc"]
                for r in per_seed_results
            ]
            c_f1 = [
                r["models"][model_key]["metrics_val_calibrated"]["per_class"][c_name]["f1"]
                for r in per_seed_results
            ]
            per_class_stats[c_name] = {
                "auroc": agg_stats(c_aurocs),
                "f1_val_calibrated": agg_stats(c_f1),
            }

        cross_seed_summary[m] = {
            "auroc": agg_stats(aurocs),
            "f1_fixed_05": agg_stats(f1_fixed),
            "f1_val_calibrated": agg_stats(f1_calib),
            "class_set_audit": {
                "consistent_across_seeds": consistent_classes,
                "per_seed_classes_evaluated": per_seed_classes_eval,
                "per_seed_omitted_classes": per_seed_omitted,
                "warning": None if consistent_classes else "WARNING: Evaluated class sets differed across seeds",
            },
            "per_class": per_class_stats,
            "raw_aurocs": aurocs,
            "raw_f1_fixed": f1_fixed,
            "raw_f1_calibrated": f1_calib,
        }

    full_output = {
        "metadata": {
            "benchmark_name": "multimodal_ecg_ctmt_research_audit_and_verification",
            "research_only": True,
            "clinical_use": False,
            "synthetic_data": True,
            "evidence_grade": "SYNTHETIC_RESEARCH_BENCHMARK",
            "split_strategy": "patient_level_zero_leakage",
            "clinical_prediction_gate": "DISABLED (CLINICAL_PREDICTIONS_ENABLED=false)",
            "classes": CLASSES,
            "n_classes": N_CLASSES,
            "n_patients": 80,
            "encounters_per_patient": 2,
            "n_encounters_total": 160,
            "seeds_evaluated": list(seeds),
            "threshold_calibration": "validation_split_f1_maximization",
        },
        "cross_seed_summary": cross_seed_summary,
        "per_seed_runs": per_seed_results,
    }

    out_file = output_path or (root_dir / "experiments" / "multimodal_experiment_results.json")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(full_output, indent=2), encoding="utf-8")
    print(f"\n[OK] Multi-seed experiment results successfully saved to {out_file}")

    return full_output


if __name__ == "__main__":
    run_multi_seed_benchmark(seeds=[42, 123, 999])
