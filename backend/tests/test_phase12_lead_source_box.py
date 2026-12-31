"""Phase 12 tests for normalized Stage B source-page lead-box mapping and API schema."""
from __future__ import annotations

import io
from PIL import Image

from app.schemas.pdf_manifest import StageBLeadSummaryRead
from app.services.extraction_persistence import map_lead_box_to_preview_normalized
from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import LeadExtractionStatus
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, generate_synthetic_ecg_fixture, render_ecg_page
from tests.fixtures.phase11.ecg_signal_math import EcgGroundTruth, LEAD_NAMES_12
import numpy as np


def test_upright_page_source_page_box_matches_quadrants():
    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=301)
    res = digitize_ecg_pdf(fix.pdf_bytes, page_index=0, dpi=150)

    box_i = map_lead_box_to_preview_normalized(
        res.leads["I"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=0,
    )
    box_v4 = map_lead_box_to_preview_normalized(
        res.leads["V4"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=0,
    )
    box_rhy = map_lead_box_to_preview_normalized(
        res.leads["II_rhythm"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=0,
    )
    assert box_i is not None and box_v4 is not None and box_rhy is not None
    assert 0.0 <= box_i["x0"] < box_i["x1"] < box_v4["x0"] < box_v4["x1"] <= 1.0
    assert box_i["y1"] < box_rhy["y0"]
    assert (box_rhy["x1"] - box_rhy["x0"]) > 0.7


def test_rotated_page_maps_to_upright_and_unrotated_previews():
    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=302)
    # Render upright image, rotate 90 deg CW (so Stage B must apply 270 deg CW to restore upright)
    img_up = render_ecg_page(fix.ground_truth, EcgRenderConfig(layout="3x4_rhythm", dpi=150))
    img_rot90 = img_up.rotate(-90, expand=True)
    buf = io.BytesIO()
    img_rot90.save(buf, "PDF", resolution=150.0)

    res = digitize_ecg_pdf(buf.getvalue(), page_index=0, dpi=150)
    assert res.grid.details.get("detected_rotation_cw_deg") == 270

    # Upright preview (Stage A also rotated 270 CW): Lead I should be in top-left
    box_upright_prev = map_lead_box_to_preview_normalized(
        res.leads["I"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=270,
    )
    assert box_upright_prev is not None
    assert box_upright_prev["x0"] < 0.25 and box_upright_prev["y0"] < 0.45

    # Unrotated preview (Stage A left at 0 CW): Lead I sits in top-right of the 90-deg-CW rotated page
    box_raw_prev = map_lead_box_to_preview_normalized(
        res.leads["I"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=0,
    )
    assert box_raw_prev is not None
    assert box_raw_prev["x0"] > 0.50 and box_raw_prev["y0"] < 0.35


def test_clipped_lead_and_deskew_and_omitted_layouts():
    # Clipped 12x1 V2
    t = np.arange(5000, dtype=np.float64) / 500.0
    base_sig = (0.65 * np.exp(-0.5 * ((t - 1.0) / 0.012) ** 2)).tolist()
    clip_sig = (3.20 * np.exp(-0.5 * ((t - 1.0) / 0.012) ** 2)).tolist()
    sigs = {ld: (clip_sig if ld == "V2" else base_sig) for ld in LEAD_NAMES_12}
    gt = EcgGroundTruth(
        sample_rate_hz=500,
        duration_s=10.0,
        heart_rate_bpm=72.0,
        lead_names=list(LEAD_NAMES_12),
        clean_signals=sigs,
        noisy_signals=None,
        calibration_pulse={"amplitude_mv": 1.0, "duration_s": 0.2},
        math_validation={"source": "test_clipped_overlay"},
        noise_config=None,
        seed=303,
    )
    img = render_ecg_page(gt, EcgRenderConfig(layout="12x1", paper_speed_mm_s=25.0, voltage_gain_mm_mv=5.0, dpi=200))
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=200.0)
    res = digitize_ecg_pdf(buf.getvalue(), page_index=0, dpi=200)
    assert res.leads["V2"].status == LeadExtractionStatus.OVERLAP_OR_CLIPPED

    box_v2 = map_lead_box_to_preview_normalized(
        res.leads["V2"].lead_box,
        grid_details=res.grid.details,
        layout_value=res.layout.value,
        preview_rotation_cw_deg=0,
    )
    assert box_v2 is not None and 0.0 <= box_v2["y0"] < box_v2["y1"] <= 1.0

    # Deskew inverse check
    box_skew = map_lead_box_to_preview_normalized(
        (100, 200, 500, 300),
        grid_details={"original_image_shape": [1000, 1200], "detected_rotation_cw_deg": 0, "detected_skew_deg": 1.5},
        layout_value="3x4_rhythm",
        preview_rotation_cw_deg=0,
    )
    assert box_skew is not None and 0.0 <= box_skew["x0"] < box_skew["x1"] <= 1.0

    # Unverified / omitted layouts
    assert map_lead_box_to_preview_normalized(
        (100, 200, 500, 300),
        grid_details={"original_image_shape": [1000, 1200], "detected_rotation_cw_deg": 0},
        layout_value="unknown",
    ) is None
    assert map_lead_box_to_preview_normalized(
        (100, 200, 500, 300),
        grid_details={"original_image_shape": [1000, 1200], "detected_rotation_cw_deg": 0},
        layout_value="composite_2strip",
    ) is None
    assert map_lead_box_to_preview_normalized(
        (100, 200, 500, 300),
        grid_details={"original_image_shape": [1000, 1200], "orientation_ambiguous": True},
        layout_value="3x4_rhythm",
    ) is None

    # Nullable backward-compatibility in StageBLeadSummaryRead
    legacy = StageBLeadSummaryRead(
        lead_name="II",
        status="SUCCESS",
        is_calibrated=True,
        sampling_rate_hz=150.0,
        duration_s=10.0,
        signal_quality_snr=18.0,
        confidence=0.95,
        has_waveform=True,
        error_message=None,
    )
    assert legacy.source_page_box is None
