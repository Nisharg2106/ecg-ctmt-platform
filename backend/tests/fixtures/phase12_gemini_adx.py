"""Synthetic Gemini A-DX CTMT PDF fixture generators for Phase 12 tests.

Generates synthetic (non-PHI) Gemini A-DX style stress-test reports using the
project's ``synthetic_render`` engine (no PyMuPDF dependency required):
- Embedded text or rasterized (scanned) image pages
- Upright (0 deg) or rotated (e.g. 270 deg / 90 deg CCW) page orientations
- Optional cover page so the CTMT report lands on 1-based page 2
- Negative fixture with generic CTMT terms but no Gemini A-DX / Allengers branding
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "ml" / "datasets") not in sys.path:
    sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_render as sr  # noqa: E402


@dataclass(frozen=True)
class GeminiAdxFixtureSpec:
    include_cover_page: bool = True
    raster: bool = False
    rotate_deg: int = 270
    workload_unit: Optional[str] = None  # None -> "11", "METs" -> "11 METs"
    max_hr: int = 154
    max_bp: str = "150/80"
    peak_bp: str = "152/82"
    exercise_duration: str = "09:44"
    recovery3_label: str = "Recovery"


def _build_gemini_scene(spec: GeminiAdxFixtureSpec) -> sr.Scene:
    scene = sr.Scene(width_mm=210.0, height_mm=297.0)

    def txt(x: float, y: float, s: str, size: float = 3.4, bold: bool = False) -> None:
        scene.ops.append(sr.Text(x_mm=x, y_mm=y, text=s, size_mm=size, bold=bold))

    txt(14, 15, "SYNTHETIC TEST FIXTURE - NOT A REAL RECORD", size=2.8)
    txt(14, 24, "Gemini A-DX by Allengers", size=4.4, bold=True)
    txt(14, 31, "Treadmill Stress Test Summary", size=3.6, bold=True)

    txt(14, 42, f"Exercise Duration : {spec.exercise_duration}")
    txt(14, 48, f"Max HR attained : {spec.max_hr} bpm")
    txt(14, 54, f"Max BP : {spec.max_bp}")
    wl_str = f"11 {spec.workload_unit}" if spec.workload_unit else "11"
    txt(14, 60, f"Max WorkLoad attained : {wl_str}")

    y_hdr = 74.0
    cols = [
        (14, "Stage"),
        (44, "Duration"),
        (72, "Speed (mph)"),
        (104, "Elevation"),
        (132, "METs"),
        (154, "Rate"),
        (174, "BP"),
    ]
    for x, label in cols:
        txt(x, y_hdr, label, size=3.2, bold=True)

    rows = [
        ("Supine", "00:00", "0.0", "0.0", "1.0", "76", "120/76"),
        ("Standing", "00:30", "0.0", "0.0", "1.2", "84", "122/78"),
        ("HV", "01:00", "0.0", "0.0", "1.3", "92", "124/78"),
        ("ExStart", "00:00", "1.7", "10.0", "4.6", "102", "128/78"),
        ("Stage 1", "03:00", "1.7", "10.0", "4.6", "118", "134/80"),
        ("Stage 2", "06:00", "2.5", "12.0", "7.0", "136", "142/80"),
        ("PeakEx", "09:44", "3.4", "14.0", "11.0", str(spec.max_hr), spec.peak_bp),
        ("Recovery", "01:00", "0.0", "0.0", "2.0", "128", "140/80"),
        ("Recovery", "03:00", "0.0", "0.0", "1.5", "108", "130/78"),
        (spec.recovery3_label, "05:00", "0.0", "0.0", "1.2", "92", "124/76"),
    ]

    y = 82.0
    for row in rows:
        for (x, _), val in zip(cols, row):
            txt(x, y, val, size=3.1)
        y += 7.0

    return scene


def make_gemini_adx_pdf(spec: Optional[GeminiAdxFixtureSpec] = None) -> bytes:
    """Build a synthetic Gemini A-DX PDF matching ``spec``."""
    spec = spec or GeminiAdxFixtureSpec()
    pages: list[sr.PdfPage] = []

    if spec.include_cover_page:
        cover = sr.Scene(width_mm=210.0, height_mm=297.0)
        cover.ops.append(sr.Text(14, 24, "SYNTHETIC COVER PAGE - ECG SUMMARY", size_mm=4.0, bold=True))
        pages.append(sr.scene_to_pdf_page(cover))

    ctmt_scene = _build_gemini_scene(spec)
    if spec.raster:
        img = sr.render_raster(ctmt_scene, dpi=200)
        if spec.rotate_deg:
            # PIL rotate is CCW; PDF /Rotate clockwise degrees
            img = img.rotate(-spec.rotate_deg, expand=True)
        pages.append(sr.raster_pdf_page(img, dpi=200))
        return sr.build_pdf(pages)

    pages.append(sr.scene_to_pdf_page(ctmt_scene))
    raw_pdf = sr.build_pdf(pages)
    if not spec.rotate_deg:
        return raw_pdf

    # Inject /Rotate <deg> on the last /Type /Page object and recompute xref offsets.
    marker = b"/Type /Page /Parent 2 0 R"
    idx = raw_pdf.rfind(marker)
    assert idx != -1
    insertion = f" /Rotate {int(spec.rotate_deg)}".encode("ascii")
    patched = raw_pdf[: idx + len(marker)] + insertion + raw_pdf[idx + len(marker) :]
    # Recompute xref table cleanly
    obj_positions = {int(m.group(1)): m.start() for m in re.finditer(rb"(\d+) 0 obj\b", patched)}
    xref_pos = patched.rfind(b"\nxref\n") + 1
    trailer_pos = patched.rfind(b"\ntrailer\n") + 1
    n_objs = max(obj_positions) + 1
    xref_lines = [f"xref\n0 {n_objs}\n0000000000 65535 f \n".encode("ascii")]
    for obj_id in range(1, n_objs):
        xref_lines.append(f"{obj_positions[obj_id]:010d} 00000 n \n".encode("ascii"))
    trailer_part = re.sub(
        rb"startxref\n\d+\n",
        f"startxref\n{xref_pos}\n".encode("ascii"),
        patched[trailer_pos:],
    )
    return patched[:xref_pos] + b"".join(xref_lines) + trailer_part


def make_generic_non_gemini_ctmt_pdf() -> bytes:
    """Build a synthetic CTMT-like PDF that lacks Gemini A-DX / Allengers branding."""
    scene = sr.Scene(width_mm=210.0, height_mm=297.0)
    lines = [
        "SYNTHETIC TEST FIXTURE - GENERIC STRESS REPORT",
        "Treadmill Stress Test",
        "Exercise Duration : 08:15",
        "Max HR : 148 bpm",
        "Max BP : 146/82 mmHg",
        "Stage    Time    HR    BP    METs",
        "ExStart  00:00   98    126/78  4.6",
        "Stage 1  03:00   120   136/80  4.6",
        "PeakEx   08:15   148   146/82  9.8",
        "Recovery 01:00   118   132/78  2.0",
    ]
    y = 22.0
    for line in lines:
        scene.ops.append(sr.Text(14, y, line, size_mm=3.5))
        y += 7.0
    return sr.build_pdf([sr.scene_to_pdf_page(scene)])


def make_gemini_adx_unreadable_table_pdf() -> bytes:
    """Build a recognized Gemini A-DX PDF whose stage table header has no readable rows."""
    scene = sr.Scene(width_mm=210.0, height_mm=297.0)
    lines = [
        "SYNTHETIC TEST FIXTURE - NOT A REAL RECORD",
        "Gemini A-DX by Allengers",
        "Treadmill Stress Test Summary",
        "Exercise Time : 07:30",
        "Max HR attained : 142 bpm",
        # Deliberately omit Max BP and Max WorkLoad to verify summary missing flags too
        "Stage    Duration    Speed (mph)    Elevation    METs    Rate    BP",
        "UNREADABLE / CORRUPTED TABLE CONTENT",
    ]
    y = 22.0
    for line in lines:
        scene.ops.append(sr.Text(14, y, line, size_mm=3.4))
        y += 7.0
    return sr.build_pdf([sr.scene_to_pdf_page(scene)])


def make_cross_page_allengers_pdf() -> bytes:
    """Build a 3-page PDF where Allengers vendor is on page 1 and Gemini-style summary+table is on page 3."""
    p1 = sr.Scene(width_mm=210.0, height_mm=297.0)
    p1.ops.append(sr.Text(14, 24, "SYNTHETIC TEST FIXTURE - ECG PAGE", size_mm=3.2))
    p1.ops.append(sr.Text(14, 40, "Allengers ECG (Pisces) 12-Lead Strip", size_mm=3.8, bold=True))

    p2 = sr.Scene(width_mm=210.0, height_mm=297.0)
    p2.ops.append(sr.Text(14, 24, "SYNTHETIC TEST FIXTURE - INTERMEDIATE ECG PAGE", size_mm=3.2))

    p3 = sr.Scene(width_mm=210.0, height_mm=297.0)
    p3.ops.append(sr.Text(14, 20, "SYNTHETIC TEST FIXTURE - STRESS REPORT", size_mm=3.0))
    # Deliberately omit "Allengers" / "Gemini A-DX" text on page 3
    p3.ops.append(sr.Text(14, 34, "Exercise Time : 08:59", size_mm=3.4))
    p3.ops.append(sr.Text(14, 40, "Max HR Attained : 159 bpm", size_mm=3.4))
    p3.ops.append(sr.Text(14, 46, "Max BP Attained : 135/85", size_mm=3.4))
    p3.ops.append(sr.Text(14, 52, "Max WorkLoad Attained : 10.2", size_mm=3.4))

    cols = [
        (14, "Stage"),
        (48, "Duration"),
        (74, "Speed(mph)"),
        (106, "Elevation"),
        (134, "METs"),
        (156, "Rate"),
        (176, "BP"),
    ]
    for x, label in cols:
        p3.ops.append(sr.Text(x, 68, label, size_mm=3.1, bold=True))

    rows = [
        ("Supine", "0:19", "0.0", "0.0", "1.0", "80", "120/80"),
        ("Warm Up", "0:09", "0.0", "0.0", "1.0", "78", "120/80"),
        ("ExStart", "0:42", "1.0", "0.0", "1.0", "95", "120/80"),
        ("BRUCE Stage 1", "3:00", "1.7", "10.0", "4.7", "112", "125/85"),
        ("PeakEx", "2:59", "3.4", "14.0", "10.2", "159", "135/85"),
        ("Recovery", "1:00", "1.1", "0.0", "1.2", "144", "125/85"),
    ]
    y = 76.0
    for row in rows:
        for (x, _), val in zip(cols, row):
            p3.ops.append(sr.Text(x, y, val, size_mm=3.0))
        y += 7.0

    return sr.build_pdf([sr.scene_to_pdf_page(p) for p in (p1, p2, p3)])


def make_mixed_vendor_generic_ctmt_pdf() -> bytes:
    """Build a mixed-vendor PDF: Allengers ECG on page 1 + generic/non-Gemini CTMT on page 2."""
    p1 = sr.Scene(width_mm=210.0, height_mm=297.0)
    p1.ops.append(sr.Text(14, 24, "Allengers ECG (Pisces) 12-Lead Strip", size_mm=3.8, bold=True))

    p2 = sr.Scene(width_mm=210.0, height_mm=297.0)
    lines = [
        "Schiller Spandan V 4.51",
        "Treadmill Stress Test",
        "Exercise Duration : 08:15",
        "Max HR : 148 bpm",
        "Max BP : 146/82 mmHg",
        "Stage    Time    HR    BP    METs",
        "ExStart  00:00   98    126/78  4.6",
        "PeakEx   08:15   148   146/82  9.8",
    ]
    y = 24.0
    for line in lines:
        p2.ops.append(sr.Text(14, y, line, size_mm=3.4))
        y += 7.0

    return sr.build_pdf([sr.scene_to_pdf_page(p1), sr.scene_to_pdf_page(p2)])
