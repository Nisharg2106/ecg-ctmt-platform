"""
Synthetic CTMT (Cardiovascular Treadmill Stress Test) Report & Ground-Truth Generator.

Produces multi-vendor synthetic CTMT PDF reports with paired structured ground-truth data.
Includes 3 distinct fictional vendor templates with realistic variations in layout,
table formatting, multi-page structure, and explicit handling of missing/ambiguous fields.

All generated reports are strictly synthetic and clearly watermarked:
"SYNTHETIC — NOT REAL PATIENT DATA"
"""
from __future__ import annotations

import io
import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw, ImageFont

CtmtVendorType = Literal["cardiopulse", "apextread", "velocardio"]


@dataclass
class CtmtStageRecord:
    phase_name: str
    stage_time: str
    total_time: str
    speed_kmh: float | None
    grade_pct: float | None
    heart_rate_bpm: int
    bp_systolic: int | None
    bp_diastolic: int | None
    rpp_x100: float | None
    mets: float | None
    st_level_lead_ii_mm: float | None
    st_level_lead_v5_mm: float | None
    is_ambiguous: bool = False
    ambiguity_reason: str | None = None


@dataclass
class CtmtRecoveryRecord:
    recovery_phase: str
    time_min: int
    heart_rate_bpm: int
    bp_systolic: int | None
    bp_diastolic: int | None
    is_missing: bool = False


@dataclass
class CtmtGroundTruth:
    patient_id_ref: str
    test_date: str
    vendor_template: str
    protocol: str
    resting_hr_bpm: int
    resting_bp_systolic: int
    resting_bp_diastolic: int
    target_hr_bpm: int
    max_hr_achieved_bpm: int
    pct_target_hr: float
    stages: list[dict[str, Any]]
    recovery: list[dict[str, Any]]
    missing_fields: list[str]
    ambiguous_fields: list[dict[str, Any]]
    page_count: int
    is_synthetic: bool = True
    disclaimer: str = "SYNTHETIC — NOT REAL PATIENT DATA"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_json())


@dataclass
class CtmtFixtureOutput:
    pdf_bytes: bytes
    ground_truth: CtmtGroundTruth
    page_count: int
    vendor_template: str

    def save_to_directory(self, output_dir: str | Path, base_name: str) -> dict[str, str]:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        pdf_path = out_path / f"{base_name}.pdf"
        json_path = out_path / f"{base_name}_ground_truth.json"

        pdf_path.write_bytes(self.pdf_bytes)
        self.ground_truth.save_json(str(json_path))

        return {
            "pdf": str(pdf_path),
            "ground_truth_json": str(json_path),
        }


def _get_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidate_fonts = [
        "arialbd.ttf" if bold else "arial.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for font_path in candidate_fonts:
        try:
            return ImageFont.truetype(font_path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default(size=size)


# Standard Bruce protocol reference speed/grade
BRUCE_SPEC = {
    "Stage 1": (2.7, 10.0, 4.8),
    "Stage 2": (4.0, 12.0, 7.0),
    "Stage 3": (5.5, 14.0, 10.1),
    "Stage 4": (6.8, 16.0, 13.5),
}


def build_synthetic_ctmt_ground_truth(
    vendor: CtmtVendorType,
    seed: int = 42,
    patient_id_ref: str = "SYN-CTMT-2026-0042",
    has_ambiguity: bool = False,
    has_missing_recovery_bp: bool = False,
) -> CtmtGroundTruth:
    """
    Synthesizes structured ground-truth measurements for a stress test case.
    """
    rng = random.Random(seed)
    resting_hr = rng.randint(64, 82)
    resting_sbp = rng.randint(114, 128)
    resting_dbp = rng.randint(72, 84)

    age = rng.randint(45, 65)
    target_hr = int(round(0.85 * (220 - age)))

    stages: list[CtmtStageRecord] = []
    # Baseline rest
    stages.append(
        CtmtStageRecord(
            phase_name="Resting Supine",
            stage_time="03:00",
            total_time="03:00",
            speed_kmh=None,
            grade_pct=None,
            heart_rate_bpm=resting_hr,
            bp_systolic=resting_sbp,
            bp_diastolic=resting_dbp,
            rpp_x100=round(resting_hr * resting_sbp / 100.0, 1),
            mets=1.0,
            st_level_lead_ii_mm=0.0,
            st_level_lead_v5_mm=0.0,
        )
    )

    curr_hr = resting_hr
    curr_sbp = resting_sbp
    missing_fields: list[str] = []
    ambiguous_fields: list[dict[str, Any]] = []

    for idx, (st_name, (speed, grade, mets)) in enumerate(BRUCE_SPEC.items()):
        curr_hr += rng.randint(18, 26)
        curr_sbp += rng.randint(10, 18)
        dbp = resting_dbp + rng.randint(-4, 4)
        st_ii = round(rng.uniform(-0.4, 0.2), 2)
        st_v5 = round(rng.uniform(-0.6, 0.1), 2)

        is_ambig = False
        ambig_reason = None
        # In vendor velocardio or when has_ambiguity is True, introduce an ambiguous field
        if has_ambiguity and idx == 2:
            is_ambig = True
            ambig_reason = "Motion artifact during Stage 3 caused fluctuating ST measurements"
            ambiguous_fields.append({"field": f"{st_name}.st_level_lead_v5_mm", "reason": ambig_reason})

        stages.append(
            CtmtStageRecord(
                phase_name=st_name,
                stage_time="03:00",
                total_time=f"{(idx + 2) * 3:02d}:00",
                speed_kmh=speed,
                grade_pct=grade,
                heart_rate_bpm=curr_hr,
                bp_systolic=curr_sbp,
                bp_diastolic=dbp,
                rpp_x100=round(curr_hr * curr_sbp / 100.0, 1),
                mets=mets,
                st_level_lead_ii_mm=st_ii,
                st_level_lead_v5_mm=st_v5,
                is_ambiguous=is_ambig,
                ambiguity_reason=ambig_reason,
            )
        )

    # Peak exercise
    peak_hr = curr_hr
    stages.append(
        CtmtStageRecord(
            phase_name="Peak Exercise",
            stage_time="00:30",
            total_time="12:30",
            speed_kmh=6.8,
            grade_pct=16.0,
            heart_rate_bpm=peak_hr,
            bp_systolic=curr_sbp + 4,
            bp_diastolic=resting_dbp + 2,
            rpp_x100=round(peak_hr * (curr_sbp + 4) / 100.0, 1),
            mets=13.5,
            st_level_lead_ii_mm=round(rng.uniform(-0.5, 0.0), 2),
            st_level_lead_v5_mm=round(rng.uniform(-0.7, -0.1), 2),
        )
    )

    # Recovery phases
    recovery: list[CtmtRecoveryRecord] = []
    rec_hr = peak_hr
    rec_sbp = curr_sbp + 4

    for rec_min in [1, 2, 3, 5]:
        rec_hr = max(resting_hr, rec_hr - rng.randint(16, 26))
        rec_sbp = max(resting_sbp, rec_sbp - rng.randint(8, 16))

        # Check for missing recovery BP scenario
        if has_missing_recovery_bp and rec_min == 3:
            missing_fields.append("recovery_3min.bp")
            recovery.append(
                CtmtRecoveryRecord(
                    recovery_phase=f"Recovery {rec_min} min",
                    time_min=rec_min,
                    heart_rate_bpm=rec_hr,
                    bp_systolic=None,
                    bp_diastolic=None,
                    is_missing=True,
                )
            )
        else:
            recovery.append(
                CtmtRecoveryRecord(
                    recovery_phase=f"Recovery {rec_min} min",
                    time_min=rec_min,
                    heart_rate_bpm=rec_hr,
                    bp_systolic=rec_sbp,
                    bp_diastolic=resting_dbp,
                )
            )

    pct_target = round((peak_hr / target_hr) * 100.0, 1)
    page_count = 2 if vendor == "velocardio" else 1

    return CtmtGroundTruth(
        patient_id_ref=patient_id_ref,
        test_date="2026-11-20",
        vendor_template=vendor,
        protocol="Bruce Treadmill Protocol",
        resting_hr_bpm=resting_hr,
        resting_bp_systolic=resting_sbp,
        resting_bp_diastolic=resting_dbp,
        target_hr_bpm=target_hr,
        max_hr_achieved_bpm=peak_hr,
        pct_target_hr=pct_target,
        stages=[asdict(s) for s in stages],
        recovery=[asdict(r) for r in recovery],
        missing_fields=missing_fields,
        ambiguous_fields=ambiguous_fields,
        page_count=page_count,
    )


# ---------------------------------------------------------------------------
# Vendor Template 1: "CardioPulse StressWorks Pro" (Single-Page Tabular)
# ---------------------------------------------------------------------------
def _render_vendor_cardiopulse(gt: CtmtGroundTruth) -> Image.Image:
    width, height = 850, 1100
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_title = _get_font(18, bold=True)
    f_sub = _get_font(11, bold=True)
    f_text = _get_font(10)
    f_small = _get_font(9)
    f_watermark = _get_font(13, bold=True)

    # Watermark
    draw.text((40, 15), "SYNTHETIC — NOT REAL PATIENT DATA", fill=(220, 20, 20), font=f_watermark)
    draw.text((width - 240, 15), f"REF: {gt.patient_id_ref}", fill=(100, 100, 100), font=f_small)

    # Header Box
    draw.rectangle([(40, 40), (width - 40, 110)], outline=(30, 60, 120), width=2)
    draw.text((50, 48), "CARDIOPULSE STRESSWORKS PRO v4.2", fill=(20, 45, 95), font=f_title)
    draw.text((50, 78), f"Protocol: {gt.protocol}  |  Date: {gt.test_date}", fill=(50, 50, 50), font=f_sub)
    draw.text((width - 280, 80), f"Target HR: {gt.target_hr_bpm} bpm (85% MPHR)", fill=(40, 40, 40), font=f_text)

    # Hemodynamics Summary Bar
    draw.rectangle([(40, 120), (width - 40, 160)], fill=(240, 244, 250), outline=(200, 210, 230))
    summary_line = (
        f"Resting BP: {gt.resting_bp_systolic}/{gt.resting_bp_diastolic} mmHg  |  "
        f"Resting HR: {gt.resting_hr_bpm} bpm  |  "
        f"Peak HR: {gt.max_hr_achieved_bpm} bpm ({gt.pct_target_hr}% target)"
    )
    draw.text((50, 132), summary_line, fill=(20, 30, 40), font=f_sub)

    # Main Exercise Table
    draw.text((40, 175), "EXERCISE STAGE PROGRESSION (BRUCE PROTOCOL)", fill=(20, 45, 95), font=f_sub)

    table_top = 200
    row_height = 28
    cols = [
        ("Phase", 45, 145),
        ("Stage", 150, 195),
        ("Total", 200, 245),
        ("Speed", 250, 295),
        ("Grade", 300, 345),
        ("HR", 350, 395),
        ("BP (mmHg)", 400, 480),
        ("RPP/100", 485, 545),
        ("METs", 550, 600),
        ("ST II", 605, 655),
        ("ST V5", 660, 715),
    ]

    # Header row
    draw.rectangle([(40, table_top), (width - 40, table_top + row_height)], fill=(225, 235, 245), outline=(180, 200, 220))
    for title, c_left, _ in cols:
        draw.text((c_left, table_top + 6), title, fill=(20, 30, 50), font=f_small)

    y = table_top + row_height
    for s in gt.stages:
        draw.rectangle([(40, y), (width - 40, y + row_height)], outline=(220, 225, 235))
        bp_str = f"{s['bp_systolic']}/{s['bp_diastolic']}" if s['bp_systolic'] else "---"
        spd_str = f"{s['speed_kmh']:.1f}" if s['speed_kmh'] is not None else "-"
        grd_str = f"{s['grade_pct']:.0f}%" if s['grade_pct'] is not None else "-"
        st2_str = f"{s['st_level_lead_ii_mm']:+.2f}" if s['st_level_lead_ii_mm'] is not None else "-"
        st5_str = f"{s['st_level_lead_v5_mm']:+.2f}" if s['st_level_lead_v5_mm'] is not None else "-"
        if s.get("is_ambiguous"):
            st5_str += " *"

        vals = [
            s["phase_name"][:12],
            s["stage_time"],
            s["total_time"],
            spd_str,
            grd_str,
            str(s["heart_rate_bpm"]),
            bp_str,
            str(s["rpp_x100"] or "-"),
            str(s["mets"] or "-"),
            st2_str,
            st5_str,
        ]
        for val, (_, c_left, _) in zip(vals, cols):
            draw.text((c_left, y + 7), val, fill=(30, 30, 30), font=f_small)
        y += row_height

    # Recovery Table
    y += 20
    draw.text((40, y), "RECOVERY PROTOCOL", fill=(20, 45, 95), font=f_sub)
    y += 25
    draw.rectangle([(40, y), (width - 40, y + row_height)], fill=(240, 245, 240), outline=(200, 220, 200))
    rec_cols = [("Recovery Phase", 50), ("Time (min)", 220), ("HR (bpm)", 350), ("BP (mmHg)", 480)]
    for title, c_x in rec_cols:
        draw.text((c_x, y + 6), title, fill=(20, 40, 20), font=f_small)

    y += row_height
    for r in gt.recovery:
        draw.rectangle([(40, y), (width - 40, y + row_height)], outline=(225, 235, 225))
        bp_val = f"{r['bp_systolic']}/{r['bp_diastolic']}" if (r['bp_systolic'] and not r['is_missing']) else "--- (Not recorded)"
        draw.text((50, y + 7), r["recovery_phase"], fill=(30, 30, 30), font=f_small)
        draw.text((220, y + 7), f"{r['time_min']}:00", fill=(30, 30, 30), font=f_small)
        draw.text((350, y + 7), str(r["heart_rate_bpm"]), fill=(30, 30, 30), font=f_small)
        draw.text((480, y + 7), bp_val, fill=(30, 30, 30) if not r['is_missing'] else (180, 50, 50), font=f_small)
        y += row_height

    # Summary Footer
    draw.line([(40, height - 70), (width - 40, height - 70)], fill=(180, 180, 180), width=1)
    draw.text((40, height - 55), "CARDIOPULSE STRESSWORKS — PROPRIETARY RESEARCH ARCHITECTURE", fill=(120, 120, 120), font=f_small)
    draw.text((width - 320, height - 55), "SYNTHETIC FIXTURE — STAGE A VALIDATION", fill=(120, 120, 120), font=f_small)

    return img


# ---------------------------------------------------------------------------
# Vendor Template 2: "ApexTread Ergometry Suite" (Boxed Multi-Section)
# ---------------------------------------------------------------------------
def _render_vendor_apextread(gt: CtmtGroundTruth) -> Image.Image:
    width, height = 850, 1100
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_title = _get_font(16, bold=True)
    f_sub = _get_font(11, bold=True)
    f_body = _get_font(10)
    f_small = _get_font(9)
    f_watermark = _get_font(13, bold=True)

    # Top Watermark
    draw.text((40, 15), "SYNTHETIC — NOT REAL PATIENT DATA", fill=(200, 30, 30), font=f_watermark)

    # Header Box
    draw.rectangle([(40, 40), (width - 40, 95)], fill=(245, 247, 250), outline=(120, 140, 160), width=1)
    draw.text((55, 48), "APEXTREAD CLINICAL ERGOMETRY SUITE", fill=(15, 30, 60), font=f_title)
    draw.text((55, 72), f"PATIENT REF: {gt.patient_id_ref}  |  TEST DATE: {gt.test_date}", fill=(70, 70, 70), font=f_body)

    # Box 1: Resting Baseline
    draw.rectangle([(40, 110), (width - 40, 180)], outline=(180, 190, 200), width=1)
    draw.rectangle([(40, 110), (width - 40, 130)], fill=(230, 235, 242))
    draw.text((50, 114), "1. BASELINE RESTING HEMODYNAMICS", fill=(30, 40, 60), font=f_sub)
    draw.text((55, 142), f"Resting Heart Rate: {gt.resting_hr_bpm} bpm", fill=(30, 30, 30), font=f_body)
    draw.text((300, 142), f"Resting Blood Pressure: {gt.resting_bp_systolic}/{gt.resting_bp_diastolic} mmHg", fill=(30, 30, 30), font=f_body)
    draw.text((55, 160), f"Target Max HR (85%): {gt.target_hr_bpm} bpm", fill=(30, 30, 30), font=f_body)
    draw.text((300, 160), f"Max Achieved HR: {gt.max_hr_achieved_bpm} bpm ({gt.pct_target_hr}% of target)", fill=(30, 30, 30), font=f_body)

    # Box 2: Exercise Stages
    draw.rectangle([(40, 195), (width - 40, 440)], outline=(180, 190, 200), width=1)
    draw.rectangle([(40, 195), (width - 40, 215)], fill=(230, 235, 242))
    draw.text((50, 199), "2. EXERCISE TESTING STAGES (BRUCE PROTOCOL)", fill=(30, 40, 60), font=f_sub)

    y = 225
    h_row = [("Phase / Stage", 55), ("Duration", 200), ("Workload", 280), ("Heart Rate", 380), ("Blood Pressure", 490), ("METs", 620), ("ST II (mm)", 710)]
    for name, pos_x in h_row:
        draw.text((pos_x, y), name, fill=(80, 80, 80), font=f_small)
    draw.line([(45, y + 16), (width - 45, y + 16)], fill=(200, 200, 200))
    y += 22

    for s in gt.stages[1:]:  # Exercise stages
        bp = f"{s['bp_systolic']}/{s['bp_diastolic']} mmHg" if s['bp_systolic'] else "---"
        wkload = f"{s['speed_kmh']:.1f} km/h @ {s['grade_pct']:.0f}%" if s['speed_kmh'] else "Rest"
        st2 = f"{s['st_level_lead_ii_mm']:+.2f}" if s['st_level_lead_ii_mm'] is not None else "-"
        draw.text((55, y), s["phase_name"], fill=(20, 20, 20), font=f_small)
        draw.text((200, y), s["stage_time"], fill=(20, 20, 20), font=f_small)
        draw.text((280, y), wkload, fill=(20, 20, 20), font=f_small)
        draw.text((380, y), f"{s['heart_rate_bpm']} bpm", fill=(20, 20, 20), font=f_small)
        draw.text((490, y), bp, fill=(20, 20, 20), font=f_small)
        draw.text((620, y), str(s["mets"] or "-"), fill=(20, 20, 20), font=f_small)
        draw.text((710, y), st2, fill=(20, 20, 20), font=f_small)
        y += 24

    # Box 3: Post-Ex Recovery
    draw.rectangle([(40, 455), (width - 40, 610)], outline=(180, 190, 200), width=1)
    draw.rectangle([(40, 455), (width - 40, 475)], fill=(230, 235, 242))
    draw.text((50, 459), "3. POST-EXERCISE RECOVERY SUMMARY", fill=(30, 40, 60), font=f_sub)

    y = 485
    r_hdr = [("Interval", 55), ("HR (bpm)", 200), ("Blood Pressure", 350), ("Status", 520)]
    for name, pos_x in r_hdr:
        draw.text((pos_x, y), name, fill=(80, 80, 80), font=f_small)
    draw.line([(45, y + 16), (width - 45, y + 16)], fill=(200, 200, 200))
    y += 22

    for r in gt.recovery:
        bp_s = f"{r['bp_systolic']}/{r['bp_diastolic']} mmHg" if not r['is_missing'] else "NOT OBTAINED"
        stat = "Normal recovery response" if not r['is_missing'] else "Measurement omitted per protocol"
        draw.text((55, y), r["recovery_phase"], fill=(20, 20, 20), font=f_small)
        draw.text((200, y), str(r["heart_rate_bpm"]), fill=(20, 20, 20), font=f_small)
        draw.text((350, y), bp_s, fill=(20, 20, 20) if not r['is_missing'] else (180, 40, 40), font=f_small)
        draw.text((520, y), stat, fill=(60, 60, 60), font=f_small)
        y += 24

    # Box 4: Test Observations & Notes
    draw.rectangle([(40, 625), (width - 40, 720)], outline=(180, 190, 200), width=1)
    draw.rectangle([(40, 625), (width - 40, 645)], fill=(230, 235, 242))
    draw.text((50, 629), "4. TEST PROTOCOL COMMENTS & AMBIGUITY NOTES", fill=(30, 40, 60), font=f_sub)
    if gt.ambiguous_fields:
        draw.text((55, 660), f"AMBIGUITY FLAGGED: {gt.ambiguous_fields[0]['reason']}", fill=(180, 40, 40), font=f_small)
    else:
        draw.text((55, 660), "Zero measurement ambiguities recorded. Test executed to maximal volitional exertion.", fill=(50, 50, 50), font=f_small)
    draw.text((55, 685), "SYNTHETIC REPRODUCIBLE DATASET GENERATED FOR STAGE A BENCHMARKING", fill=(80, 80, 80), font=f_small)

    return img


# ---------------------------------------------------------------------------
# Vendor Template 3: "VeloCardio Dynamics 9000" (Multi-Page Report)
# ---------------------------------------------------------------------------
def _render_vendor_velocardio_page1(gt: CtmtGroundTruth) -> Image.Image:
    width, height = 850, 1100
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_title = _get_font(18, bold=True)
    f_sub = _get_font(12, bold=True)
    f_body = _get_font(10)
    f_small = _get_font(9)
    f_watermark = _get_font(13, bold=True)

    # Page 1 Header
    draw.text((40, 15), "SYNTHETIC — NOT REAL PATIENT DATA", fill=(210, 30, 30), font=f_watermark)
    draw.text((width - 160, 15), "PAGE 1 OF 2", fill=(80, 80, 80), font=f_sub)

    draw.text((40, 45), "VELOCARDIO DYNAMICS 9000 ERGOSYSTEM", fill=(10, 80, 70), font=f_title)
    draw.line([(40, 75), (width - 40, 75)], fill=(10, 80, 70), width=2)

    # Patient & Protocol Overview
    draw.text((40, 90), f"SYNTHETIC ID: {gt.patient_id_ref}", fill=(30, 30, 30), font=f_body)
    draw.text((40, 110), f"TEST DATE: {gt.test_date}  |  PROTOCOL: {gt.protocol}", fill=(30, 30, 30), font=f_body)
    draw.text((40, 130), f"TARGET HR (85%): {gt.target_hr_bpm} bpm  |  MAX HR: {gt.max_hr_achieved_bpm} bpm ({gt.pct_target_hr}%)", fill=(30, 30, 30), font=f_body)

    # Section 1: Exercise Stage Progression
    draw.text((40, 170), "EXERCISE WORKLOAD & HEMODYNAMICS", fill=(10, 80, 70), font=f_sub)

    table_top = 200
    row_h = 30
    draw.rectangle([(40, table_top), (width - 40, table_top + row_h)], fill=(230, 245, 240))
    cols = [("Stage", 50), ("Stage Time", 180), ("Speed (km/h)", 280), ("Grade (%)", 380), ("HR (bpm)", 480), ("BP (mmHg)", 580), ("METs", 700)]
    for name, c_x in cols:
        draw.text((c_x, table_top + 8), name, fill=(20, 40, 30), font=f_small)

    y = table_top + row_h
    for s in gt.stages:
        draw.line([(40, y), (width - 40, y)], fill=(220, 230, 225))
        bp = f"{s['bp_systolic']}/{s['bp_diastolic']}" if s['bp_systolic'] else "---"
        draw.text((50, y + 7), s["phase_name"], fill=(30, 30, 30), font=f_small)
        draw.text((180, y + 7), s["stage_time"], fill=(30, 30, 30), font=f_small)
        draw.text((280, y + 7), f"{s['speed_kmh']:.1f}" if s['speed_kmh'] else "-", fill=(30, 30, 30), font=f_small)
        draw.text((380, y + 7), f"{s['grade_pct']:.0f}%" if s['grade_pct'] else "-", fill=(30, 30, 30), font=f_small)
        draw.text((480, y + 7), str(s["heart_rate_bpm"]), fill=(30, 30, 30), font=f_small)
        draw.text((580, y + 7), bp, fill=(30, 30, 30), font=f_small)
        draw.text((700, y + 7), str(s["mets"] or "-"), fill=(30, 30, 30), font=f_small)
        y += row_h

    draw.text((40, y + 30), "CONTINUED ON PAGE 2 — ST-SEGMENT ANALYSIS & RECOVERY DATA", fill=(80, 80, 80), font=f_body)
    return img


def _render_vendor_velocardio_page2(gt: CtmtGroundTruth) -> Image.Image:
    width, height = 850, 1100
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_title = _get_font(18, bold=True)
    f_sub = _get_font(12, bold=True)
    f_body = _get_font(10)
    f_small = _get_font(9)
    f_watermark = _get_font(13, bold=True)

    # Page 2 Header
    draw.text((40, 15), "SYNTHETIC — NOT REAL PATIENT DATA", fill=(210, 30, 30), font=f_watermark)
    draw.text((width - 160, 15), "PAGE 2 OF 2", fill=(80, 80, 80), font=f_sub)

    draw.text((40, 45), "VELOCARDIO DYNAMICS 9000 — ADVANCED ST & RECOVERY", fill=(10, 80, 70), font=f_title)
    draw.line([(40, 75), (width - 40, 75)], fill=(10, 80, 70), width=2)

    # ST-Level Table
    draw.text((40, 95), "ST-SEGMENT SHIFT MEASUREMENTS", fill=(10, 80, 70), font=f_sub)
    table_top = 125
    row_h = 28
    draw.rectangle([(40, table_top), (width - 40, table_top + row_h)], fill=(230, 245, 240))
    st_cols = [("Phase", 50), ("Lead II ST (mm)", 250), ("Lead V5 ST (mm)", 450), ("Ambiguity Flag", 650)]
    for name, c_x in st_cols:
        draw.text((c_x, table_top + 6), name, fill=(20, 40, 30), font=f_small)

    y = table_top + row_h
    for s in gt.stages:
        draw.line([(40, y), (width - 40, y)], fill=(220, 230, 225))
        st2 = f"{s['st_level_lead_ii_mm']:+.2f}" if s['st_level_lead_ii_mm'] is not None else "---"
        st5 = f"{s['st_level_lead_v5_mm']:+.2f}" if s['st_level_lead_v5_mm'] is not None else "---"
        flag = s.get("ambiguity_reason") or "Clear"
        draw.text((50, y + 6), s["phase_name"], fill=(30, 30, 30), font=f_small)
        draw.text((250, y + 6), st2, fill=(30, 30, 30), font=f_small)
        draw.text((450, y + 6), st5, fill=(30, 30, 30), font=f_small)
        draw.text((650, y + 6), flag[:22], fill=(180, 40, 40) if s.get("is_ambiguous") else (60, 60, 60), font=f_small)
        y += row_h

    # Recovery Hemodynamics Table
    y += 40
    draw.text((40, y), "POST-EXERCISE RECOVERY RESPONSE", fill=(10, 80, 70), font=f_sub)
    y += 30
    draw.rectangle([(40, y), (width - 40, y + row_h)], fill=(240, 248, 245))
    rec_cols = [("Recovery Interval", 50), ("Heart Rate (bpm)", 250), ("Blood Pressure (mmHg)", 450), ("Notes", 650)]
    for name, c_x in rec_cols:
        draw.text((c_x, y + 6), name, fill=(20, 40, 30), font=f_small)

    y += row_h
    for r in gt.recovery:
        draw.line([(40, y), (width - 40, y)], fill=(220, 230, 225))
        bp_s = f"{r['bp_systolic']}/{r['bp_diastolic']}" if not r['is_missing'] else "---"
        nt = "Recorded" if not r['is_missing'] else "Missing measurement"
        draw.text((50, y + 6), r["recovery_phase"], fill=(30, 30, 30), font=f_small)
        draw.text((250, y + 6), str(r["heart_rate_bpm"]), fill=(30, 30, 30), font=f_small)
        draw.text((450, y + 6), bp_s, fill=(30, 30, 30) if not r['is_missing'] else (180, 40, 40), font=f_small)
        draw.text((650, y + 6), nt, fill=(60, 60, 60), font=f_small)
        y += row_h

    return img


def generate_synthetic_ctmt_fixture(
    vendor: CtmtVendorType = "cardiopulse",
    seed: int = 42,
    patient_id_ref: str = "SYN-CTMT-2026-0042",
    has_ambiguity: bool = False,
    has_missing_recovery_bp: bool = False,
) -> CtmtFixtureOutput:
    """
    Renders multi-vendor synthetic CTMT PDF reports with structured ground-truth data.
    """
    gt = build_synthetic_ctmt_ground_truth(
        vendor=vendor,
        seed=seed,
        patient_id_ref=patient_id_ref,
        has_ambiguity=has_ambiguity,
        has_missing_recovery_bp=has_missing_recovery_bp,
    )

    pdf_buffer = io.BytesIO()

    if vendor == "cardiopulse":
        img = _render_vendor_cardiopulse(gt)
        img.save(pdf_buffer, format="PDF", resolution=150)
        page_count = 1
    elif vendor == "apextread":
        img = _render_vendor_apextread(gt)
        img.save(pdf_buffer, format="PDF", resolution=150)
        page_count = 1
    elif vendor == "velocardio":
        img_p1 = _render_vendor_velocardio_page1(gt)
        img_p2 = _render_vendor_velocardio_page2(gt)
        img_p1.save(pdf_buffer, format="PDF", save_all=True, append_images=[img_p2], resolution=150)
        page_count = 2
    else:
        raise ValueError(f"Unsupported vendor: {vendor}")

    return CtmtFixtureOutput(
        pdf_bytes=pdf_buffer.getvalue(),
        ground_truth=gt,
        page_count=page_count,
        vendor_template=vendor,
    )
