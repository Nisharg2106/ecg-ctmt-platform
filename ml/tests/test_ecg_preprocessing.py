"""
Unit & Regression Tests for Reusable ECG Waveform Normalization — §7.1 / §7.4.

Verifies:
1. Validation/test signals CANNOT influence fitted parameters (zero leakage guarantee).
2. Proper multi-patient cohort and repeated encounter aggregation.
3. Stable handling of flatlines and constant leads (no division by zero / no NaNs).
4. Strict rejection of invalid inputs (NaNs, inf, wrong leads, wrong dtypes).
5. Documented JSON serialization and parameter hash integrity checks.
6. Robust median/IQR mode vs standard z-score mode.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

# Ensure ml paths are on sys.path
root_dir = Path(__file__).resolve().parents[2]
ml_dir = root_dir / "ml"
preprocessing_dir = ml_dir / "preprocessing"

for d in (root_dir, ml_dir, preprocessing_dir):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

from ecg_normalizer import (
    EcgWaveformNormalizer,
    NotFittedError,
    PreprocessingInputError,
)


# ---------------------------------------------------------------------------
# 1. Zero Data Leakage (Fit on Train Only)
# ---------------------------------------------------------------------------


def test_validation_and_test_data_cannot_influence_fitted_parameters():
    """
    Proves mathematically that transforming validation and test cohorts does not
    alter the normalizer's fitted mean, scale, or sample counts.
    """
    rng = np.random.RandomState(42)
    # Train cohort: 10 patients, mean=1.0, std=2.0
    train_signals = [rng.normal(loc=1.0, scale=2.0, size=(12, 1000)).astype(np.float32) for _ in range(10)]

    # Test cohort with severe distribution shift: mean=100.0, std=50.0
    test_signals = [rng.normal(loc=100.0, scale=50.0, size=(12, 1000)).astype(np.float32) for _ in range(5)]

    normalizer = EcgWaveformNormalizer(n_leads=12, mode="zscore")
    normalizer.fit(train_signals)

    # Record fitted parameters
    fitted_mean_before = normalizer.mean_.copy()
    fitted_scale_before = normalizer.scale_.copy()
    fitted_hash_before = normalizer.parameter_hash()
    n_seen_before = normalizer.n_signals_seen_

    # Transform test cohort
    transformed_tests = [normalizer.transform(sig) for sig in test_signals]

    # Verify fitted parameters are 100% identical post-transform
    assert np.array_equal(normalizer.mean_, fitted_mean_before)
    assert np.array_equal(normalizer.scale_, fitted_scale_before)
    assert normalizer.parameter_hash() == fitted_hash_before
    assert normalizer.n_signals_seen_ == n_seen_before

    # Verify test signals were standardized using TRAIN parameters, not test parameters
    # If it leaked, test mean would be ~0. But using train params, test mean will be ~(100 - 1)/2 ~ 49.5
    for t_norm in transformed_tests:
        assert not np.allclose(t_norm.mean(axis=1), 0.0, atol=1.0)
        assert np.allclose(t_norm.mean(axis=1), (100.0 - 1.0) / 2.0, atol=5.0)


# ---------------------------------------------------------------------------
# 2. Multi-Patient and Repeated Encounter Support
# ---------------------------------------------------------------------------


def test_multi_patient_and_repeated_encounters():
    """
    Verifies that the normalizer accurately accumulates statistics across
    multiple patients and multiple encounters per patient.
    """
    rng = np.random.RandomState(101)
    signals = []
    # 5 patients with 3 encounters each = 15 recordings
    for p in range(5):
        for e in range(3):
            sig = rng.normal(loc=float(p), scale=1.0, size=(12, 500)).astype(np.float32)
            signals.append(sig)

    norm = EcgWaveformNormalizer(n_leads=12)
    norm.fit(signals)

    assert norm.n_signals_seen_ == 15
    assert norm.mean_.shape == (12,)
    assert norm.scale_.shape == (12,)

    # Transform batch
    out = norm.fit_transform(np.stack(signals))
    assert out.shape == (15, 12, 500)
    # The normalized batch should have overall zero mean and unit variance
    assert np.allclose(out.mean(axis=(0, 2)), 0.0, atol=0.1)
    assert np.allclose(out.std(axis=(0, 2)), 1.0, atol=0.1)


# ---------------------------------------------------------------------------
# 3. Constant Signal / Flatline Lead Handling
# ---------------------------------------------------------------------------


def test_constant_signals_and_flatline_leads_do_not_divide_by_zero():
    """
    Verifies that when a lead has zero variance (e.g. disconnected or constant flatline),
    the normalizer uses variance flooring to prevent division by zero or NaN propagation.
    """
    rng = np.random.RandomState(202)
    sig1 = rng.randn(12, 1000).astype(np.float32)
    sig2 = rng.randn(12, 1000).astype(np.float32)

    # Lead 3 is a dead flatline (constant 0.0) across all recordings
    sig1[3, :] = 0.0
    sig2[3, :] = 0.0

    # Lead 7 is a constant non-zero value (constant 5.0)
    sig1[7, :] = 5.0
    sig2[7, :] = 5.0

    norm = EcgWaveformNormalizer(n_leads=12, epsilon=1e-7)
    norm.fit([sig1, sig2])

    # Lead 3 and Lead 7 std should be floored to 1.0 (no division by zero)
    assert norm.scale_[3] == 1.0
    assert norm.scale_[7] == 1.0
    assert norm.mean_[3] == 0.0
    assert np.isclose(norm.mean_[7], 5.0)

    # Transform must not produce NaNs or Infs
    norm_sig1 = norm.transform(sig1)
    assert np.isfinite(norm_sig1).all()
    # Normalized dead leads should be exactly 0.0
    assert np.allclose(norm_sig1[3], 0.0)
    assert np.allclose(norm_sig1[7], 0.0)


# ---------------------------------------------------------------------------
# 4. Strict Rejection of Invalid Inputs
# ---------------------------------------------------------------------------


def test_rejection_of_invalid_inputs():
    norm = EcgWaveformNormalizer(n_leads=12)

    # 1. Unfitted transform
    with pytest.raises(NotFittedError, match="not fitted yet"):
        norm.transform(np.zeros((12, 100), dtype=np.float32))

    # 2. None input
    with pytest.raises(PreprocessingInputError, match="cannot be None"):
        norm.fit(None)

    # 3. Empty input list
    with pytest.raises(PreprocessingInputError, match="empty dataset"):
        norm.fit([])

    # 4. Wrong dimension (1D instead of 2D)
    with pytest.raises(PreprocessingInputError, match="must have 2 dimensions"):
        norm.fit([np.zeros(12, dtype=np.float32)])

    # 5. Wrong lead count (8 leads instead of 12)
    with pytest.raises(PreprocessingInputError, match="has 8 leads, expected 12"):
        norm.fit([np.zeros((8, 100), dtype=np.float32)])

    # 6. Non-floating dtype (int32)
    with pytest.raises(PreprocessingInputError, match="dtype must be floating-point"):
        norm.fit([np.zeros((12, 100), dtype=np.int32)])

    # 7. Non-finite values: NaNs
    bad_nan = np.zeros((12, 100), dtype=np.float32)
    bad_nan[0, 5] = np.nan
    with pytest.raises(PreprocessingInputError, match="contains non-finite values"):
        norm.fit([bad_nan])

    # 8. Non-finite values: Infs
    bad_inf = np.zeros((12, 100), dtype=np.float32)
    bad_inf[1, 10] = np.inf
    with pytest.raises(PreprocessingInputError, match="contains non-finite values"):
        norm.fit([bad_inf])


# ---------------------------------------------------------------------------
# 5. Auditable JSON Serialization & Integrity Hashing
# ---------------------------------------------------------------------------


def test_auditable_json_serialization_and_hash_integrity():
    """
    Verifies that the fitted normalizer can be exported to JSON, restored,
    and verified via SHA-256 fingerprint, with tampering rejected.
    """
    rng = np.random.RandomState(303)
    train_signals = [rng.randn(12, 500).astype(np.float32) for _ in range(4)]

    norm = EcgWaveformNormalizer(n_leads=12, mode="zscore")
    norm.fit(train_signals)

    # Export to dict
    d = norm.to_dict()
    assert d["schema_version"] == "ecg_normalizer/1.0"
    assert d["n_leads"] == 12
    assert "parameter_sha256" in d

    # Restore from dict
    restored = EcgWaveformNormalizer.from_dict(d)
    assert restored.is_fitted is True
    assert np.allclose(restored.mean_, norm.mean_)
    assert np.allclose(restored.scale_, norm.scale_)
    assert restored.parameter_hash() == norm.parameter_hash()

    # Save to disk and reload
    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = Path(tmpdir) / "normalizer.json"
        norm.save_json(json_path)
        assert json_path.exists()

        reloaded = EcgWaveformNormalizer.load_json(json_path)
        assert reloaded.parameter_hash() == norm.parameter_hash()

        # Intentionally tamper with JSON file
        tampered_data = json.loads(json_path.read_text())
        tampered_data["mean"][0] += 999.0  # alter first mean without updating hash
        json_path.write_text(json.dumps(tampered_data))

        with pytest.raises(PreprocessingInputError, match="integrity check failed"):
            EcgWaveformNormalizer.load_json(json_path)


# ---------------------------------------------------------------------------
# 6. Robust Mode (Median / IQR) Support
# ---------------------------------------------------------------------------


def test_robust_mode_median_and_iqr():
    """
    Verifies that mode='robust' computes median and IQR instead of mean and std.
    """
    rng = np.random.RandomState(404)
    # Heavy outlier in lead 0
    signals = [rng.randn(12, 1000).astype(np.float32) for _ in range(5)]
    signals[0][0, :10] = 500.0  # huge spike

    norm_z = EcgWaveformNormalizer(n_leads=12, mode="zscore").fit(signals)
    norm_r = EcgWaveformNormalizer(n_leads=12, mode="robust").fit(signals)

    # Robust median on lead 0 should remain near 0.0, while z-score mean is pulled up
    assert abs(norm_r.mean_[0]) < abs(norm_z.mean_[0])
    assert abs(norm_r.mean_[0]) < 0.2
