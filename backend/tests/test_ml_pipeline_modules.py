"""
Unit tests for app/ml/{preprocessing,ocr,digitization} against the
synthetic ECG-on-grid-paper fixture (ml/datasets/synthetic_ecg_fixture.py).

These do not require Postgres/Redis — pure function tests against image
bytes, per §15.1 ("every service function... edge case").
"""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "datasets"))
from synthetic_ecg_fixture import render_ecg_fixture

from app.ml.digitization.digitize import digitize_lead
from app.ml.ocr.extract import extract_header_fields
from app.ml.preprocessing.preprocess import preprocess_image


@pytest.fixture(scope="module")
def fixture_bytes() -> bytes:
    return render_ecg_fixture(hr_bpm=72, paper_speed_mm_s=25, gain_mm_per_mV=10)


def test_preprocessing_passes_quality_gate_on_clean_fixture(fixture_bytes):
    outcome = preprocess_image(fixture_bytes)
    assert outcome.quality_gate_passed is True
    assert outcome.rejection_reason is None
    assert outcome.quality_score > 0.8


def test_preprocessing_rejects_dark_blurry_image_with_specific_reason():
    """F2: a bad image must be rejected with a *specific* reason, not a
    generic failure. Random per-pixel noise has high Laplacian variance
    (it looks "sharp" to a blur detector), so we use a heavily blurred,
    dark image instead — the realistic failure mode for a bad phone photo."""
    base = np.full((400, 400), 15, dtype=np.uint8)  # very dark
    blurred = cv2.GaussianBlur(base, (25, 25), sigmaX=8)
    success, encoded = cv2.imencode(".png", blurred)
    assert success
    outcome = preprocess_image(encoded.tobytes())
    assert outcome.quality_gate_passed is False
    assert outcome.rejection_reason is not None
    assert outcome.rejection_reason != ""


def test_preprocessing_handles_undecodable_bytes():
    outcome = preprocess_image(b"not an image")
    assert outcome.quality_gate_passed is False
    assert "decode" in (outcome.rejection_reason or "").lower()


def test_ocr_extracts_calibration_string(fixture_bytes):
    arr = np.frombuffer(fixture_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    fields = extract_header_fields(gray)
    field_names = {f.field_name for f in fields}
    assert "calibration_string" in field_names
    assert "paper_speed_mm_per_s" in field_names
    assert "gain_mm_per_mV" in field_names

    speed_field = next(f for f in fields if f.field_name == "paper_speed_mm_per_s")
    assert speed_field.field_value == "25"
    assert 0.0 <= speed_field.confidence <= 1.0


def test_ocr_extracts_heart_rate(fixture_bytes):
    arr = np.frombuffer(fixture_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    fields = extract_header_fields(gray)
    hr_field = next((f for f in fields if f.field_name == "heart_rate_bpm"), None)
    assert hr_field is not None
    assert hr_field.field_value == "72"


def test_digitization_produces_nonzero_signal_with_plausible_snr(fixture_bytes):
    arr = np.frombuffer(fixture_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    result = digitize_lead(gray, ocr_paper_speed_mm_s=25.0, ocr_gain_mm_per_mV=10.0)

    assert result.signal.size > 100
    assert result.sampling_rate_hz == 500
    assert result.calibration_mv_per_pixel > 0
    assert result.calibration_ms_per_pixel > 0
    assert result.snr > 0
    # The trace must actually vary — a flat/zero signal means extraction failed silently.
    assert result.signal.std() > 0.01


def test_digitization_falls_back_gracefully_without_grid():
    """A blank image (no grid, no trace) must not crash — it should report
    grid_detected=False rather than fabricating a confident calibration."""
    blank = np.full((300, 300), 255, dtype=np.uint8)
    result = digitize_lead(blank)
    assert result.grid_detected is False
    assert result.calibration_source == "ocr_extracted"
