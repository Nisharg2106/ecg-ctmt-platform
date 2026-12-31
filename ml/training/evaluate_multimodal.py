"""
Multimodal ECG-CTMT Evaluation and Baseline Benchmarking Suite.

Reports:
1. Overall Accuracy.
2. Macro-F1 and Weighted-F1.
3. Per-class Precision, Recall, Sensitivity, and Specificity.
4. Multi-class Confusion Matrix.
5. One-vs-Rest AUROC.
6. Probability Calibration: Expected Calibration Error (ECE) and Brier Score.
7. Model Comparisons:
   - Standalone ECG-only baseline
   - Standalone CTMT-only baseline
   - Combined Multimodal Model
   - Supplementary branch-masking analysis
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from multimodal_dataset import (
    CLASSES,
    N_CLASSES,
    PairedMultimodalDataset,
    generate_paired_multimodal_benchmark,
    split_multimodal_corpus_by_patient,
)
from multimodal_transformer import (
    MultimodalCardiacClassifier,
    StandaloneCtmtClassifier,
    StandaloneEcgClassifier,
)


def compute_ece(probs: np.ndarray, targets: np.ndarray, n_bins: int = 10) -> float:
    """
    Computes Expected Calibration Error (ECE) across prediction confidence bins.
    """
    confidences = np.max(probs, axis=-1)
    predictions = np.argmax(probs, axis=-1)
    accuracies = (predictions == targets).astype(float)

    bin_boundaries = np.linspace(0, 1, n_bins + 1)
    ece = 0.0
    n_samples = len(targets)

    for i in range(n_bins):
        bin_lower = bin_boundaries[i]
        bin_upper = bin_boundaries[i + 1]
        in_bin = (confidences > bin_lower) & (confidences <= bin_upper)
        bin_size = np.sum(in_bin)

        if bin_size > 0:
            bin_acc = np.mean(accuracies[in_bin])
            bin_conf = np.mean(confidences[in_bin])
            ece += (bin_size / n_samples) * abs(bin_acc - bin_conf)

    return float(round(ece, 4))


def compute_multiclass_brier(probs: np.ndarray, targets: np.ndarray, n_classes: int = N_CLASSES) -> float:
    """
    Computes multi-class Brier score: mean squared error between probabilities and one-hot targets.
    """
    n_samples = len(targets)
    one_hot = np.zeros((n_samples, n_classes), dtype=float)
    one_hot[np.arange(n_samples), targets] = 1.0
    brier = np.mean(np.sum((probs - one_hot) ** 2, axis=1))
    return float(round(brier, 4))


def compute_per_class_metrics(
    cm: np.ndarray,
    class_names: list[str] = CLASSES,
) -> dict[str, dict[str, float]]:
    """
    Derives per-class Sensitivity, Specificity, Precision, and Recall from the confusion matrix.
    """
    per_class = {}
    total_samples = np.sum(cm)

    for c_idx, name in enumerate(class_names):
        tp = float(cm[c_idx, c_idx])
        fn = float(np.sum(cm[c_idx, :]) - tp)
        fp = float(np.sum(cm[:, c_idx]) - tp)
        tn = float(total_samples - (tp + fn + fp))

        sensitivity = tp / max(tp + fn, 1.0)  # Recall
        specificity = tn / max(tn + fp, 1.0)
        precision = tp / max(tp + fp, 1.0)

        per_class[name] = {
            "sensitivity_recall": round(sensitivity, 4),
            "specificity": round(specificity, 4),
            "precision": round(precision, 4),
            "true_positives": int(tp),
            "false_negatives": int(fn),
            "false_positives": int(fp),
            "true_negatives": int(tn),
        }

    return per_class


@torch.no_grad()
def evaluate_model_performance(
    model: nn.Module,
    dataloader: DataLoader,
    model_type: str = "multimodal",
    mask_branch: str | None = None,
    device: str | torch.device = "cpu",
) -> dict[str, Any]:
    """
    Evaluates comprehensive metrics on a test set.
    """
    model.eval()
    all_targets: list[int] = []
    all_probs: list[np.ndarray] = []

    for batch in dataloader:
        ecg_img = batch["ecg_image"].to(device)
        ctmt_stages = batch["ctmt_stages"].to(device)
        ctmt_mask = batch["ctmt_mask"].to(device)
        tab_vals = batch["tabular_values"].to(device)
        tab_mask = batch["tabular_mask"].to(device)
        has_tab = batch["has_tabular"].to(device)
        labels = batch["label"].to(device)

        if model_type == "multimodal":
            probs = model.predict_proba(
                ecg_img, ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab, mask_branch=mask_branch
            )
        elif model_type == "ecg_only":
            probs = model.predict_proba(ecg_img)
        elif model_type == "ctmt_only":
            probs = model.predict_proba(ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab)
        else:
            raise ValueError(f"Unknown model_type {model_type}")

        all_probs.append(probs.cpu().numpy())
        all_targets.extend(labels.cpu().numpy())

    probs_arr = np.concatenate(all_probs, axis=0)
    targets_arr = np.array(all_targets)
    preds_arr = np.argmax(probs_arr, axis=-1)

    acc = float(round(accuracy_score(targets_arr, preds_arr), 4))
    macro_f1 = float(round(f1_score(targets_arr, preds_arr, average="macro", zero_division=0), 4))
    weighted_f1 = float(round(f1_score(targets_arr, preds_arr, average="weighted", zero_division=0), 4))

    # Confusion Matrix
    cm = confusion_matrix(targets_arr, preds_arr, labels=list(range(N_CLASSES)))

    # Per-class sensitivity, specificity, precision
    per_class = compute_per_class_metrics(cm, CLASSES)

    # One-vs-Rest AUROC (handled gracefully if certain classes are absent in small test split)
    try:
        auroc = float(round(roc_auc_score(targets_arr, probs_arr, multi_class="ovr", average="macro"), 4))
    except Exception:
        auroc = None

    # Calibration metrics
    ece = compute_ece(probs_arr, targets_arr)
    brier = compute_multiclass_brier(probs_arr, targets_arr)

    return {
        "model_type": model_type,
        "mask_branch": mask_branch or "none",
        "sample_count": len(targets_arr),
        "accuracy": acc,
        "macro_f1": macro_f1,
        "weighted_f1": weighted_f1,
        "auroc_ovr": auroc,
        "expected_calibration_error": ece,
        "brier_score": brier,
        "confusion_matrix": cm.tolist(),
        "per_class_metrics": per_class,
    }


def run_full_ablation_benchmark(
    multimodal_model: nn.Module,
    ecg_model: nn.Module,
    ctmt_model: nn.Module,
    test_dataset: PairedMultimodalDataset,
    device: str = "cpu",
) -> dict[str, Any]:
    """
    Executes full ablation comparison across:
    1. Combined Multimodal Model (ECG + CTMT + Tabular)
    2. Standalone ECG-only baseline
    3. Standalone CTMT-only baseline
    4. Supplementary Multimodal with ECG-masked
    5. Supplementary Multimodal with CTMT-masked
    """
    test_loader = DataLoader(test_dataset, batch_size=8, shuffle=False)

    print("\n--- Running Full Multimodal Ablation Benchmark ---")

    # 1. Combined Multimodal
    res_multi = evaluate_model_performance(multimodal_model, test_loader, "multimodal", None, device)
    print(f"Combined Multimodal: Acc={res_multi['accuracy']}, Macro-F1={res_multi['macro_f1']}, ECE={res_multi['expected_calibration_error']}")

    # 2. Standalone ECG Baseline
    res_ecg = evaluate_model_performance(ecg_model, test_loader, "ecg_only", None, device)
    print(f"Standalone ECG Baseline: Acc={res_ecg['accuracy']}, Macro-F1={res_ecg['macro_f1']}")

    # 3. Standalone CTMT Baseline
    res_ctmt = evaluate_model_performance(ctmt_model, test_loader, "ctmt_only", None, device)
    print(f"Standalone CTMT Baseline: Acc={res_ctmt['accuracy']}, Macro-F1={res_ctmt['macro_f1']}")

    # 4. Multimodal with ECG Masked (Supplementary)
    res_mask_ecg = evaluate_model_performance(multimodal_model, test_loader, "multimodal", "ecg", device)

    # 5. Multimodal with CTMT Masked (Supplementary)
    res_mask_ctmt = evaluate_model_performance(multimodal_model, test_loader, "multimodal", "ctmt", device)

    comparison_summary = {
        "combined_multimodal": {
            "accuracy": res_multi["accuracy"],
            "macro_f1": res_multi["macro_f1"],
            "ece": res_multi["expected_calibration_error"],
        },
        "standalone_ecg_baseline": {
            "accuracy": res_ecg["accuracy"],
            "macro_f1": res_ecg["macro_f1"],
        },
        "standalone_ctmt_baseline": {
            "accuracy": res_ctmt["accuracy"],
            "macro_f1": res_ctmt["macro_f1"],
        },
        "multimodal_ecg_masked": {
            "accuracy": res_mask_ecg["accuracy"],
            "macro_f1": res_mask_ecg["macro_f1"],
        },
        "multimodal_ctmt_masked": {
            "accuracy": res_mask_ctmt["accuracy"],
            "macro_f1": res_mask_ctmt["macro_f1"],
        },
    }

    return {
        "summary": comparison_summary,
        "combined_multimodal_detailed": res_multi,
        "standalone_ecg_detailed": res_ecg,
        "standalone_ctmt_detailed": res_ctmt,
    }
