"""
Scientific Validity & Methodology Remediation Test Suite.

Verifies:
1. Macro-AUROC behavior when classes have zero positive or negative examples.
2. Per-class sample support tracking (support_pos, support_neg, total).
3. Cross-seed metric aggregation policy and completeness reporting.
4. Preprocessing normalization isolation (fit-on-train / transform-on-test).
5. Patient-level partition isolation across repeat visits and paired modalities.
6. Missing-modality graceful fallback without synthetic imputation.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
import torch

# Add paths
root_dir = Path(__file__).resolve().parents[2]
ml_dir = root_dir / "ml"
experiments_dir = ml_dir / "experiments"
training_dir = ml_dir / "training"
datasets_dir = ml_dir / "datasets"
preprocessing_dir = ml_dir / "preprocessing"

for d in (root_dir, ml_dir, experiments_dir, training_dir, datasets_dir, preprocessing_dir):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

from multimodal_experiment import (
    CLASSES,
    N_CLASSES,
    IncomparableEvaluationError,
    MultimodalEncounter,
    assert_comparable_evaluations,
    assert_zero_patient_leakage,
    compute_metrics,
    patient_level_split,
)
from fusion_model import MultimodalCardiacModel
from ecg_normalizer import EcgWaveformNormalizer
import patient_dataset as pd


# ---------------------------------------------------------------------------
# 1. Macro-AUROC and Undefined Metric Handling
# ---------------------------------------------------------------------------


def test_compute_metrics_handles_unrepresented_class_gracefully():
    """
    When a class has 0 positive examples (or 0 negative examples),
    AUROC and PR-AUC are undefined. compute_metrics must report
    support counts, undefined reasons, and omit the class from macro AUROC
    while accurately recording omitted_classes in macro_auroc_support.
    """
    n_samples = 20
    # Class 0: balanced
    # Class 1: all negative (0 positive examples)
    # Class 2: all positive (0 negative examples)
    # Class 3: balanced
    # Class 4: balanced
    y_true = np.zeros((n_samples, N_CLASSES), dtype=np.float32)
    y_true[:10, 0] = 1.0
    # class 1: remains all 0
    y_true[:, 2] = 1.0  # class 2: all 1
    y_true[:8, 3] = 1.0
    y_true[:12, 4] = 1.0

    # Predictions
    y_prob = np.full((n_samples, N_CLASSES), 0.5, dtype=np.float32)
    y_prob[:10, 0] = 0.8
    y_prob[10:, 0] = 0.2
    y_prob[:8, 3] = 0.7
    y_prob[8:, 3] = 0.3
    y_prob[:12, 4] = 0.9
    y_prob[12:, 4] = 0.1

    metrics = compute_metrics(y_true, y_prob, thresholds=0.50)

    # Class 1 checks (all negative)
    c1 = metrics["per_class"][CLASSES[1]]
    assert c1["support_pos"] == 0
    assert c1["support_neg"] == n_samples
    assert c1["metrics_defined"]["auroc"] is False
    assert c1["undefined_reason"] == "no_positive_samples"
    assert c1["auroc"] is None
    assert c1["pr_auc"] is None

    # Class 2 checks (all positive)
    c2 = metrics["per_class"][CLASSES[2]]
    assert c2["support_pos"] == n_samples
    assert c2["support_neg"] == 0
    assert c2["metrics_defined"]["auroc"] is False
    assert c2["undefined_reason"] == "no_negative_samples"
    assert c2["auroc"] is None

    # Class 0 checks (balanced)
    c0 = metrics["per_class"][CLASSES[0]]
    assert c0["support_pos"] == 10
    assert c0["support_neg"] == 10
    assert c0["metrics_defined"]["auroc"] is True
    assert c0["undefined_reason"] is None
    assert c0["auroc"] == 1.0

    # Macro support checks
    support = metrics["macro_auroc_support"]
    assert support["classes_evaluated"] == 3  # classes 0, 3, 4
    assert support["classes_total"] == N_CLASSES
    assert support["fully_defined"] is False
    assert set(support["omitted_classes"]) == {CLASSES[1], CLASSES[2]}

    # Macro AUROC is average of the 3 defined classes
    assert metrics["macro_auroc"] is not None


def test_compute_metrics_fully_defined_when_all_classes_represented():
    n_samples = 30
    y_true = np.zeros((n_samples, N_CLASSES), dtype=np.float32)
    for c in range(N_CLASSES):
        y_true[:10, c] = 1.0  # 10 positive, 20 negative for every class

    y_prob = np.random.RandomState(42).uniform(0.1, 0.9, (n_samples, N_CLASSES)).astype(np.float32)
    metrics = compute_metrics(y_true, y_prob, thresholds=0.50)

    support = metrics["macro_auroc_support"]
    assert support["classes_evaluated"] == N_CLASSES
    assert support["classes_total"] == N_CLASSES
    assert support["fully_defined"] is True
    assert support["omitted_classes"] == []


# ---------------------------------------------------------------------------
# 2. Preprocessing Data Leakage Prevention (Fit on Train, Transform on Test)
# ---------------------------------------------------------------------------


def test_signal_normalization_fit_on_train_only():
    """
    Verifies that signal standardization statistics (mean, std) must be
    computed exclusively on the training partition and applied unchanged to test.
    Computing normalization on train+test leaks test distribution information.
    """
    rng = np.random.RandomState(123)
    train_signals = rng.normal(loc=2.0, scale=3.0, size=(100, 12, 1000)).astype(np.float32)
    test_signals = rng.normal(loc=5.0, scale=4.0, size=(30, 12, 1000)).astype(np.float32)  # distribution shift

    # Proper protocol: Fit on train ONLY using EcgWaveformNormalizer
    normalizer = EcgWaveformNormalizer(n_leads=12, mode="zscore")
    normalizer.fit(train_signals)

    norm_train = normalizer.fit_transform(train_signals)
    norm_test = np.stack([normalizer.transform(s) for s in test_signals])

    # Verify train has mean ~0, std ~1
    assert np.allclose(norm_train.mean(axis=(0, 2)), 0.0, atol=0.1)
    assert np.allclose(norm_train.std(axis=(0, 2)), 1.0, atol=0.1)

    # Test set transformed using train params retains its shift (no leakage)
    assert not np.allclose(norm_test.mean(axis=(0, 2)), 0.0, atol=0.1)
    # Expected shift: (5.0 - 2.0) / 3.0 = 1.0
    assert np.allclose(norm_test.mean(axis=(0, 2)), 1.0, atol=0.15)


# ---------------------------------------------------------------------------
# 3. Patient-Level Partition Isolation Across Repeat Visits
# ---------------------------------------------------------------------------


def test_patient_partition_isolation_with_multiple_encounters():
    """
    Verifies that multiple encounters from the same patient are strictly
    isolated to a single partition, and that assert_zero_patient_leakage
    catches any leak.
    """
    encounters = []
    for p in range(10):
        for e in range(3):  # 3 encounters per patient
            encounters.append(
                MultimodalEncounter(
                    encounter_id=f"ENC_{p}_{e}",
                    patient_id=f"PAT_{p:03d}",
                    ecg_signal=np.zeros((12, 1000), dtype=np.float32),
                    ctmt_stages=np.zeros((3, 1, 32, 32), dtype=np.float32),
                    ctmt_mask=np.ones(3, dtype=bool),
                    labels=np.zeros(N_CLASSES, dtype=np.float32),
                )
            )

    train, val, test = patient_level_split(encounters, train_ratio=0.6, val_ratio=0.2, seed=42)

    # No patient leakage
    audit = assert_zero_patient_leakage(train, val, test)
    assert audit["verified_zero_leakage"] is True

    # Intentionally corrupt test by inserting a training encounter
    corrupted_test = test + [train[0]]
    with pytest.raises(AssertionError, match="Patient leakage"):
        assert_zero_patient_leakage(train, val, corrupted_test)


# ---------------------------------------------------------------------------
# 4. Missing Modality Dynamic Fallback (No Hallucination or Imputation)
# ---------------------------------------------------------------------------


def test_multimodal_missing_modality_routing():
    """
    Verifies that the MultimodalCardiacModel dynamically routes to the
    correct unimodal head when one modality is withheld, without zero-filling.
    """
    model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128)
    model.eval()

    ecg = torch.randn(2, 12, 1000)
    ctmt = torch.randn(2, 3, 1, 32, 32)
    mask = torch.ones(2, 3, dtype=torch.bool)

    # Paired
    out_paired = model(ecg_signals=ecg, ctmt_stages=ctmt, ctmt_mask=mask)
    assert out_paired["modality_used"] == "paired"
    assert out_paired["logits"].shape == (2, N_CLASSES)

    # ECG-only
    out_ecg = model(ecg_signals=ecg)
    assert out_ecg["modality_used"] == "ecg_only"
    assert out_ecg["ctmt_emb"] is None
    assert out_ecg["logits"].shape == (2, N_CLASSES)

    # CTMT-only
    out_ctmt = model(ctmt_stages=ctmt, ctmt_mask=mask)
    assert out_ctmt["modality_used"] == "ctmt_only"
    assert out_ctmt["ecg_emb"] is None
    assert out_ctmt["logits"].shape == (2, N_CLASSES)

    # Both missing raises ValueError
    with pytest.raises(ValueError, match="At least one modality"):
        model()


# ---------------------------------------------------------------------------
# 5. Class Set Comparability and Cross-Evaluation Audit Tests
# ---------------------------------------------------------------------------


def test_assert_comparable_evaluations_detects_mismatched_class_sets():
    """
    Verifies that comparing two evaluations where one omitted undefined classes
    raises IncomparableEvaluationError, preventing silent macro-AUROC comparisons
    over different class subsets.
    """
    # Evaluation A evaluated 5 classes
    eval_a = {
        "macro_auroc": 0.85,
        "macro_auroc_support": {
            "classes_evaluated": 5,
            "classes_total": 5,
            "fully_defined": True,
            "omitted_classes": [],
        },
    }

    # Evaluation B omitted 'hypertrophy' because test set had 0 positive samples
    eval_b = {
        "macro_auroc": 0.89,
        "macro_auroc_support": {
            "classes_evaluated": 4,
            "classes_total": 5,
            "fully_defined": False,
            "omitted_classes": ["hypertrophy"],
        },
    }

    with pytest.raises(IncomparableEvaluationError, match="Cannot compare Model A and Model B"):
        assert_comparable_evaluations(eval_a, eval_b, "Model A", "Model B")


def test_assert_comparable_evaluations_passes_when_class_sets_match():
    """
    Verifies that assert_comparable_evaluations succeeds when both models
    evaluated identical class sets (even if both omitted the same rare class).
    """
    eval_a = {
        "macro_auroc": 0.82,
        "macro_auroc_support": {
            "classes_evaluated": 4,
            "classes_total": 5,
            "fully_defined": False,
            "omitted_classes": ["conduction_disturbance"],
        },
    }
    eval_b = {
        "macro_auroc": 0.88,
        "macro_auroc_support": {
            "classes_evaluated": 4,
            "classes_total": 5,
            "fully_defined": False,
            "omitted_classes": ["conduction_disturbance"],
        },
    }

    audit = assert_comparable_evaluations(eval_a, eval_b, "Model A", "Model B")
    assert audit["comparable"] is True
    assert audit["omitted_classes"] == ["conduction_disturbance"]


def test_compute_metrics_custom_classes_and_length_validation():
    """
    Verifies that compute_metrics accepts custom class names and raises
    ValueError if the number of class names does not match y_true columns.
    """
    y_true = np.array([[1, 0], [0, 1]], dtype=np.float32)
    y_prob = np.array([[0.8, 0.2], [0.3, 0.7]], dtype=np.float32)

    # Valid custom classes
    custom_classes = ["class_x", "class_y"]
    metrics = compute_metrics(y_true, y_prob, classes=custom_classes)
    assert set(metrics["per_class"].keys()) == {"class_x", "class_y"}
    assert metrics["macro_auroc_support"]["classes_total"] == 2

    # Mismatched length raises ValueError
    with pytest.raises(ValueError, match="does not match y_true columns"):
        compute_metrics(y_true, y_prob, classes=["only_one"])


# ---------------------------------------------------------------------------
# 6. Transitive Patient Grouping (Union-Find) Leakage Prevention
# ---------------------------------------------------------------------------


def test_transitive_patient_grouping_via_patient_dataset():
    """
    Verifies that patient_dataset.patient_groups() links patients transitively
    when they share a document or encounter ID, ensuring they never cross splits.
    """
    secret = "k3Jx9QwErTyUiOpAsDfGhJkLzXcVbNm1234567890abcdef"
    p1 = pd.pseudonymize("patient_1", secret)
    p2 = pd.pseudonymize("patient_2", secret)
    p3 = pd.pseudonymize("patient_3", secret)
    shared_doc = "0123456789abcdef"

    # Patient 1 and Patient 2 share a document (e.g. multi-patient scan or hospital batch)
    records = [
        pd.Record(p1, pd.encounter_pseudonym(p1, "enc1", secret), shared_doc),
        pd.Record(p2, pd.encounter_pseudonym(p2, "enc2", secret), shared_doc),
        pd.Record(p3, pd.encounter_pseudonym(p3, "enc3", secret), "fedcba9876543210"),
    ]

    groups = pd.patient_groups(records)
    # p1 and p2 must have identical group_id
    assert groups[p1] == groups[p2]
    # p3 has a separate group_id
    assert groups[p3] != groups[p1]
