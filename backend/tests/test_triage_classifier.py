"""
Unit tests for app/ml/triage/classify.py against synthetic fixtures for
all four document types (§7.0). Pure function tests — no Postgres needed.
"""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "datasets"))
from synthetic_document_fixtures import (
    render_out_of_scope_fixture,
    render_tmt_median_capture_fixture,
    render_tmt_summary_table_fixture,
)
from synthetic_ecg_fixture import render_ecg_fixture

from app.ml.triage.classify import classify_document
from app.models.enums import DocumentType, PhaseName


def _to_gray(png_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)


def test_classifies_ecg_rhythm_strip():
    result = classify_document(_to_gray(render_ecg_fixture()))
    assert result.document_type == DocumentType.ecg_rhythm_strip
    assert result.rejection_reason is None
    assert result.phase_name is None  # a resting ECG has no exercise phase


def test_classifies_tmt_summary_table():
    result = classify_document(_to_gray(render_tmt_summary_table_fixture()))
    assert result.document_type == DocumentType.tmt_summary_table
    assert result.rejection_reason is None


def test_classifies_tmt_median_capture_and_extracts_phase():
    result = classify_document(_to_gray(render_tmt_median_capture_fixture("Peak Exercise")))
    assert result.document_type == DocumentType.tmt_stage_median_capture
    assert result.phase_name == PhaseName.peak_exercise
    assert result.rejection_reason is None


@pytest.mark.parametrize("phase_label,expected", [
    ("Stage 1", PhaseName.stage_1),
    ("Stage 3", PhaseName.stage_3),
    ("Recovery 2", PhaseName.recovery_2),
    ("Supine", PhaseName.supine),
])
def test_phase_name_detection_across_all_phases(phase_label, expected):
    result = classify_document(_to_gray(render_tmt_median_capture_fixture(phase_label)))
    assert result.document_type == DocumentType.tmt_stage_median_capture
    assert result.phase_name == expected


def test_illegible_phase_name_leaves_phase_null_not_misassigned():
    """§7.0 point 4: if the phase name can't be read, it must stay null
    for manual tagging — never silently assigned to the wrong phase."""
    result = classify_document(_to_gray(render_tmt_median_capture_fixture("???unreadable???")))
    assert result.document_type == DocumentType.tmt_stage_median_capture
    assert result.phase_name is None


@pytest.mark.parametrize("phase_label,expected", [
    # [EVIDENCE-2]: real vendors write ordinals adjacent to punctuation
    # in several ways — all of these must resolve to the same phase.
    ("Recovery(1)", PhaseName.recovery_1),
    ("Recovery(3)", PhaseName.recovery_3),
    ("Recovery : (1)", PhaseName.recovery_1),
    ("BRUCE:Stage 2(3:00)", PhaseName.stage_2),
])
def test_phase_ordinal_detection_across_punctuation_variants(phase_label, expected):
    result = classify_document(_to_gray(render_tmt_median_capture_fixture(phase_label)))
    assert result.phase_name == expected


@pytest.mark.parametrize("phase_label", [
    "Recovery(1:00)",     # elapsed time, not ordinal "1"
    "Recovery(5:12)",     # elapsed time, not ordinal "5"
    "Recovery : (00:03)", # elapsed time, no ordinal at all
])
def test_elapsed_time_recovery_labels_never_misread_as_ordinal(phase_label):
    """[EVIDENCE-2] regression test: some vendors label recovery captures
    by elapsed mm:ss instead of an ordinal index. Reading "Recovery(1:00)"
    as recovery_1 would be a silent misassignment — it must stay null for
    manual tagging instead (§7.0 point 4)."""
    result = classify_document(_to_gray(render_tmt_median_capture_fixture(phase_label)))
    assert result.phase_name is None


def test_rejects_out_of_scope_xray_with_specific_reason():
    result = classify_document(_to_gray(render_out_of_scope_fixture("CHEST X-RAY REPORT")))
    assert result.document_type == DocumentType.out_of_scope
    assert result.rejection_reason is not None
    assert "X-RAY" in result.rejection_reason or "x-ray" in result.rejection_reason.lower()


def test_rejects_out_of_scope_blood_panel():
    result = classify_document(_to_gray(render_out_of_scope_fixture("COMPLETE BLOOD COUNT (CBC) REPORT")))
    assert result.document_type == DocumentType.out_of_scope
    assert result.rejection_reason is not None


def test_blank_page_rejected_not_defaulted_to_ecg():
    blank = np.full((400, 400), 255, dtype=np.uint8)
    result = classify_document(blank)
    assert result.document_type == DocumentType.out_of_scope
    assert result.rejection_reason is not None
