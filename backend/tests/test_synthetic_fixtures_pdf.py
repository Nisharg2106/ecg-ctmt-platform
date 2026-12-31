"""Stage A tests: the synthetic ECG/CTMT fixtures as REAL PDFs, read back through pdfium (Phase 11).

The generators draw one scene and emit it as a vector PDF, a lossless raster PDF and a JPEG raster PDF. These tests prove
the PDFs are valid, that the ground-truth coordinates land on the ink pdfium renders (so a Stage B extractor can be scored
against them), and that the text layer exists / is absent exactly where it should. Synthetic data only.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
import pytest

ML = Path(__file__).resolve().parents[2] / "ml" / "datasets"
sys.path.insert(0, str(ML))
import synthetic_ctmt_report as c
import synthetic_ecg_report as e
import synthetic_render as sr

DPI = 150


def _doc(data: bytes) -> pdfium.PdfDocument:
    return pdfium.PdfDocument(data)


def _gray(data: bytes, page: int = 0, dpi: int = DPI) -> np.ndarray:
    return np.asarray(_doc(data)[page].render(scale=dpi / 72).to_pil().convert("L")).astype(int)


def _text(data: bytes) -> str:
    d = _doc(data)
    return "\n".join(d[i].get_textpage().get_text_range() for i in range(len(d)))


def _object_types(data: bytes, page: int = 0) -> dict:
    out: dict = {}
    for o in _doc(data)[page].get_objects(max_depth=2):
        out[o.type] = out.get(o.type, 0) + 1
    return out


def _dark_fraction(report, gray, lead, kind=None, radius=2, thresh=100):
    pts = e.trace_points_px(report, lead, kind, step=5)
    ok = 0
    for x, y in pts:
        xi, yi = int(round(x)), int(round(y))
        win = gray[max(0, yi - radius): yi + radius + 1, max(0, xi - radius): xi + radius + 1]
        ok += win.size > 0 and win.min() < thresh
    return ok / len(pts)


@pytest.fixture(scope="module")
def ecg():
    return e.make_report(layout="3x4_rhythm", dpi=DPI)


# ------------------------------------------------------------------------------------------------- ECG: validity / flavours
def test_pdfs_are_structurally_valid_and_a4_landscape(ecg):
    for data in (ecg.pdf_bytes(vector=True), ecg.pdf_bytes(), ecg.pdf_bytes(jpeg=True)):
        assert data.startswith(b"%PDF-1.4") and data.rstrip().endswith(b"%%EOF")
        d = _doc(data)
        assert len(d) == 1
        w_mm, h_mm = d[0].get_width() / 72 * 25.4, d[0].get_height() / 72 * 25.4
        assert abs(w_mm - 297) < 0.6 and abs(h_mm - 210) < 0.6


def test_vector_pdf_really_contains_vector_paths_and_text_not_an_image(ecg):
    t = _object_types(ecg.pdf_bytes(vector=True))
    assert t.get(pdfium_raw.FPDF_PAGEOBJ_PATH, 0) >= 500 and t.get(pdfium_raw.FPDF_PAGEOBJ_TEXT, 0) >= 10
    assert pdfium_raw.FPDF_PAGEOBJ_IMAGE not in t


@pytest.mark.parametrize("kw", [{}, {"jpeg": True}])
def test_raster_pdfs_contain_one_image_and_no_paths_or_text(ecg, kw):
    data = ecg.pdf_bytes(**kw)
    assert _object_types(data) == {pdfium_raw.FPDF_PAGEOBJ_IMAGE: 1}
    assert _doc(data)[0].get_textpage().count_chars() == 0


def test_each_lead_trace_is_one_long_vector_path(ecg):
    d = _doc(ecg.pdf_bytes(vector=True))
    longs = [pdfium_raw.FPDFPath_CountSegments(o.raw) for o in d[0].get_objects(max_depth=2)
             if o.type == pdfium_raw.FPDF_PAGEOBJ_PATH and pdfium_raw.FPDFPath_CountSegments(o.raw) >= 200]
    assert len(longs) == 13                           # 12 standard panels + the rhythm strip
    assert max(longs) > 4000                          # the full-width rhythm strip at 500 Hz


# ------------------------------------------------------------ ECG: ground truth lands on pdfium's rendered ink
@pytest.mark.parametrize("layout", ["3x4_rhythm", "6x2", "12x1"])
def test_vector_pdf_truth_positions_are_ink_for_every_lead(layout):
    rep = e.make_report(layout=layout, dpi=DPI)
    g = _gray(rep.pdf_bytes(vector=True))
    assert g.shape == rep.image.size[::-1] or abs(g.shape[1] - rep.image.size[0]) <= 1
    for lead in e.STANDARD_LEADS:
        assert _dark_fraction(rep, g, lead, "standard") >= 0.98, (layout, lead)


def _native_image(data: bytes) -> np.ndarray:
    for o in _doc(data)[0].get_objects(max_depth=2):
        if o.type == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
            return np.asarray(o.get_bitmap().to_pil().convert("RGB"))
    raise AssertionError("no image object")


def test_lossless_raster_pdf_stores_the_exact_pixels_when_extracted_natively(ecg):
    """Stage B design input: for raster pages, pull the embedded image at native resolution - it is pixel-exact."""
    got = _native_image(ecg.pdf_bytes())
    assert got.shape == (ecg.image.height, ecg.image.width, 3)
    assert np.array_equal(got, np.asarray(ecg.image.convert("RGB")))


def test_jpeg_raster_pdf_native_image_differs_only_by_jpeg_loss(ecg):
    got = _native_image(ecg.pdf_bytes(jpeg=True, jpeg_quality=85)).astype(int)
    ref = np.asarray(ecg.image.convert("RGB")).astype(int)
    assert got.shape == ref.shape and 0 < np.abs(got - ref).mean() < 8


def test_rerendering_a_raster_pdf_resamples_it_so_native_extraction_is_preferred(ecg):
    """Documented limitation (found while building the fixtures): pdfium renders the page one pixel taller than the
    embedded image and resamples it, so thin lines drift by up to ~1 px. Truth positions are still findable with a small
    tolerance, but a re-render is NOT pixel-faithful - which is why raster pages should be read at native resolution."""
    g = _gray(ecg.pdf_bytes())
    ref = np.asarray(ecg.image.convert("L"))
    assert abs(g.shape[0] - ref.shape[0]) <= 1 and abs(g.shape[1] - ref.shape[1]) <= 1
    assert not (g.shape == ref.shape and np.array_equal(g, ref))
    for lead in ("I", "V5"):
        assert _dark_fraction(ecg, g, lead, "standard", radius=3, thresh=140) >= 0.9


def test_jpeg_raster_pdf_keeps_the_trace_findable():
    rep = e.make_report(dpi=DPI, degradations=(e.Degradation("jpeg", 50),))
    g = _gray(rep.pdf_bytes(jpeg=True, jpeg_quality=50))
    for lead in ("I", "V2", "V5"):
        assert _dark_fraction(rep, g, lead, "standard", radius=3, thresh=150) >= 0.93, lead


def test_printed_calibration_text_is_in_the_text_layer_only_when_printed():
    on = _text(e.make_report(dpi=100, print_calibration_text=True).pdf_bytes(vector=True))
    off = _text(e.make_report(dpi=100, print_calibration_text=False, calibration_pulse=False).pdf_bytes(vector=True))
    assert "25 mm/s" in on and "10 mm/mV" in on
    assert "mm/s" not in off and "mm/mV" not in off
    assert "SYNTHETIC TEST FIXTURE" in on and "NOT FOR CLINICAL USE" in on


def test_missing_lead_is_a_blank_panel_in_the_vector_pdf():
    rep = e.make_report(dpi=DPI, omit_leads=("V3",), label_leads=False)
    g = _gray(rep.pdf_bytes(vector=True))
    p = rep.truth.panel("V3")
    ppm = rep.truth.px_per_mm
    box = g[int((p.baseline_y_mm - 8) * ppm): int((p.baseline_y_mm + 8) * ppm), int((p.x_start_mm + 6) * ppm): int((p.x_end_mm - 2) * ppm)]
    assert box.min() > 100
    assert "V3" not in _text(rep.pdf_bytes(vector=True))                # and no label either


# ------------------------------------------------------------------------------------------------------ CTMT
@pytest.mark.parametrize("style", c.STYLES)
def test_ctmt_text_layer_contains_every_present_value_and_none_of_the_missing(style):
    miss = ("peak_bp", "peak_exercise.bp", "stage_2.st_v5_mm")
    rep = c.make_report(style=style, seed=4, missing=miss)
    text = _text(rep.pdf_bytes(vector=True))
    absent = [f.name for f in rep.truth.by_status("present") if f.printed_text not in text]
    assert absent == []
    assert "--" in text                                                       # missing table cells are printed as "--"
    label = c._SUMMARY_LABELS[style]["peak_bp"]
    assert label not in text                                                  # a missing summary field is simply not printed
    assert c._SUMMARY_LABELS[style]["resting_bp"] in text


@pytest.mark.parametrize("style", c.STYLES)
def test_ctmt_bounding_boxes_point_at_real_ink(style):
    rep = c.make_report(style=style, seed=2)
    pdf = rep.pdf_bytes(vector=True)
    ppm = DPI / 25.4
    grays = {i + 1: _gray(pdf, i) for i in range(rep.truth.n_pages)}
    present = rep.truth.by_status("present")
    bad = []
    for f in present[::3]:
        x0, y0, x1, y1 = f.bbox_mm
        g = grays[f.page]
        box = g[max(0, int((y0 - 1) * ppm)): int((y1 + 1) * ppm), max(0, int((x0 - 1) * ppm)): int((x1 + 1) * ppm)]
        if box.size == 0 or box.min() > 150:
            bad.append(f.name)
    assert bad == []
    # control: a region well below all content is blank
    assert grays[rep.truth.n_pages][int(262 * ppm): int(280 * ppm), int(10 * ppm): int(190 * ppm)].min() > 200


@pytest.mark.parametrize("style", c.STYLES)
def test_ctmt_raster_pdf_has_no_text_layer_one_image_per_page(style):
    rep = c.make_report(style=style, seed=1)
    data = rep.pdf_bytes(vector=False, dpi=150)
    d = _doc(data)
    assert len(d) == rep.truth.n_pages
    for i in range(len(d)):
        assert _object_types(data, i) == {pdfium_raw.FPDF_PAGEOBJ_IMAGE: 1}
        assert d[i].get_textpage().count_chars() == 0
        assert abs(d[i].get_width() / 72 * 25.4 - 210) < 0.6


# ----------------------------------------------------------------------------------------------- general / safety
def test_pdfs_are_deterministic_and_carry_the_synthetic_producer(ecg):
    assert ecg.pdf_bytes(vector=True) == ecg.pdf_bytes(vector=True)
    assert c.make_report(seed=2).pdf_bytes() == c.make_report(seed=2).pdf_bytes()
    assert _doc(ecg.pdf_bytes(vector=True)).get_metadata_value("Producer") == "synthetic-fixture-generator"


def test_write_bytes_safely_never_overwrites(tmp_path):
    p = sr.write_bytes_safely(tmp_path / "a.pdf", b"x")
    with pytest.raises(FileExistsError):
        sr.write_bytes_safely(p, b"y")
    assert p.read_bytes() == b"x"


@pytest.mark.parametrize("script", ["synthetic_ecg_report.py", "synthetic_ctmt_report.py"])
def test_sample_writer_clis_create_a_new_directory_and_refuse_an_existing_one(tmp_path, script):
    out = tmp_path / "samples"
    cmd = [sys.executable, "-B", str(ML / script), "--out", str(out)]
    r1 = subprocess.run(cmd, capture_output=True, text=True, cwd=ML)
    assert r1.returncode == 0 and sorted(p.suffix for p in out.iterdir()).count(".pdf") >= 2
    r2 = subprocess.run(cmd, capture_output=True, text=True, cwd=ML)
    assert r2.returncode != 0                                                   # FileExistsError: nothing overwritten


def test_characterization_existing_classifier_needs_large_header_text_on_raster_ecg_pages():
    """CHARACTERIZATION of existing Phase 8 behaviour (a Stage A finding, measured on SYNTHETIC pages only).

    The page classifier is text-evidence based and OCRs at 110 DPI. A raster ECG page whose header text is a typical ~9 pt
    (3.2 mm) yields no readable evidence and is sent to human review as 'uncertain' (it fails SAFE, it does not guess);
    at >= ~13 pt (4.5 mm) it is recognised. Whether real reports behave this way must be confirmed on real data.
    If Stage B improves classification (e.g. with grid/trace evidence) this test is expected to change deliberately.
    """
    from app.pdfpipeline.config import PipelineConfig
    from app.pdfpipeline.pipeline import process_pdf_bytes

    def page_type(size):
        rep = e.make_report(layout="3x4_rhythm", dpi=200, header_size_mm=size, draw_grid=False)
        return process_pdf_bytes(rep.pdf_bytes(), PipelineConfig(write_images=False)).pages[0]

    small, big = page_type(3.2), page_type(4.5)
    assert small.page_type.value == "uncertain" and small.review_status.value == "required"
    assert "insufficient_text_evidence" in small.review_reasons
    assert big.page_type.value == "ecg" and big.review_status.value == "not_required"
