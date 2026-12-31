"""Regression tests for excluding non-waveform header/stamp edge bands on 3x4 + II rhythm ECGs."""
from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import ImageDraw
import pypdfium2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import CalibrationState, LayoutType
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, generate_synthetic_ecg_fixture


def _img_to_pdf_bytes(img, dpi: float = 200.0) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=dpi)
    return buf.getvalue()


def test_clean_3x4_rhythm_still_recovers_all_13_traces():
    pkg = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=200, grid_style="pink"), seed=42)
    res = digitize_ecg_pdf(pkg.pdf_bytes, page_index=0, dpi=200)
    assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert res.calibration.state == CalibrationState.DETECTED
    verified = [l for l in res.leads.values() if l.status.value == "SUCCESS"]
    assert len(verified) == 13


def test_header_stamp_extra_band_excluded_and_recovers_all_13_traces():
    pkg = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=200, grid_style="pink"), seed=42)
    doc = pypdfium2.PdfDocument(pkg.pdf_bytes)
    img = doc[0].render(scale=200 / 72).to_pil().convert("RGB")
    doc.close()

    draw = ImageDraw.Draw(img)
    w, h = img.size
    # Draw a stamp/header-ink band below header_bottom_y but above Row 1
    # Spanning ~16% of width across an 18 px height -> triggers active (>6% w) but <22% w baseline_min_ink
    y_band = int(h * 0.085)
    draw.rectangle([int(w * 0.10), y_band, int(w * 0.20), y_band + 14], fill=(35, 35, 110))
    draw.rectangle([int(w * 0.55), y_band + 2, int(w * 0.61), y_band + 14], fill=(40, 40, 40))

    res = digitize_ecg_pdf(_img_to_pdf_bytes(img, dpi=200.0), page_index=0, dpi=200)
    assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert res.layout_evidence["row_bands_detected"] == 4
    verified = [l for l in res.leads.values() if l.status.value == "SUCCESS"]
    assert len(verified) == 13


def test_fifth_genuine_trace_band_is_not_silently_accepted_as_four_band():
    pkg = generate_synthetic_ecg_fixture(EcgRenderConfig(dpi=150, grid_style="pink"), seed=203)
    doc = pypdfium2.PdfDocument(pkg.pdf_bytes)
    img = doc[0].render(scale=150 / 72).to_pil().convert("RGB")
    doc.close()

    draw = ImageDraw.Draw(img)
    w, h = img.size
    # Draw a genuine 5th horizontal trace baseline spanning 85% of width at the bottom margin
    y_trace5 = int(h * 0.94)
    draw.line([(int(w * 0.06), y_trace5), (int(w * 0.91), y_trace5)], fill=(20, 20, 20), width=3)

    res = digitize_ecg_pdf(_img_to_pdf_bytes(img), page_index=0)
    assert res.layout == LayoutType.UNKNOWN
    assert res.layout_evidence["row_bands_detected"] == 5
    assert "Unsupported trace row count: 5" in str(res.layout_evidence.get("rejection_reason", ""))
    assert len([l for l in res.leads.values() if l.status.value == "SUCCESS"]) == 0
