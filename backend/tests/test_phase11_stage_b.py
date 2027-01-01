"""Phase 11 — Stage B Automated ECG Digitization Test Suite (Closure Remediated).

Tests deterministic PDF loading, blank/corrupt inputs, grid/region detection,
asymmetric margins, multi-state calibration (including malformed/missing pulses),
structural layout & orientation validation, printed lead-label verification
(rejecting unfamiliar order, invalid labels, obscured labels, and 90/180/270
rotations), strict per-lead zero-lag acceptance without aggregate masking,
honest overlap/clipping/threshold reporting, faded contrast, uneven illumination,
and NPZ/JSON output integrity.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from digitization.pipeline import digitize_ecg_pdf, save_digitization_outputs
from digitization.schema import CalibrationState, LayoutType, LeadExtractionStatus
from digitization.source_loader import compute_sha256
from tests.fixtures.phase11.ecg_generator import (
    EcgRenderConfig,
    generate_synthetic_ecg_fixture,
    render_ecg_page,
)
from tests.fixtures.phase11.ecg_signal_math import (
    CalibrationPulseConfig,
    LEAD_NAMES_12,
    NoiseConfig,
    generate_12lead_ecg,
)

GENERATED_DIR = _BACKEND_DIR / "tests" / "fixtures" / "phase11" / "generated"
SAMPLE_ECG_PDF = GENERATED_DIR / "synthetic_ecg_sample.pdf"
SAMPLE_ECG_GT = GENERATED_DIR / "synthetic_ecg_sample_ground_truth.json"
SAMPLE_CTMT_PDF = GENERATED_DIR / "synthetic_ctmt_sample.pdf"


def _pil_to_pdf_bytes(img: Image.Image, dpi: int = 150) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PDF", resolution=dpi)
    return buf.getvalue()


def _load_font(size: int) -> ImageFont.ImageFont:
    for p in (
        "arial.ttf",
        "DejaVuSans.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        try:
            return ImageFont.truetype(p, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default(size=size)


def _sample_ecg_paths(tmp_path: Path) -> tuple[Path, Path]:
    if SAMPLE_ECG_PDF.is_file() and SAMPLE_ECG_GT.is_file():
        return SAMPLE_ECG_PDF, SAMPLE_ECG_GT
    fx = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42)
    pdf_path = tmp_path / "synthetic_ecg_sample.pdf"
    gt_path = tmp_path / "synthetic_ecg_sample_ground_truth.json"
    pdf_path.write_bytes(fx.pdf_bytes)
    gt_path.write_text(json.dumps(asdict(fx.ground_truth)))
    return pdf_path, gt_path


class TestSourceIntegrityBlankAndMalformedInputs:
    """Verify non-destructive loading, blank pages, corrupt inputs, and SHA-256 integrity."""

    def test_pristine_source_pdf_unmodified(self, tmp_path):
        pdf_path, gt_path = _sample_ecg_paths(tmp_path)
        hash_before = compute_sha256(pdf_path)

        res = digitize_ecg_pdf(
            pdf_path,
            ground_truth_json_path=gt_path,
        )

        hash_after = compute_sha256(pdf_path)
        assert hash_before == hash_after
        assert res.source_sha256 == hash_before
        assert res.errors == []

    def test_missing_file_returns_failed_result_without_crash(self):
        res = digitize_ecg_pdf("nonexistent_ecg_report_12345.pdf")
        assert res.calibration.state == CalibrationState.FAILED
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}
        assert len(res.errors) > 0

    def test_malformed_bytes_handled_gracefully(self):
        res = digitize_ecg_pdf(b"%PDF-corrupt-garbage-bytes")
        assert res.calibration.state == CalibrationState.FAILED
        assert res.leads == {}
        assert len(res.errors) > 0

    def test_blank_white_page_returns_unknown_with_zero_leads(self):
        blank_img = Image.new("RGB", (1650, 1275), (255, 255, 255))
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(blank_img, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert not res.calibration.is_calibrated
        assert res.leads == {}
        assert len(res.errors) > 0

    def test_non_ecg_ctmt_pdf_rejected_safely(self):
        if SAMPLE_CTMT_PDF.is_file():
            res = digitize_ecg_pdf(SAMPLE_CTMT_PDF)
        else:
            from tests.fixtures.phase11.ctmt_generator import generate_synthetic_ctmt_fixture

            ctmt_fx = generate_synthetic_ctmt_fixture(seed=7)
            res = digitize_ecg_pdf(ctmt_fx.pdf_bytes)
        assert res.layout == LayoutType.UNKNOWN
        assert not res.calibration.is_calibrated
        assert res.leads == {}

    def test_non_ecg_four_row_table_rejected_safely(self):
        # Simulate a ruled 4-row table with non-ECG text (must not be mistaken for 3x4_rhythm)
        img = Image.new("RGB", (1650, 1275), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        font = _load_font(16)
        for r in range(4):
            y = 200 + r * 220
            draw.line([(60, y), (1580, y)], fill=(0, 0, 0), width=2)
            draw.text((80, y - 30), f"STAGE {r + 1} WORKLOAD HR BP METS", fill=(0, 0, 0), font=font)
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(img, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}


class TestGridRegionAndAsymmetricMargins:
    """Verify plotting region bounding box, grid scales, and asymmetric margin handling."""

    @pytest.mark.parametrize("grid_style", ["pink", "green", "gray"])
    def test_millimeter_grid_styles_detected(self, grid_style: str):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", grid_style=grid_style, dpi=150),
            seed=101,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.grid.has_grid is True
        assert res.grid.grid_style == grid_style
        assert res.grid.px_per_mm is not None
        expected_px_mm = 150.0 / 25.4
        assert abs(res.grid.px_per_mm - expected_px_mm) < 0.15

    def test_plain_background_detected_without_grid(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", grid_style="plain", dpi=150),
            seed=102,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.grid.has_grid is False
        assert res.grid.grid_style == "plain"
        assert res.grid.px_per_mm is None
        assert res.calibration.state == CalibrationState.UNKNOWN
        assert res.calibration.is_calibrated is False
        assert all(lw.status == LeadExtractionStatus.UNCALIBRATED for lw in res.leads.values())

    def test_asymmetric_page_margins_do_not_break_extraction(self):
        gt = generate_12lead_ecg(seed=109)
        cfg = EcgRenderConfig(layout="3x4_rhythm", dpi=200)
        img = render_ecg_page(gt, cfg)
        # Pad left side by +120 white px so margins are strongly asymmetric (left=160 vs right=40)
        padded = Image.new("RGB", (img.width + 120, img.height), (255, 255, 255))
        padded.paste(img, (120, 0))
        gt_dict = {"sample_rate_hz": gt.sample_rate_hz, "duration_s": gt.duration_s, "clean_signals": gt.clean_signals}
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(padded, dpi=200), dpi=200, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.calibration.state == CalibrationState.DETECTED
        assert res.validation is not None
        assert res.validation["I"].meets_criteria is True
        assert res.validation["V4"].meets_criteria is True


class TestMultiStateCalibrationAndAmbiguity:
    """Verify explicit calibration states, prohibition of silent defaults, and malformed pulses."""

    def test_automatic_detected_calibration_standard(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(paper_speed_mm_s=25.0, voltage_gain_mm_mv=10.0, dpi=150),
            seed=103,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.calibration.state == CalibrationState.DETECTED
        assert res.calibration.is_calibrated is True
        assert res.calibration.paper_speed_mm_s == pytest.approx(25.0, abs=0.5)
        assert res.calibration.voltage_gain_mm_mv == pytest.approx(10.0, abs=0.5)

    @pytest.mark.parametrize("speed,gain", [(50.0, 10.0), (25.0, 5.0), (25.0, 20.0)])
    def test_automatic_detected_non_default_calibration(self, speed: float, gain: float):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(paper_speed_mm_s=speed, voltage_gain_mm_mv=gain, dpi=150),
            seed=104,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.calibration.state == CalibrationState.DETECTED
        assert res.calibration.paper_speed_mm_s == pytest.approx(speed, rel=0.05)
        assert res.calibration.voltage_gain_mm_mv == pytest.approx(gain, rel=0.05)

    def test_missing_pulse_forces_unknown_calibration_and_uncalibrated_leads(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(include_calibration_pulse=False, dpi=150),
            seed=105,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.calibration.state == CalibrationState.UNKNOWN
        assert res.calibration.is_calibrated is False
        assert res.calibration.paper_speed_mm_s is None
        assert res.calibration.voltage_gain_mm_mv is None
        for lw in res.leads.values():
            assert lw.is_calibrated is False
            assert lw.status == LeadExtractionStatus.UNCALIBRATED
            assert lw.voltage_mv is None
            assert lw.time_seconds is None
            assert len(lw.raw_y_pixels) > 0

    def test_malformed_inconsistent_pulses_fail_calibration(self):
        # Generate clean 10 mm/mV page, then corrupt row 0 pulse height (~25 px vs 59 px in rows 1/2)
        gt = generate_12lead_ecg(seed=110)
        cfg = EcgRenderConfig(layout="3x4_rhythm", voltage_gain_mm_mv=10.0, dpi=150)
        img = render_ecg_page(gt, cfg)
        draw = ImageDraw.Draw(img)
        # Row 0 baseline at 150 DPI: grid_top=120, grid_bottom=1230, row_h=277.5 -> b_y = 286.5
        by0 = int(round(120 + 0.6 * ((1230 - 120) / 4.0)))
        draw.rectangle([30, by0 - 70, 64, by0 + 2], fill=(255, 255, 255))
        draw.line(
            [(30, by0), (32, by0), (32, by0 - 25), (58, by0 - 25), (58, by0), (65, by0)],
            fill=(0, 0, 0),
            width=2,
        )
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(img, dpi=150), dpi=150)
        assert res.calibration.state == CalibrationState.FAILED
        assert not res.calibration.is_calibrated

    def test_user_supplied_calibration_state(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(include_calibration_pulse=False, grid_style="plain", dpi=150),
            seed=106,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, user_speed_mm_s=25.0, user_gain_mm_mv=10.0)
        assert res.calibration.state == CalibrationState.USER_SUPPLIED
        assert res.calibration.is_calibrated is True
        assert res.calibration.paper_speed_mm_s == 25.0
        assert res.calibration.voltage_gain_mm_mv == 10.0

    def test_partial_user_calibration_fails_explicitly(self):
        fix = generate_synthetic_ecg_fixture(EcgRenderConfig(dpi=150), seed=107)
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, user_speed_mm_s=25.0, user_gain_mm_mv=None)
        assert res.calibration.state == CalibrationState.FAILED
        assert res.calibration.is_calibrated is False

    def test_ground_truth_known_calibration_state(self):
        fix = generate_synthetic_ecg_fixture(EcgRenderConfig(dpi=150), seed=108)
        res = digitize_ecg_pdf(
            fix.pdf_bytes,
            dpi=150,
            ground_truth_calibration={"paper_speed_mm_s": 25.0, "voltage_gain_mm_mv": 10.0},
        )
        assert res.calibration.state == CalibrationState.GROUND_TRUTH_KNOWN
        assert res.calibration.is_calibrated is True


class TestLayoutOrientationAndLeadIdentityVerification:
    """Ensure layout & lead identities are verified visually and never guessed under ambiguity."""

    @pytest.mark.parametrize("angle_deg", [90.0, 180.0, 270.0])
    def test_gross_rotations_rejected_with_no_guessed_leads(self, angle_deg: float):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", rotation_deg=angle_deg, dpi=150),
            seed=401,
        )
        # With auto_orient=False, all gross rotations remain rejected with no guessed leads
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, auto_orient=False)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}
        # With default auto_orient=True, 180-deg remains deferred/rejected
        if angle_deg == 180.0:
            res_auto = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
            assert res_auto.layout == LayoutType.UNKNOWN
            assert res_auto.leads == {}

    def test_invalid_non_ecg_lead_labels_rejected(self):
        gt = generate_12lead_ecg(seed=402)
        cfg = EcgRenderConfig(layout="3x4_rhythm", include_calibration_pulse=False, dpi=150)
        img = render_ecg_page(gt, cfg)
        draw = ImageDraw.Draw(img)
        font = _load_font(15)
        grid_left, grid_top = 30, 120
        row_h = (1230 - 120) / 4.0
        col_w = (1620 - 30) / 4.0
        # Overwrite lead label positions cleanly with white patch + invalid labels CH1..CH12
        idx = 1
        for r in range(3):
            by = grid_top + (r + 0.6) * row_h
            for c in range(4):
                lx = int(grid_left + c * col_w)
                ly = int(by - 25 * 1.5)
                draw.rectangle([lx - 2, ly - 2, lx + 55, int(by - 10)], fill=(255, 255, 255))
                draw.text((lx, ly), f"CH{idx}", fill=(0, 0, 0), font=font)
                idx += 1
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(img, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}

    def test_unfamiliar_swapped_lead_order_rejected(self):
        gt = generate_12lead_ecg(seed=403)
        cfg = EcgRenderConfig(layout="3x4_rhythm", include_calibration_pulse=False, dpi=150)
        img = render_ecg_page(gt, cfg)
        draw = ImageDraw.Draw(img)
        font = _load_font(15)
        grid_left, grid_top = 30, 120
        row_h = (1230 - 120) / 4.0
        col_w = (1620 - 30) / 4.0
        # Write unfamiliar Cabrera / reversed order across all 12 slots
        swapped = [
            ["V6", "V3", "aVF", "III"],
            ["V5", "V2", "aVL", "II"],
            ["V4", "V1", "aVR", "I"],
        ]
        for r in range(3):
            by = grid_top + (r + 0.6) * row_h
            for c in range(4):
                lx = int(grid_left + c * col_w)
                ly = int(by - 25 * 1.5)
                draw.rectangle([lx - 2, ly - 2, lx + 55, int(by - 10)], fill=(255, 255, 255))
                draw.text((lx, ly), swapped[r][c], fill=(0, 0, 0), font=font)
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(img, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}

    def test_obscured_missing_lead_labels_rejected(self):
        gt = generate_12lead_ecg(seed=404)
        cfg = EcgRenderConfig(layout="3x4_rhythm", include_calibration_pulse=False, dpi=150)
        img = render_ecg_page(gt, cfg)
        draw = ImageDraw.Draw(img)
        grid_left, grid_top = 30, 120
        row_h = (1230 - 120) / 4.0
        col_w = (1620 - 30) / 4.0
        for r in range(3):
            by = grid_top + (r + 0.6) * row_h
            for c in range(4):
                lx = int(grid_left + c * col_w)
                ly = int(by - 25 * 1.5)
                draw.rectangle([lx - 2, ly - 2, lx + 55, int(by - 10)], fill=(255, 255, 255))
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(img, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}


class TestStrictPerLeadAcceptanceAndFailureTransparency:
    """Enforce zero-lag per-lead targets without average masking and honest failure flags."""

    def test_200dpi_3x4_rhythm_all_13_traces_strict_zero_lag_pass(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", dpi=200),
            seed=42,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
        }
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=200, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.validation is not None
        assert len(res.validation) == 13

        for trace_name in list(LEAD_NAMES_12) + ["II_rhythm"]:
            m = res.validation[trace_name]
            lw = res.leads[trace_name]
            assert lw.status == LeadExtractionStatus.SUCCESS, f"{trace_name} status={lw.status} ({lw.error_message})"
            assert m.pearson_r is not None and m.pearson_r >= 0.95, f"200dpi {trace_name} r0={m.pearson_r}"
            assert m.mae_mv is not None and m.mae_mv <= 0.05, f"200dpi {trace_name} mae={m.mae_mv}"
            assert m.time_offset_s is not None and abs(m.time_offset_s) <= 0.02, f"200dpi {trace_name} dt={m.time_offset_s}"
            assert m.acceptance_status == "PASSED"
            assert m.meets_criteria is True

    def test_150dpi_sample_transparent_per_lead_and_avl_below_threshold(self, tmp_path):
        pdf_path, gt_path = _sample_ecg_paths(tmp_path)
        res = digitize_ecg_pdf(
            pdf_path,
            ground_truth_json_path=gt_path,
        )
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.calibration.state == CalibrationState.DETECTED
        assert res.validation is not None

        # High-SNR leads must meet strict zero-lag criteria individually (no averaging)
        for lead in ("I", "II", "III", "V2", "V3", "V4", "V5", "V6", "II_rhythm"):
            m = res.validation[lead]
            assert m.meets_criteria is True, f"{lead} failed strict: {m}"
            assert m.acceptance_status == "PASSED"
            assert m.pearson_r >= 0.95
            assert m.mae_mv <= 0.05
            assert abs(m.time_offset_s) <= 0.02

        # Low-amplitude aVL at 150 DPI MUST NOT be counted as PASSED if r < 0.95
        m_avl = res.validation["aVL"]
        assert m_avl.mae_mv is not None and m_avl.mae_mv <= 0.05
        assert m_avl.pearson_r < 0.95
        assert m_avl.meets_criteria is False
        assert m_avl.acceptance_status == "BELOW_CORRELATION_THRESHOLD"

    def test_6x2_layout_col1_timing_fixed_and_strict_per_lead(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="6x2", dpi=150),
            seed=42,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
        }
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_6X2
        assert res.validation is not None
        # Verify Column 1 timing offset is zero-lag aligned (<= 0.004 s) and V1..V6 strict pass
        for lead in ("I", "II", "III", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"):
            m = res.validation[lead]
            assert abs(m.time_offset_s) <= 0.004, f"6x2 {lead} dt={m.time_offset_s}"
            assert m.pearson_r >= 0.95, f"6x2 {lead} r0={m.pearson_r}"
            assert m.mae_mv <= 0.05, f"6x2 {lead} mae={m.mae_mv}"
            assert m.meets_criteria is True

    def test_20mv_gain_v2_unclipped_passes_while_overlap_flagged(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", voltage_gain_mm_mv=20.0, dpi=150),
            seed=42,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
        }
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.calibration.voltage_gain_mm_mv == pytest.approx(20.0, abs=0.5)
        # V2 (-1.33 mV S-wave) must now extract unclipped cleanly (zero-lag r >= 0.95 & mae <= 0.05)!
        assert res.validation["V2"].meets_criteria is True
        assert res.validation["V2"].pearson_r >= 0.97
        # Physically collided Row 0/1 R-wave must NOT report false PASSED
        assert res.validation["V4"].meets_criteria is False

    def test_50mms_overflow_flagged_never_clean_success(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", paper_speed_mm_s=50.0, dpi=150),
            seed=42,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
        }
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict)
        assert res.calibration.paper_speed_mm_s == pytest.approx(50.0, abs=1.0)
        for lw in res.leads.values():
            assert lw.status == LeadExtractionStatus.OVERLAP_OR_CLIPPED
            assert lw.status != LeadExtractionStatus.SUCCESS

    def test_12x1_5mv_clean_and_10mv_overlap_flagged(self):
        # 5 mm/mV: non-overlapping 12x1
        fix5 = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="12x1", voltage_gain_mm_mv=5.0, dpi=150),
            seed=42,
        )
        gt5 = {"sample_rate_hz": fix5.ground_truth.sample_rate_hz, "duration_s": fix5.ground_truth.duration_s, "clean_signals": fix5.ground_truth.clean_signals}
        res5 = digitize_ecg_pdf(fix5.pdf_bytes, dpi=150, ground_truth_data=gt5)
        assert res5.layout == LayoutType.LAYOUT_12X1
        for lead in ("I", "II", "III", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"):
            assert res5.validation[lead].meets_criteria is True, f"12x1@5mV {lead}: {res5.validation[lead]}"

        # 10 mm/mV: overlapping synchronous QRS collisions must NEVER claim clean SUCCESS
        fix10 = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="12x1", voltage_gain_mm_mv=10.0, dpi=150),
            seed=42,
        )
        res10 = digitize_ecg_pdf(fix10.pdf_bytes, dpi=150)
        assert res10.layout == LayoutType.LAYOUT_12X1
        assert res10.leads["V2"].status == LeadExtractionStatus.OVERLAP_OR_CLIPPED
        assert res10.leads["V5"].status == LeadExtractionStatus.OVERLAP_OR_CLIPPED

    def test_calibration_pulse_excluded_from_physiological_waveform(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", include_calibration_pulse=True, dpi=150),
            seed=203,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        lead_i = res.leads["I"]
        assert lead_i.voltage_mv is not None
        early_samples = np.asarray(lead_i.voltage_mv[:15], dtype=np.float64)
        early_valid = early_samples[~np.isnan(early_samples)]
        assert np.max(np.abs(early_valid)) < 0.25


class TestNoiseMissingContrastIlluminationAndOutputs:
    """Verify faded contrast, uneven illumination, noise, missing leads, and NPZ/JSON."""

    def test_faded_contrast_and_uneven_illumination_recovery(self):
        gt = generate_12lead_ecg(seed=501)
        cfg = EcgRenderConfig(layout="3x4_rhythm", dpi=200)
        img = render_ecg_page(gt, cfg)
        # Reduce contrast to 0.50 (faded ink) + apply horizontal illumination shadow gradient (0.65..1.0)
        faded = ImageEnhance.Contrast(img).enhance(0.50)
        arr = np.asarray(faded, dtype=np.float32)
        h, w, _ = arr.shape
        grad = np.linspace(0.65, 1.0, w, dtype=np.float32)[None, :, None]
        shaded = np.clip(arr * grad, 0, 255).astype(np.uint8)

        gt_dict = {"sample_rate_hz": gt.sample_rate_hz, "duration_s": gt.duration_s, "clean_signals": gt.clean_signals}
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(Image.fromarray(shaded), dpi=200), dpi=200, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.calibration.state == CalibrationState.DETECTED
        assert res.validation is not None
        assert res.validation["I"].mae_mv <= 0.05
        assert res.validation["V4"].pearson_r >= 0.95
        assert res.validation["V6"].pearson_r >= 0.95

    def test_extreme_washed_out_contrast_fails_safely(self):
        gt = generate_12lead_ecg(seed=502)
        img = render_ecg_page(gt, EcgRenderConfig(layout="3x4_rhythm", dpi=150))
        # Wash out image contrast so ink delta < min_contrast_delta floor
        washed = ImageEnhance.Contrast(img).enhance(0.05)
        res = digitize_ecg_pdf(_pil_to_pdf_bytes(washed, dpi=150), dpi=150)
        assert res.layout == LayoutType.UNKNOWN
        assert res.leads == {}

    def test_clean_vs_noisy_benchmark_separation(self):
        noise_cfg = NoiseConfig(
            baseline_wander_amplitude_mv=0.05,
            muscle_noise_std_mv=0.015,
            powerline_amplitude_mv=0.015,
        )
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", dpi=150),
            noise_config=noise_cfg,
            use_noisy_signal_for_rendering=True,
            seed=301,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
            "noisy_signals": fix.ground_truth.noisy_signals,
        }
        res_vs_noisy = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict, use_noisy_ground_truth=True)
        res_vs_clean = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict, use_noisy_ground_truth=False)
        assert res_vs_noisy.validation["II"].mae_mv <= res_vs_clean.validation["II"].mae_mv + 0.01
        assert res_vs_noisy.validation["II"].pearson_r >= 0.90

    def test_missing_lead_flagged_explicitly(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", dpi=150),
            missing_leads=["V3"],
            seed=302,
        )
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150)
        assert res.leads["V3"].status == LeadExtractionStatus.MISSING_LEAD
        assert "Flatline" in (res.leads["V3"].error_message or "")
        assert res.leads["I"].status == LeadExtractionStatus.SUCCESS

    def test_mild_rotation_tilt_and_blur(self):
        fix = generate_synthetic_ecg_fixture(
            EcgRenderConfig(layout="3x4_rhythm", rotation_deg=1.5, low_quality_blur_radius=0.6, dpi=150),
            seed=303,
        )
        gt_dict = {
            "sample_rate_hz": fix.ground_truth.sample_rate_hz,
            "duration_s": fix.ground_truth.duration_s,
            "clean_signals": fix.ground_truth.clean_signals,
        }
        res = digitize_ecg_pdf(fix.pdf_bytes, dpi=150, ground_truth_data=gt_dict)
        assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
        assert res.validation is not None
        assert res.validation["I"].pearson_r >= 0.90

    def test_output_serialization_json_and_npz_loadable(self, tmp_path):
        pdf_path, gt_path = _sample_ecg_paths(tmp_path)
        res = digitize_ecg_pdf(
            pdf_path,
            ground_truth_json_path=gt_path,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            paths = save_digitization_outputs(res, tmpdir, base_name="test_ecg_out")
            report_path = Path(paths["report_json"])
            npz_path = Path(paths["waveforms_npz"])
            assert report_path.is_file()
            assert npz_path.is_file()

            with open(report_path, "r", encoding="utf-8") as f:
                rep = json.load(f)
            assert rep["layout"] == "3x4_rhythm"
            assert rep["calibration"]["state"] == "DETECTED"

            rep_text = json.dumps(rep).lower()
            assert "ssn" not in rep_text
            assert "patient_name" not in rep_text

            with np.load(npz_path) as npz:
                for lead in LEAD_NAMES_12:
                    assert f"{lead}_voltage_mv" in npz
                    assert f"{lead}_time_s" in npz
                    arr = npz[f"{lead}_voltage_mv"]
                    assert arr.dtype == np.float32
                    assert len(arr) > 50


class TestStageBExportSafetyAndNaming:
    def test_multipage_export_with_uuid_doc_id_omits_phi_and_preserves_both_pages(self, capsys):
        import io
        import uuid
        import pypdfium2 as pdfium
        from PIL import Image
        from scripts.digitize_ecg import main as digitize_cli

        fix0 = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=401)
        fix1 = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=402)

        def _pdf_to_pil(pdf_bytes: bytes) -> Image.Image:
            doc = pdfium.PdfDocument(pdf_bytes)
            img = doc[0].render(scale=150 / 72).to_pil().convert("RGB")
            doc.close()
            return img

        im0, im1 = _pdf_to_pil(fix0.pdf_bytes), _pdf_to_pil(fix1.pdf_bytes)
        buf = io.BytesIO()
        im0.save(buf, format="PDF", resolution=150.0, save_all=True, append_images=[im1])
        two_page_pdf = buf.getvalue()

        with tempfile.TemporaryDirectory() as tmpdir:
            phi_dir = Path(tmpdir) / "PATIENT_JOHN_DOE_FOLDER"
            phi_dir.mkdir()
            pdf_path = phi_dir / "PATIENT_JOHN_DOE_MRN12345.pdf"
            pdf_path.write_bytes(two_page_pdf)

            out_dir = Path(tmpdir) / "exports"
            doc_uuid = str(uuid.uuid4())

            assert digitize_cli([str(pdf_path), "--page", "0", "--doc-id", doc_uuid, "--out", str(out_dir), "--json"]) == 0
            assert digitize_cli([str(pdf_path), "--page", "1", "--doc-id", doc_uuid, "--out", str(out_dir), "--json"]) == 0

            captured = capsys.readouterr()
            combined_stdout = (captured.out + captured.err).lower()
            for leaked in ("john", "doe", "mrn12345", "patient_john_doe"):
                assert leaked not in combined_stdout

            p0_json = out_dir / f"{doc_uuid}_page_0_report.json"
            p0_npz = out_dir / f"{doc_uuid}_page_0_waveforms.npz"
            p1_json = out_dir / f"{doc_uuid}_page_1_report.json"
            p1_npz = out_dir / f"{doc_uuid}_page_1_waveforms.npz"

            for f in (p0_json, p0_npz, p1_json, p1_npz):
                assert f.is_file(), f"Missing expected export file: {f}"

            rep0 = json.loads(p0_json.read_text(encoding="utf-8"))
            rep1 = json.loads(p1_json.read_text(encoding="utf-8"))
            assert rep0["source_file"] == doc_uuid and rep0["page_index"] == 0
            assert rep1["source_file"] == doc_uuid and rep1["page_index"] == 1
            for rep_blob in (p0_json.read_text(encoding="utf-8").lower(), p1_json.read_text(encoding="utf-8").lower()):
                for leaked in ("john", "doe", "mrn12345", "patient_john_doe"):
                    assert leaked not in rep_blob

            # Repeating the same doc_id and page without --overwrite must fail and preserve existing files
            before_json_bytes = p0_json.read_bytes()
            before_npz_bytes = p0_npz.read_bytes()
            rc_dup = digitize_cli([str(pdf_path), "--page", "0", "--doc-id", doc_uuid, "--out", str(out_dir)])
            assert rc_dup == 1
            err_out = capsys.readouterr().err.lower()
            assert "collision" in err_out
            assert p0_json.read_bytes() == before_json_bytes
            assert p0_npz.read_bytes() == before_npz_bytes

    def test_failed_pdf_load_produces_no_export_and_no_phi_leak(self, capsys):
        from scripts.digitize_ecg import main as digitize_cli

        with tempfile.TemporaryDirectory() as tmpdir:
            phi_dir = Path(tmpdir) / "PATIENT_JANE_SMITH"
            phi_dir.mkdir()
            bad_pdf = phi_dir / "JANE_SMITH_MRN99999.pdf"
            bad_pdf.write_bytes(b"%PDF-corrupt-bytes")
            out_dir = Path(tmpdir) / "exports"

            rc = digitize_cli([str(bad_pdf), "--page", "0", "--out", str(out_dir), "--json"])
            assert rc == 1
            captured = capsys.readouterr()
            blob = (captured.out + captured.err).lower()
            for leaked in ("jane", "smith", "mrn99999", "patient_jane_smith"):
                assert leaked not in blob
            assert not out_dir.exists() or list(out_dir.iterdir()) == []
