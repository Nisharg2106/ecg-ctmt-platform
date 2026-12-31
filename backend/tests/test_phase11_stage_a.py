"""
Comprehensive Automated Test Suite for Phase 11 — Stage A.

Verifies:
1. 12-lead ECG physiological signal mathematics, limb-lead consistency,
   clean/noise separation, calibration pulse isolation, layout rendering,
   reproducibility, and PDF compilation.
2. CTMT multi-vendor report generation, structured ground-truth alignment,
   missing/ambiguous field tracking, and multi-page integrity.
3. Local, read-only PDF census tool: privacy guarantees (zero PHI leakage),
   cautious feasibility classifications, non-destructive read-only assertions,
   corrupt/empty file handling, and overwrite protection.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest

from scripts.pdf_census import (
    ERR_EMPTY_FILE,
    ERR_NON_PDF_HEADER,
    FEASIBILITY_POTENTIALLY_SUITABLE,
    FEASIBILITY_TECHNICALLY_INSPECTABLE,
    FEASIBILITY_UNREADABLE_OR_UNSUPPORTED,
    inspect_single_pdf,
    run_pdf_census,
)
from tests.fixtures.phase11.ctmt_generator import (
    build_synthetic_ctmt_ground_truth,
    generate_synthetic_ctmt_fixture,
)
from tests.fixtures.phase11.ecg_generator import (
    EcgRenderConfig,
    generate_synthetic_ecg_fixture,
    render_ecg_page,
)
from tests.fixtures.phase11.ecg_signal_math import (
    CalibrationPulseConfig,
    LEAD_NAMES_12,
    LIMB_LEADS,
    NoiseConfig,
    PRECORDIAL_LEADS,
    generate_12lead_ecg,
    verify_limb_lead_relationships,
)


# ===========================================================================
# 1. ECG MATHEMATICAL INTEGRITY & SIGNAL SYNTHESIS TESTS
# ===========================================================================

class TestEcgSignalMath:
    def test_all_12_leads_present_and_dimensioned(self):
        duration_s = 5.0
        fs = 500
        gt = generate_12lead_ecg(duration_s=duration_s, sample_rate_hz=fs, seed=42)

        assert len(gt.lead_names) == 12
        assert tuple(gt.lead_names) == LEAD_NAMES_12
        expected_samples = int(duration_s * fs)

        for lead in LEAD_NAMES_12:
            assert lead in gt.clean_signals
            sig = gt.clean_signals[lead]
            assert len(sig) == expected_samples
            assert isinstance(sig, list)
            assert all(isinstance(v, (float, int)) for v in sig[:50])

    def test_limb_lead_mathematical_integrity(self):
        """
        Verifies Einthoven's Law and Goldberger's equations against clean ground truth:
        1. I + III = II
        2. aVR = -(I + II) / 2
        3. aVL = I - II / 2
        4. aVF = II - I / 2
        """
        gt = generate_12lead_ecg(duration_s=10.0, sample_rate_hz=500, seed=123)
        clean = {k: np.array(v) for k, v in gt.clean_signals.items()}
        val = verify_limb_lead_relationships(clean, atol=1e-6)

        assert val["passed"] is True
        assert val["einthoven_valid"] is True
        assert val["avr_valid"] is True
        assert val["avl_valid"] is True
        assert val["avf_valid"] is True

        # Exact tolerance checks
        assert val["max_err_einthoven_law_mv"] < 1e-6
        assert val["max_err_goldberger_avr_mv"] < 1e-6
        assert val["max_err_goldberger_avl_mv"] < 1e-6
        assert val["max_err_goldberger_avf_mv"] < 1e-6

    def test_clean_vs_noisy_waveform_separation(self):
        """
        Ensures noise injection modifies the noisy signal while leaving the clean
        signal intact and mathematically valid.
        """
        noise_cfg = NoiseConfig(
            baseline_wander_amplitude_mv=0.15,
            powerline_amplitude_mv=0.08,
            muscle_noise_std_mv=0.05,
            seed=999,
        )
        gt = generate_12lead_ecg(duration_s=5.0, noise_config=noise_cfg, seed=42)

        assert gt.noisy_signals is not None
        assert len(gt.noisy_signals) == 12

        # Clean signals must still pass mathematical validation
        clean_np = {k: np.array(v) for k, v in gt.clean_signals.items()}
        val_clean = verify_limb_lead_relationships(clean_np, atol=1e-6)
        assert val_clean["passed"] is True

        # Noisy signals differ from clean signals
        for lead in LEAD_NAMES_12:
            diff = np.max(np.abs(np.array(gt.noisy_signals[lead]) - clean_np[lead]))
            assert diff > 0.05, f"Lead {lead} noise difference too small ({diff})"

    def test_calibration_pulse_separation(self):
        """
        Ensures the 1.0 mV calibration pulse is modeled separately from the
        physiological waveform, with explicit metadata boundaries.
        """
        cal_cfg = CalibrationPulseConfig(amplitude_mv=1.0, duration_s=0.2)
        gt = generate_12lead_ecg(calibration_config=cal_cfg, seed=42)

        cal_meta = gt.calibration_pulse
        assert cal_meta["enabled"] is True
        assert cal_meta["amplitude_mv"] == 1.0
        assert cal_meta["duration_s"] == 0.2
        assert cal_meta["sample_count"] == 100  # 0.2s * 500 Hz
        assert cal_meta["is_separate_from_physiological_signal"] is True

        # Clean signals contain only physiological heart beats (no artificial 1.0 mV square pulse prepended)
        assert len(gt.clean_signals["I"]) == 5000  # 10s * 500 Hz

    def test_missing_lead_scenario(self):
        """Flatline / disconnected lead scenario."""
        gt = generate_12lead_ecg(missing_leads=["III", "V3"], seed=42)
        lead_iii = np.array(gt.clean_signals["III"])
        lead_v3 = np.array(gt.clean_signals["V3"])

        assert np.all(lead_iii == 0.0)
        assert np.all(lead_v3 == 0.0)

        # Other leads remain active
        assert np.max(np.abs(np.array(gt.clean_signals["I"]))) > 0.5

    def test_deterministic_reproducibility(self):
        gt1 = generate_12lead_ecg(seed=777)
        gt2 = generate_12lead_ecg(seed=777)

        assert gt1.clean_signals["I"] == gt2.clean_signals["I"]
        assert gt1.clean_signals["V5"] == gt2.clean_signals["V5"]

        gt_diff = generate_12lead_ecg(seed=888)
        assert gt1.clean_signals["I"] != gt_diff.clean_signals["I"]


# ===========================================================================
# 2. ECG REPORT & LAYOUT RENDERING TESTS
# ===========================================================================

class TestEcgReportRendering:
    @pytest.mark.parametrize("layout", ["3x4_rhythm", "6x2", "12x1"])
    def test_all_layouts_render_valid_pdf(self, layout):
        cfg = EcgRenderConfig(layout=layout, dpi=100)
        res = generate_synthetic_ecg_fixture(render_config=cfg, seed=100)

        assert res.pdf_bytes[:4] == b"%PDF"
        doc = pdfium.PdfDocument(res.pdf_bytes)
        assert len(doc) == 1
        w, h = doc[0].get_size()
        assert w > 0 and h > 0
        doc.close()

    @pytest.mark.parametrize("paper_speed", [25.0, 50.0])
    @pytest.mark.parametrize("gain", [5.0, 10.0, 20.0])
    def test_paper_speed_and_gain_variations(self, paper_speed, gain):
        cfg = EcgRenderConfig(paper_speed_mm_s=paper_speed, voltage_gain_mm_mv=gain, dpi=100)
        res = generate_synthetic_ecg_fixture(render_config=cfg, seed=200)
        assert res.pdf_bytes[:4] == b"%PDF"

    @pytest.mark.parametrize("grid_style", ["pink", "green", "gray", "plain"])
    def test_grid_styles(self, grid_style):
        cfg = EcgRenderConfig(grid_style=grid_style, dpi=100)
        res = generate_synthetic_ecg_fixture(render_config=cfg, seed=300)
        assert res.pdf_bytes[:4] == b"%PDF"

    @pytest.mark.parametrize("rotation", [0.0, 90.0, 180.0, 270.0, 2.5])
    def test_image_rotation_and_tilt(self, rotation):
        cfg = EcgRenderConfig(rotation_deg=rotation, dpi=100)
        res = generate_synthetic_ecg_fixture(render_config=cfg, seed=400)
        assert res.pdf_bytes[:4] == b"%PDF"

    def test_synthetic_watermark_in_manifest_and_metadata(self):
        res = generate_synthetic_ecg_fixture(seed=500)
        assert res.ground_truth.is_synthetic is True
        assert res.ground_truth.disclaimer == "SYNTHETIC — NOT REAL PATIENT DATA"
        assert res.manifest["disclaimer"] == "SYNTHETIC — NOT REAL PATIENT DATA"

    def test_fixture_export_bundle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = generate_synthetic_ecg_fixture(seed=600)
            paths = res.save_to_directory(tmpdir, "test_ecg_bundle")

            assert Path(paths["pdf"]).exists()
            assert Path(paths["ground_truth_json"]).exists()
            assert Path(paths["ground_truth_npz"]).exists()
            assert Path(paths["manifest_json"]).exists()

            # Verify NPZ load
            with np.load(paths["ground_truth_npz"]) as npz_data:
                assert "clean_signals" in npz_data
                assert npz_data["clean_signals"].shape == (12, 5000)


# ===========================================================================
# 3. CTMT SYNTHETIC GENERATOR & VENDOR TEMPLATE TESTS
# ===========================================================================

class TestCtmtReportGenerator:
    @pytest.mark.parametrize("vendor,expected_pages", [
        ("cardiopulse", 1),
        ("apextread", 1),
        ("velocardio", 2),
    ])
    def test_all_vendor_templates_and_page_counts(self, vendor, expected_pages):
        fix = generate_synthetic_ctmt_fixture(vendor=vendor, seed=42)
        assert fix.pdf_bytes[:4] == b"%PDF"
        assert fix.page_count == expected_pages

        doc = pdfium.PdfDocument(fix.pdf_bytes)
        assert len(doc) == expected_pages
        doc.close()

    def test_ground_truth_fields_alignment(self):
        gt = build_synthetic_ctmt_ground_truth(vendor="cardiopulse", seed=10)

        assert gt.is_synthetic is True
        assert gt.disclaimer == "SYNTHETIC — NOT REAL PATIENT DATA"
        assert gt.resting_hr_bpm >= 60
        assert gt.resting_bp_systolic >= 100
        assert gt.resting_bp_diastolic >= 60
        assert len(gt.stages) >= 5
        assert len(gt.recovery) == 4

        # Verify Bruce protocol progression
        stage1 = gt.stages[1]
        assert stage1["phase_name"] == "Stage 1"
        assert stage1["speed_kmh"] == 2.7
        assert stage1["grade_pct"] == 10.0

    def test_missing_recovery_bp_annotation(self):
        fix = generate_synthetic_ctmt_fixture(
            vendor="cardiopulse",
            has_missing_recovery_bp=True,
            seed=20,
        )
        gt = fix.ground_truth
        assert "recovery_3min.bp" in gt.missing_fields

        rec3 = next(r for r in gt.recovery if r["time_min"] == 3)
        assert rec3["is_missing"] is True
        assert rec3["bp_systolic"] is None

    def test_ambiguous_st_measurement_annotation(self):
        fix = generate_synthetic_ctmt_fixture(
            vendor="velocardio",
            has_ambiguity=True,
            seed=30,
        )
        gt = fix.ground_truth
        assert len(gt.ambiguous_fields) > 0
        assert any("Stage 3" in a["reason"] for a in gt.ambiguous_fields)

    def test_ctmt_export_bundle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fix = generate_synthetic_ctmt_fixture(vendor="apextread", seed=50)
            paths = fix.save_to_directory(tmpdir, "ctmt_bundle")

            assert Path(paths["pdf"]).exists()
            assert Path(paths["ground_truth_json"]).exists()

            with open(paths["ground_truth_json"], "r", encoding="utf-8") as f:
                loaded = json.load(f)
            assert loaded["vendor_template"] == "apextread"
            assert loaded["is_synthetic"] is True


# ===========================================================================
# 4. PHI-FREE PDF CENSUS TOOL & PRIVACY GUARANTEE TESTS
# ===========================================================================

class TestPdfCensusTool:
    def test_empty_directory_handling(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            report = run_pdf_census(tmpdir)
            assert report.total_files_scanned == 0
            assert report.total_valid_pdfs == 0
            assert report.total_pages_scanned == 0

    def test_corrupt_and_non_pdf_handling(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p_empty = Path(tmpdir) / "empty.pdf"
            p_empty.write_bytes(b"")

            p_corrupt = Path(tmpdir) / "corrupt.pdf"
            p_corrupt.write_bytes(b"%PDF-1.4\nJUNK CORRUPTED BYTES")

            p_text = Path(tmpdir) / "fake.pdf"
            p_text.write_bytes(b"Not a PDF header at all")

            report = run_pdf_census(tmpdir)
            assert report.total_files_scanned == 3
            assert report.total_unreadable_files == 3
            assert report.total_valid_pdfs == 0

            assert report.error_counts[ERR_EMPTY_FILE] == 1
            assert report.error_counts[ERR_NON_PDF_HEADER] == 1
            assert report.error_counts["MALFORMED_OR_CORRUPT"] >= 1

    def test_mixed_collection_census(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Generate 1 ECG and 1 CTMT fixture
            ecg = generate_synthetic_ecg_fixture(seed=1)
            ctmt = generate_synthetic_ctmt_fixture(vendor="velocardio", seed=2)

            (Path(tmpdir) / "ecg_test.pdf").write_bytes(ecg.pdf_bytes)
            (Path(tmpdir) / "ctmt_test.pdf").write_bytes(ctmt.pdf_bytes)

            report = run_pdf_census(tmpdir)
            assert report.total_files_scanned == 2
            assert report.total_valid_pdfs == 2
            assert report.total_pages_scanned == 3  # 1 ECG + 2 CTMT pages
            assert report.pages_with_raster_images >= 3

            # Check conservative feasibility classifications
            feas = report.feasibility_breakdown
            assert (
                feas[FEASIBILITY_POTENTIALLY_SUITABLE]
                + feas[FEASIBILITY_TECHNICALLY_INSPECTABLE]
            ) == 3

    def test_read_only_guarantee_no_source_modification(self):
        """Verifies source files are strictly untouched (SHA-256 and mtime unchanged)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            p_ecg = Path(tmpdir) / "source_ecg.pdf"
            ecg = generate_synthetic_ecg_fixture(seed=10)
            p_ecg.write_bytes(ecg.pdf_bytes)

            sha_before = p_ecg.read_bytes()
            mtime_before = p_ecg.stat().st_mtime_ns

            run_pdf_census(tmpdir)

            sha_after = p_ecg.read_bytes()
            mtime_after = p_ecg.stat().st_mtime_ns

            assert sha_before == sha_after
            assert mtime_before == mtime_after

    def test_strict_phi_privacy_no_filenames_or_identifiers_stored(self):
        """
        Guarantees that JSON report and summaries NEVER store raw filenames,
        paths, or patient names even if a filename simulates patient identity.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            phi_simulated_name = "DOE_JOHN_MRN12345678_19800101.pdf"
            p_sim = Path(tmpdir) / phi_simulated_name
            ecg = generate_synthetic_ecg_fixture(seed=11)
            p_sim.write_bytes(ecg.pdf_bytes)

            report = run_pdf_census(tmpdir)
            report_dict = asdict(report)
            report_json = json.dumps(report_dict)

            # Assert PHI terms never appear in aggregate report
            assert "DOE" not in report_json
            assert "JOHN" not in report_json
            assert "MRN12345678" not in report_json
            assert "19800101" not in report_json
            assert phi_simulated_name not in report_json
            assert "source_ecg" not in report_json

    def test_overwrite_protection_cli_behavior(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target_json = Path(tmpdir) / "existing_report.json"
            target_json.write_text("{\"existing\": true}")

            # Calling inspect CLI should fail without --overwrite
            from scripts.pdf_census import main
            import sys

            orig_argv = sys.argv
            try:
                sys.argv = ["pdf_census.py", tmpdir, "--json", str(target_json)]
                exit_code = main()
                assert exit_code == 1, "Expected exit code 1 due to overwrite prevention"
                # Content must not be modified
                assert "existing" in target_json.read_text()
            finally:
                sys.argv = orig_argv

    def test_known_synthetic_fixtures_classification_with_ocr(self):
        """
        Targeted test: Verifies that image-only synthetic ECG and CTMT fixtures
        are accurately classified when local offline OCR is enabled.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ecg = generate_synthetic_ecg_fixture(seed=501)
            ctmt = generate_synthetic_ctmt_fixture(vendor="cardiopulse", seed=502)

            (Path(tmpdir) / "ecg_sample.pdf").write_bytes(ecg.pdf_bytes)
            (Path(tmpdir) / "ctmt_sample.pdf").write_bytes(ctmt.pdf_bytes)

            report = run_pdf_census(tmpdir, enable_ocr=True)

            assert report.total_files_scanned == 2
            assert report.total_valid_pdfs == 2
            assert report.pages_classified_via_local_ocr == 2
            assert report.estimated_modality_tallies["likely_ecg_pattern"] == 1
            assert report.estimated_modality_tallies["likely_ctmt_pattern"] == 1
            assert report.estimated_modality_tallies["insufficient_text_requires_ocr"] == 0
            assert report.estimated_modality_tallies["other_or_unrecognized_pattern"] == 0

    def test_image_only_without_ocr_is_held_as_insufficient_text(self):
        """
        Targeted test: Verifies conservative handling when OCR is disabled.
        Image-only PDFs MUST NOT be falsely guessed as ECG or CTMT when text evidence is absent.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ecg = generate_synthetic_ecg_fixture(seed=601)
            ctmt = generate_synthetic_ctmt_fixture(vendor="cardiopulse", seed=602)

            (Path(tmpdir) / "ecg_sample.pdf").write_bytes(ecg.pdf_bytes)
            (Path(tmpdir) / "ctmt_sample.pdf").write_bytes(ctmt.pdf_bytes)

            report = run_pdf_census(tmpdir, enable_ocr=False)

            # Modality cues must reflect insufficient text rather than arbitrary guesses
            assert report.pages_insufficient_text_requires_ocr == 2
            assert report.estimated_modality_tallies["insufficient_text_requires_ocr"] == 2
            assert report.estimated_modality_tallies["likely_ecg_pattern"] == 0
            assert report.estimated_modality_tallies["likely_ctmt_pattern"] == 0

    def test_born_digital_embedded_text_classification_without_ocr(self):
        """
        Targeted test: Verifies born-digital PDFs containing an embedded vector text layer
        are classified immediately via embedded text without requiring OCR.
        """
        def make_text_pdf(text: str) -> bytes:
            stream = f"BT\n/F1 12 Tf\n50 700 Td\n({text}) Tj\nET\n".encode("latin1")
            pdf = (
                b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
                b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
                b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
                b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
                + f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin1")
                + stream
                + b"endstream\nendobj\nxref\n0 6\n0000000000 65535 f \n"
                b"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n500\n%%EOF\n"
            )
            return pdf

        with tempfile.TemporaryDirectory() as tmpdir:
            ecg_pdf = make_text_pdf("Resting 12-lead ECG Heart Rate 72 bpm Speed 25 mm/s Gain 10 mm/mV")
            ctmt_pdf = make_text_pdf("Treadmill Stress Test Bruce Protocol Stage 1 Speed 2.7 km/h METs 4.8")

            (Path(tmpdir) / "born_digital_ecg.pdf").write_bytes(ecg_pdf)
            (Path(tmpdir) / "born_digital_ctmt.pdf").write_bytes(ctmt_pdf)

            report = run_pdf_census(tmpdir, enable_ocr=False)

            assert report.total_valid_pdfs == 2
            assert report.pages_classified_via_embedded_text == 2
            assert report.pages_classified_via_local_ocr == 0
            assert report.estimated_modality_tallies["likely_ecg_pattern"] == 1
            assert report.estimated_modality_tallies["likely_ctmt_pattern"] == 1

    def test_unrecognized_document_handling_no_false_positives(self):
        """
        Targeted test: Non-medical text document (e.g. invoice / physics paper)
        must be classified as other/unrecognized with zero false positive ECG/CTMT detections.
        """
        def make_text_pdf(text: str) -> bytes:
            stream = f"BT\n/F1 12 Tf\n50 700 Td\n({text}) Tj\nET\n".encode("latin1")
            return (
                b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
                b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
                b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
                b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
                + f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin1")
                + stream
                + b"endstream\nendobj\nxref\n0 6\n0000000000 65535 f \n"
                b"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n500\n%%EOF\n"
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            invoice_pdf = make_text_pdf("Commercial Invoice Department Of General Logistics Shipping Ledger Accounts")
            (Path(tmpdir) / "invoice.pdf").write_bytes(invoice_pdf)

            report = run_pdf_census(tmpdir, enable_ocr=False)

            assert report.total_valid_pdfs == 1
            assert report.estimated_modality_tallies["likely_ecg_pattern"] == 0
            assert report.estimated_modality_tallies["likely_ctmt_pattern"] == 0
            assert report.estimated_modality_tallies["other_or_unrecognized_pattern"] == 1
