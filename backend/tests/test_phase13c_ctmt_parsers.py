"""Phase 13C Milestone 2 tests (SYNTHETIC FIXTURES ONLY — NOT CLINICAL VALIDATION)."""
from __future__ import annotations

import io
import zlib

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services.extraction_persistence import stage_c_extractor_version_for_template
from ctmt_extraction import ExtractedField, parse_ctmt_pdf
from ctmt_extraction.common import REQUIRED_SUMMARY_KEYS
from ctmt_extraction.ge_cardiosoft_parser import has_positive_ge_cardiosoft_evidence


def _build_text_pdf(pages_lines: list[list[str]], *, width_pt: float = 612.0, height_pt: float = 792.0) -> bytes:
    """Build a minimal born-digital multi-page PDF with Helvetica text lines."""
    objs: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font
    page_ids = [4 + i * 2 for i in range(len(pages_lines))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objs.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(pages_lines)} >>\nendobj\n".encode("latin-1"))
    objs.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")

    for idx, lines in enumerate(pages_lines):
        pid = 4 + idx * 2
        cid = pid + 1
        ops = []
        y = height_pt - 48.0
        for line in lines:
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"BT /F1 11 Tf 0 0 0 rg 36 {y:.1f} Td ({esc}) Tj ET\n")
            y -= 20.0
        stream = "".join(ops).encode("latin-1")
        objs.append(
            f"{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt:.0f} {height_pt:.0f}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>\nendobj\n".encode("latin-1")
        )
        objs.append(
            f"{cid} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"endstream\nendobj\n"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


def _raster_pages_to_pdf(images: list[Image.Image], dpi: int = 200) -> bytes:
    buf = io.BytesIO()
    rgb_imgs = [im.convert("RGB") for im in images]
    rgb_imgs[0].save(buf, format="PDF", save_all=True, append_images=rgb_imgs[1:], resolution=float(dpi))
    return buf.getvalue()


def _render_text_image(lines: list[str], *, pink_grid: bool = False, rotate_cw: int = 0) -> Image.Image:
    w, h = 1400, 900
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    if pink_grid:
        for x in range(0, w, 20):
            draw.line([(x, 0), (x, h)], fill=(245, 175, 190), width=1)
        for y in range(0, h, 20):
            draw.line([(0, y), (w, y)], fill=(245, 175, 190), width=1)
    font = None
    for fp in ("arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        try:
            font = ImageFont.truetype(fp, 24)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default(size=24)
    y = 40
    for ln in lines:
        draw.text((40, y), ln, fill=(15, 15, 15), font=font)
        y += 42
    if rotate_cw == 90:
        img = img.rotate(-90, expand=True)
    elif rotate_cw == 180:
        img = img.rotate(180, expand=True)
    elif rotate_cw == 270:
        img = img.rotate(90, expand=True)
    return img


# ---- 1. ExtractedField.source_region validation ----


def test_extracted_field_source_region_validation():
    ef_none = ExtractedField(
        name="max_hr", phase=None, value="150", numeric=150.0, unit="bpm",
        source_page=1, original_text="Max HR: 150", extraction_method="embedded_text", status="extracted",
    )
    assert ef_none.source_region is None

    ef_ok = ExtractedField(
        name="max_hr", phase=None, value="150", numeric=150.0, unit="bpm",
        source_page=1, original_text="Max HR: 150", extraction_method="embedded_text", status="extracted",
        source_region=[0.1, 0.2, 0.5, 0.25],
    )
    assert ef_ok.source_region == [0.1, 0.2, 0.5, 0.25]

    with pytest.raises(ValueError, match="out of \\[0, 1\\]"):
        ExtractedField(
            name="max_hr", phase=None, value="150", numeric=150.0, unit="bpm",
            source_page=1, original_text="Max HR: 150", extraction_method="embedded_text", status="extracted",
            source_region=[0.1, 0.2, 1.2, 0.5],
        )


# ---- 2. RMS Vega 201 synthetic embedded-text & resting-BP non-inference ----


def test_rms_vega_201_synthetic_embedded_and_no_resting_inference():
    pdf = _build_text_pdf([
        [
            "SYNTHETIC VEGA 201 FIXTURE - Recorders and Medicare Systems",
            "Stage StageTime Speed Grade METs H.R. B.P.",
            "Standing 0:30 0.0 0.0 1.0 78 120/80",
            "Stage 1 3:00 2.7 10.0 4.6 112 135/80",
            "PeakEx 0:45 5.4 14.0 10.1 158 160/85",
            "Recovery 1 2:00 0.0 0.0 1.2 110 130/80",
        ],
        [
            "Findings",
            "Resting HR: 76",
            "Max HR: 158",
            "Resting BP: 118/78",
            "Peak BP: 160/85",
            "Exercise Time: 06:45",
            "Max METs: 10.1",
        ],
    ])
    res = parse_ctmt_pdf(pdf)
    assert res.template == "rms_vega_201"
    assert res.review_required is False
    assert set(res.summary.keys()) == set(REQUIRED_SUMMARY_KEYS)
    assert res.summary["resting_bp"].value == "118/78"
    assert res.summary["max_mets"].numeric == pytest.approx(10.1)
    assert res.summary["max_hr"].source_region is not None
    assert "stage_1" in res.stages and "recovery_1" in res.stages
    assert stage_c_extractor_version_for_template(res.template) == "stage_c_rms_vega_201_v1"

    # Without explicit Resting BP / Resting HR in Findings, NEVER infer from Standing!
    pdf_no_rest = _build_text_pdf([
        [
            "SYNTHETIC VEGA 201 FIXTURE - Vega 201",
            "Stage StageTime Speed Grade METs H.R. B.P.",
            "Standing 0:30 0.0 0.0 1.0 78 120/80",
            "Findings Max HR: 158 Peak BP: 160/85 Exercise Time: 06:45 Max METs: 10.1",
        ]
    ])
    res_nr = parse_ctmt_pdf(pdf_no_rest)
    assert res_nr.template == "rms_vega_201"
    assert res_nr.summary["resting_bp"].status == "missing"
    assert res_nr.summary["resting_hr"].status == "missing"
    assert res_nr.review_required is True


# ---- 3. RMS Vega 201 rasterized pink-grid fixture ----


def test_rms_vega_201_synthetic_pink_grid_raster_ocr():
    img = _render_text_image(
        [
            "Vega 201 Recorders and Medicare Systems",
            "Stage StageTime Speed Grade METs H.R. B.P.",
            "Stage 1 3:00 2.7 10.0 4.6 112 135/80",
            "Findings",
            "Resting HR: 74",
            "Max HR: 154",
            "Resting BP: 120/80",
            "Peak BP: 150/80",
            "Exercise Time: 09:44",
            "Max METs: 10.2",
        ],
        pink_grid=True,
    )
    pdf = _raster_pages_to_pdf([img], dpi=200)
    res = parse_ctmt_pdf(pdf, dpi=200)
    assert res.template == "rms_vega_201"
    assert "pink_grid_suppressed_page_1" in res.warnings
    assert "local_ocr" in res.extraction_methods_used
    assert res.summary["resting_bp"].status == "extracted"
    assert res.summary["resting_bp"].value == "120/80"
    assert res.summary["max_mets"].numeric == pytest.approx(10.2)


# ---- 4. GE CardioSoft V6.73 digital, mixed-layout, rotated, and generic-GE rejection ----


def test_ge_cardiosoft_digital_mixed_rotated_and_generic_rejection():
    assert has_positive_ge_cardiosoft_evidence("GE report Resting HR: 80") is False  # generic GE insufficient

    # Digital + rotated raster stage page (mixed layout)
    p1_digital = _build_text_pdf([
        [
            "GE Medical Systems CardioSoft V6.73 Stress Summary",
            "Resting HR: 88",
            "Max HR: 151",
            "Resting BP: 124/78",
            "Peak BP: 140/90",
            "Exercise Duration: 06:37",
            "Max METs: 8.80",
        ]
    ])
    res_dig = parse_ctmt_pdf(p1_digital)
    assert res_dig.template == "ge_cardiosoft"
    assert res_dig.review_required is False
    assert res_dig.summary["max_mets"].numeric == pytest.approx(8.80)
    assert stage_c_extractor_version_for_template(res_dig.template) == "stage_c_ge_cardiosoft_v1"

    # Rotated 90 deg CW rasterized GE CardioSoft page
    rot_img = _render_text_image(
        [
            "GE CardioSoft V6.73 Stress Summary",
            "Resting HR: 88",
            "Max HR: 151",
            "Resting BP: 124/78",
            "Peak BP: 140/90",
            "Exercise Duration: 06:37",
            "Max METs: 8.8",
            "Stage 1 3:00 2.7 10.0 4.6 112 130/80",
        ],
        rotate_cw=90,
    )
    res_rot = parse_ctmt_pdf(_raster_pages_to_pdf([rot_img], dpi=200), dpi=200)
    assert res_rot.template == "ge_cardiosoft"
    assert "local_ocr" in res_rot.extraction_methods_used
    assert res_rot.summary["max_hr"].numeric == pytest.approx(151.0)


# ---- 5. Conflicting-vendor, unknown template, and ambiguous BP (140190) ----


def test_conflicting_vendor_and_ambiguous_bp_never_guessed():
    # Conflicting vendor markers -> rejected as unknown
    conflict_pdf = _build_text_pdf([
        [
            "GE Medical Systems CardioSoft V6.73 and Vega 201",
            "Resting HR: 88 Max HR: 151",
        ]
    ])
    res_conf = parse_ctmt_pdf(conflict_pdf)
    assert res_conf.template == "unknown"
    assert res_conf.review_required is True

    # Ambiguous BP '140190' must NEVER be repaired to 140/90
    ambig_pdf = _build_text_pdf([
        [
            "GE Medical Systems CardioSoft V6.73",
            "Resting HR: 88",
            "Max HR: 151",
            "Resting BP: 124/78",
            "Peak BP: 140190",
            "Exercise Duration: 06:37",
            "Max METs: 8.8",
        ]
    ])
    res_amb = parse_ctmt_pdf(ambig_pdf)
    assert res_amb.template == "ge_cardiosoft"
    assert res_amb.summary["peak_bp"].status == "ambiguous"
    assert res_amb.summary["peak_bp"].numeric is None
    assert res_amb.summary["peak_bp"].systolic is None
    assert res_amb.review_required is True
