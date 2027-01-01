"""Comprehensive Stage C tests for the standalone `alpha` CTMT PDF parser.

Tests both embedded text (vector) and real local Tesseract OCR (raster) PDFs
against `ml/datasets/synthetic_ctmt_report.py` (`CtmtGroundTruth`) — using
ground truth only for assertions, never inside the parser.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))
sys.path.insert(0, str(ROOT / "backend"))

import synthetic_ctmt_report as c
import synthetic_render as sr
from ctmt_extraction.alpha_parser import parse_alpha_ctmt_pdf


def _assert_matches_alpha_truth(res, truth: c.CtmtGroundTruth, expected_method: str, expected_page: int = 1) -> None:
    assert res.template == "alpha"
    assert expected_method in res.extraction_methods_used
    assert expected_page in res.source_pages_analyzed

    # Summary fields
    for key in ("resting_hr", "max_hr", "resting_bp", "peak_bp", "exercise_duration", "max_mets"):
        gt = truth.field(key)
        got = res.summary[key]
        if gt.status == "present":
            assert got.status == "extracted", f"{key}: expected extracted, got {got}"
            assert got.value == gt.value, f"{key}: {got.value} != {gt.value}"
            assert got.unit == gt.unit
            assert got.source_page == expected_page
            assert got.extraction_method == expected_method
            assert got.original_text is not None and gt.printed_text in got.original_text
            if gt.numeric is not None:
                assert got.numeric == pytest.approx(gt.numeric, abs=1e-6)
            if key in ("resting_bp", "peak_bp"):
                sys_v, dia_v = map(float, gt.value.split("/"))
                assert got.systolic == sys_v and got.diastolic == dia_v
        else:
            assert got.status == gt.status

    # Stage & recovery rows
    for phase in c.PHASE_LABELS:
        assert phase in res.stages, f"Missing phase {phase}"
        row = res.stages[phase]
        for col_key, gt_suffix in (
            ("total_time", "total_time"),
            ("stage_time", "stage_time"),
            ("speed_kmh", "speed_kmh"),
            ("grade_pct", "grade_pct"),
            ("hr_bpm", "hr_bpm"),
            ("mets", "mets"),
            ("st_ii_mm", "st_ii_mm"),
            ("st_v1_mm", "st_v1_mm"),
            ("st_v5_mm", "st_v5_mm"),
        ):
            gt = truth.field(f"stage.{phase}.{gt_suffix}")
            got = row[col_key]
            assert got.status == ("extracted" if gt.status == "present" else gt.status), (
                f"stage.{phase}.{gt_suffix}: got {got.status}, expected {gt.status}"
            )
            assert got.source_page == expected_page
            assert got.extraction_method == expected_method
            if gt.status == "present":
                assert got.value == gt.value
                assert got.unit == gt.unit
                if gt.numeric is not None:
                    assert got.numeric == pytest.approx(gt.numeric, abs=1e-6)
            elif gt.status == "not_applicable":
                assert got.value is None
                assert got.original_text == "-"
            elif gt.status == "missing":
                assert got.value is None
                assert got.original_text == "--"

        gt_s = truth.field(f"stage.{phase}.bp_sys")
        gt_d = truth.field(f"stage.{phase}.bp_dia")
        got_bp = row["bp"]
        assert got_bp.source_page == expected_page
        assert got_bp.extraction_method == expected_method
        if gt_s.status == "present":
            assert got_bp.status == "extracted"
            assert got_bp.value == f"{gt_s.value}/{gt_d.value}"
            assert got_bp.systolic == gt_s.numeric
            assert got_bp.diastolic == gt_d.numeric
        else:
            assert got_bp.status == "missing"
            assert got_bp.value is None
            assert got_bp.original_text == "--"


def test_alpha_vector_embedded_text_full_extraction():
    rep = c.make_report(style="alpha", seed=7, phi_like_lines=True)
    res = parse_alpha_ctmt_pdf(rep.pdf_bytes(vector=True))

    _assert_matches_alpha_truth(res, rep.truth, expected_method="embedded_text", expected_page=1)
    assert res.review_required is False
    assert res.review_reasons == []
    assert res.errors == []

    # max_hr comes from printed "Max HR" summary, separate from peak_exercise row HR
    assert res.summary["max_hr"].value == rep.truth.field("max_hr").value
    assert res.stages["peak_exercise"]["hr_bpm"].value == rep.truth.field("stage.peak_exercise.hr_bpm").value


def test_alpha_raster_local_ocr_full_extraction():
    rep = c.make_report(style="alpha", seed=11, phi_like_lines=True)
    res = parse_alpha_ctmt_pdf(rep.pdf_bytes(vector=False, dpi=200), ocr_dpi=200)

    _assert_matches_alpha_truth(res, rep.truth, expected_method="local_ocr", expected_page=1)
    assert res.review_required is False
    assert res.review_reasons == []
    assert res.errors == []


@pytest.mark.parametrize("vector", [True, False])
def test_missing_values_preserve_column_alignment_and_trigger_review(vector):
    # Note: generator takes stage-level keys without "stage." prefix; truth uses "stage.<phase>.<col>"
    rep = c.make_report(style="alpha", seed=11, phi_like_lines=True, missing=("peak_bp", "stage_2.mets", "recovery_1.bp"))
    assert rep.truth.field("peak_bp").status == "missing"
    assert rep.truth.field("stage.stage_2.mets").status == "missing"
    assert rep.truth.field("stage.recovery_1.bp_sys").status == "missing"
    assert rep.truth.field("stage.recovery_1.bp_dia").status == "missing"

    dpi = 200 if vector else 220
    pdf = rep.pdf_bytes(vector=vector, dpi=dpi)
    res = parse_alpha_ctmt_pdf(pdf, ocr_dpi=dpi)

    expected_method = "embedded_text" if vector else "local_ocr"
    _assert_matches_alpha_truth(res, rep.truth, expected_method=expected_method, expected_page=1)
    assert res.review_required is True

    # Missing middle cell in stage_2 (mets) must not shift st_ii_mm / st_v1_mm / st_v5_mm
    assert res.stages["stage_2"]["mets"].status == "missing"
    assert res.stages["stage_2"]["st_ii_mm"].value == rep.truth.field("stage.stage_2.st_ii_mm").value
    assert res.stages["stage_2"]["st_v1_mm"].value == rep.truth.field("stage.stage_2.st_v1_mm").value
    assert res.stages["stage_2"]["st_v5_mm"].value == rep.truth.field("stage.stage_2.st_v5_mm").value

    # Missing middle cell in recovery_1 (bp) must not shift mets / st_*
    assert res.stages["recovery_1"]["bp"].status == "missing"
    assert res.stages["recovery_1"]["mets"].value == rep.truth.field("stage.recovery_1.mets").value
    assert res.stages["recovery_1"]["st_ii_mm"].value == rep.truth.field("stage.recovery_1.st_ii_mm").value


def test_inapplicable_cells_do_not_trigger_missing_warnings():
    rep = c.make_report(style="alpha", seed=3)
    res = parse_alpha_ctmt_pdf(rep.pdf_bytes(vector=True))

    # Recovery rows have '-' for speed_kmh and grade_pct -> not_applicable, no missing warning
    assert res.stages["recovery_1"]["speed_kmh"].status == "not_applicable"
    assert res.stages["recovery_1"]["speed_kmh"].original_text == "-"
    assert res.stages["recovery_1"]["speed_kmh"].source_page == 1
    assert res.review_required is False


def test_conflicting_and_malformed_values_are_flagged_ambiguous():
    s = sr.Scene(210.0, 297.0)
    s.add(sr.Text(10, 14, "TREADMILL EXERCISE TEST REPORT", 5.0, bold=True))
    s.add(sr.Text(10, 38, "Resting HR: 72 bpm", 3.0))
    s.add(sr.Text(10, 44, "Max HR: 160 bpm", 3.0))
    s.add(sr.Text(10, 50, "Max HR: 175 bpm", 3.0))             # conflicting duplicate
    s.add(sr.Text(10, 56, "Resting BP: 99/?? mmHg", 3.0))      # malformed BP
    s.add(sr.Text(10, 62, "Peak BP: 170/80 mmHg", 3.0))
    s.add(sr.Text(10, 68, "Exercise time: 09:00", 3.0))
    s.add(sr.Text(10, 74, "Max METs: 10.2", 3.0))

    pdf = sr.build_pdf([sr.scene_to_pdf_page(s)])
    res = parse_alpha_ctmt_pdf(pdf)

    assert res.template == "alpha"
    assert res.summary["max_hr"].status == "ambiguous"
    assert res.summary["max_hr"].value is None
    assert res.summary["resting_bp"].status == "ambiguous"
    assert res.summary["resting_bp"].value is None
    assert res.summary["resting_hr"].status == "extracted"
    assert res.review_required is True
    assert any(r.startswith("ambiguous_fields:") for r in res.review_reasons)


def test_multipage_source_page_attribution_on_page_2():
    cover = sr.Scene(210.0, 297.0)
    cover.add(sr.Text(10, 20, "COVER PAGE - SYNTHETIC MULTIPAGE TEST", 4.0, bold=True))
    rep = c.make_report(style="alpha", seed=9)
    pdf = sr.build_pdf([sr.scene_to_pdf_page(cover), sr.scene_to_pdf_page(rep.scenes[0])])

    res = parse_alpha_ctmt_pdf(pdf)
    assert res.template == "alpha"
    assert res.page_count == 2
    assert res.summary["resting_hr"].source_page == 2
    assert res.summary["peak_bp"].source_page == 2
    assert res.stages["stage_1"]["hr_bpm"].source_page == 2
    assert res.stages["recovery_1"]["speed_kmh"].source_page == 2


@pytest.mark.parametrize("style", ["beta", "gamma"])
def test_non_alpha_templates_return_unknown_and_require_review(style):
    rep = c.make_report(style=style, seed=1)
    res = parse_alpha_ctmt_pdf(rep.pdf_bytes(vector=True))

    assert res.template == "unknown"
    assert res.review_required is True
    assert "unsupported_or_non_alpha_template" in res.review_reasons


def test_unavailable_ocr_is_reported_explicitly_not_as_missing_data(monkeypatch):
    rep = c.make_report(style="alpha", seed=4)
    raster_pdf = rep.pdf_bytes(vector=False, dpi=150)

    class FakeTesseractNotFoundError(Exception):
        pass

    class FakePytesseract:
        TesseractNotFoundError = FakeTesseractNotFoundError
        Output = type("Output", (), {"DICT": "dict"})

        @staticmethod
        def image_to_data(*args, **kwargs):
            raise FakeTesseractNotFoundError("tesseract not found")

    monkeypatch.setitem(sys.modules, "pytesseract", FakePytesseract)

    res = parse_alpha_ctmt_pdf(raster_pdf)
    assert res.review_required is True
    assert any("tesseract_not_found" in e for e in res.errors)
    assert res.summary == {}
    assert res.stages == {}
