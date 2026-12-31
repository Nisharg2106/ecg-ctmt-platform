"""
Synthetic 12-Lead ECG Report & Ground-Truth PDF Generator.

Produces standard clinical ECG reports on calibrated millimeter grids with known
underlying numerical waveforms. Supports multiple layouts, paper speeds, gains,
grid styles, calibration pulses, and image degradation scenarios.

All generated reports are strictly synthetic and watermarked:
"SYNTHETIC — NOT REAL PATIENT DATA"
"""
from __future__ import annotations

import io
import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from tests.fixtures.phase11.ecg_signal_math import (
    CalibrationPulseConfig,
    EcgGroundTruth,
    LEAD_NAMES_12,
    LIMB_LEADS,
    NoiseConfig,
    PRECORDIAL_LEADS,
    generate_12lead_ecg,
)

EcgLayoutType = Literal["3x4_rhythm", "6x2", "12x1"]
GridStyleType = Literal["pink", "green", "gray", "plain"]


@dataclass
class EcgRenderConfig:
    layout: EcgLayoutType = "3x4_rhythm"
    paper_speed_mm_s: float = 25.0       # 25 mm/s or 50 mm/s
    voltage_gain_mm_mv: float = 10.0     # 5 mm/mV, 10 mm/mV, 20 mm/mV
    grid_style: GridStyleType = "pink"
    dpi: int = 150                       # 100, 150, 200, 300
    page_width_in: float = 11.0          # Landscape Letter standard
    page_height_in: float = 8.5
    include_calibration_pulse: bool = True
    calibration_amplitude_mv: float = 1.0
    rotation_deg: float = 0.0            # 0, 90, 180, 270, or slight tilt
    low_quality_blur_radius: float = 0.0 # >0 triggers Gaussian blur
    contrast_factor: float = 1.0         # <1.0 fades ink
    lead_line_width_px: int = 2
    rhythm_lead: str = "II"
    patient_id_ref: str = "SYN-ECG-2026-0042"
    patient_age: int = 54
    patient_gender: str = "Unspecified"
    institution_name: str = "FICTIONAL CARDIOVASCULAR RESEARCH LAB"


@dataclass
class RenderedFixtureOutput:
    pdf_bytes: bytes
    ground_truth: EcgGroundTruth
    render_config: EcgRenderConfig
    manifest: dict[str, Any]

    def save_to_directory(self, output_dir: str | Path, base_name: str) -> dict[str, str]:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        pdf_path = out_path / f"{base_name}.pdf"
        json_path = out_path / f"{base_name}_ground_truth.json"
        npz_path = out_path / f"{base_name}_ground_truth.npz"
        manifest_path = out_path / f"{base_name}_manifest.json"

        pdf_path.write_bytes(self.pdf_bytes)
        self.ground_truth.save_json(str(json_path))
        self.ground_truth.save_npz(str(npz_path))
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=2)

        return {
            "pdf": str(pdf_path),
            "ground_truth_json": str(json_path),
            "ground_truth_npz": str(npz_path),
            "manifest_json": str(manifest_path),
        }


# Color palettes for paper grid styles
GRID_COLORS: dict[GridStyleType, dict[str, tuple[int, int, int]]] = {
    "pink": {
        "minor": (254, 215, 215),      # Light pink/red 1mm lines
        "major": (252, 165, 165),      # Bold pink/red 5mm lines
        "background": (255, 255, 255),
    },
    "green": {
        "minor": (209, 250, 229),      # Light green
        "major": (110, 231, 183),      # Darker green
        "background": (255, 255, 255),
    },
    "gray": {
        "minor": (235, 238, 242),      # Light gray
        "major": (203, 213, 225),      # Medium gray
        "background": (255, 255, 255),
    },
    "plain": {
        "minor": (255, 255, 255),
        "major": (255, 255, 255),
        "background": (255, 255, 255),
    },
}


def _get_font(size: int) -> ImageFont.ImageFont:
    candidate_fonts = [
        "arial.ttf",
        "DejaVuSans.ttf",
        "LiberationSans-Regular.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for font_path in candidate_fonts:
        try:
            return ImageFont.truetype(font_path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def render_ecg_page(
    ground_truth: EcgGroundTruth,
    cfg: EcgRenderConfig,
    use_noisy_signal: bool = False,
) -> Image.Image:
    """
    Renders an ECG ground-truth object into a PIL Image on a millimeter grid.
    """
    dpi = cfg.dpi
    px_per_mm = dpi / 25.4
    width_px = int(round(cfg.page_width_in * dpi))
    height_px = int(round(cfg.page_height_in * dpi))

    colors = GRID_COLORS.get(cfg.grid_style, GRID_COLORS["pink"])
    img = Image.new("RGB", (width_px, height_px), colors["background"])
    draw = ImageDraw.Draw(img)

    # 1. Header Banner & Safety Watermark
    font_title = _get_font(int(round(14 * (dpi / 100))))
    font_meta = _get_font(int(round(9 * (dpi / 100))))
    font_watermark = _get_font(int(round(12 * (dpi / 100))))
    font_lead = _get_font(int(round(10 * (dpi / 100))))

    # Safety disclaimer
    draw.text((20, 10), "SYNTHETIC — NOT REAL PATIENT DATA", fill=(200, 30, 30), font=font_watermark)
    draw.text((width_px - 340, 10), f"REF: {cfg.patient_id_ref}", fill=(80, 80, 80), font=font_meta)

    # Facility & technical parameters
    header_text = (
        f"{cfg.institution_name} | Age: {cfg.patient_age} | Sex: {cfg.patient_gender} | "
        f"HR: {int(round(ground_truth.heart_rate_bpm))} BPM"
    )
    draw.text((20, 32), header_text, fill=(30, 30, 30), font=font_title)

    tech_specs = (
        f"Speed: {cfg.paper_speed_mm_s:g} mm/s | Gain: {cfg.voltage_gain_mm_mv:g} mm/mV | "
        f"Layout: {cfg.layout} | Grid: {cfg.grid_style} | FS: {ground_truth.sample_rate_hz} Hz"
    )
    draw.text((20, 58), tech_specs, fill=(60, 60, 60), font=font_meta)

    # 2. Grid Geometry
    grid_top = int(round(80 * (dpi / 100)))
    grid_left = int(round(20 * (dpi / 100)))
    grid_right = width_px - int(round(20 * (dpi / 100)))
    grid_bottom = height_px - int(round(30 * (dpi / 100)))

    # Minor 1mm grid
    if cfg.grid_style != "plain":
        y = grid_top
        step_1mm = px_per_mm
        while y <= grid_bottom:
            draw.line([(grid_left, int(y)), (grid_right, int(y))], fill=colors["minor"], width=1)
            y += step_1mm

        x = grid_left
        while x <= grid_right:
            draw.line([(int(x), grid_top), (int(x), grid_bottom)], fill=colors["minor"], width=1)
            x += step_1mm

        # Major 5mm grid
        step_5mm = 5.0 * px_per_mm
        y = grid_top
        while y <= grid_bottom:
            draw.line([(grid_left, int(y)), (grid_right, int(y))], fill=colors["major"], width=1)
            y += step_5mm

        x = grid_left
        while x <= grid_right:
            draw.line([(int(x), grid_top), (int(x), grid_bottom)], fill=colors["major"], width=1)
            x += step_5mm

    # 3. Waveform Signal Selection
    signals_source = ground_truth.noisy_signals if (use_noisy_signal and ground_truth.noisy_signals) else ground_truth.clean_signals
    fs = ground_truth.sample_rate_hz

    # Calibration pulse geometry
    cal_pulse_duration_s = ground_truth.calibration_pulse["duration_s"]
    cal_pulse_amp_mv = cfg.calibration_amplitude_mv
    cal_pulse_samples = int(round(cal_pulse_duration_s * fs))

    # Helper function to convert (t_relative_s, voltage_mv) to pixel (x, y)
    def to_pixel(t_rel_s: float, v_mv: float, origin_x: float, baseline_y: float) -> tuple[float, float]:
        x = origin_x + (t_rel_s * cfg.paper_speed_mm_s * px_per_mm)
        # ECG convention: positive voltage goes UPWARD (lower y pixel)
        y = baseline_y - (v_mv * cfg.voltage_gain_mm_mv * px_per_mm)
        return x, y

    def draw_trace(
        lead_name: str,
        start_time_s: float,
        duration_s: float,
        origin_x: float,
        baseline_y: float,
        draw_cal: bool = True,
    ) -> None:
        draw.text((int(origin_x), int(baseline_y - 25 * (dpi / 100))), lead_name, fill=(0, 0, 0), font=font_lead)

        if cfg.layout == "12x1":
            # Keep 12x1 calibration pulse and trace ink clear of the printed lead label
            curr_x = origin_x + int(round(34 * (dpi / 100)))
        else:
            curr_x = origin_x
        # 1 mV Calibration pulse: flat -> step up -> flat top -> step down -> flat
        if draw_cal and cfg.include_calibration_pulse:
            cal_w_mm = cal_pulse_duration_s * cfg.paper_speed_mm_s
            cal_w_px = cal_w_mm * px_per_mm
            cal_h_px = cal_pulse_amp_mv * cfg.voltage_gain_mm_mv * px_per_mm

            p0 = (curr_x, baseline_y)
            p1 = (curr_x + 2, baseline_y)
            p2 = (curr_x + 2, baseline_y - cal_h_px)
            p3 = (curr_x + cal_w_px - 2, baseline_y - cal_h_px)
            p4 = (curr_x + cal_w_px - 2, baseline_y)
            p5 = (curr_x + cal_w_px + 4, baseline_y)

            draw.line([p0, p1, p2, p3, p4, p5], fill=(0, 0, 0), width=cfg.lead_line_width_px)
            curr_x += cal_w_px + 6

        # Lead signal segment
        sig_data = signals_source[lead_name]
        start_sample = int(round(start_time_s * fs))
        num_samples = int(round(duration_s * fs))
        segment = sig_data[start_sample : start_sample + num_samples]

        points: list[tuple[float, float]] = []
        for i, val in enumerate(segment):
            t_s = i / fs
            px, py = to_pixel(t_s, val, curr_x, baseline_y)
            points.append((px, py))

        if len(points) > 1:
            draw.line(points, fill=(10, 10, 10), width=cfg.lead_line_width_px)

    # 4. Layout Rendering Execution
    grid_usable_height = grid_bottom - grid_top

    if cfg.layout == "3x4_rhythm":
        # 4 rows: Row 1-3 for 3x4 leads, Row 4 for continuous rhythm strip
        row_height = grid_usable_height / 4.0
        col_width = (grid_right - grid_left) / 4.0

        grid_matrix = [
            [("I", 0.0), ("aVR", 2.5), ("V1", 5.0), ("V4", 7.5)],
            [("II", 0.0), ("aVL", 2.5), ("V2", 5.0), ("V5", 7.5)],
            [("III", 0.0), ("aVF", 2.5), ("V3", 5.0), ("V6", 7.5)],
        ]
        duration_per_lead = 2.5

        for r_idx, row in enumerate(grid_matrix):
            b_y = grid_top + (r_idx + 0.6) * row_height
            for c_idx, (lead, t_start) in enumerate(row):
                orig_x = grid_left + c_idx * col_width
                draw_trace(lead, t_start, duration_per_lead, orig_x, b_y, draw_cal=(c_idx == 0))

        # Row 4: Continuous Rhythm strip (Lead II default, 10.0 s)
        rhythm_y = grid_top + 3.6 * row_height
        draw_trace(cfg.rhythm_lead, 0.0, 10.0, grid_left, rhythm_y, draw_cal=True)

    elif cfg.layout == "6x2":
        # 6 rows, 2 columns (5.0s per lead)
        row_height = grid_usable_height / 6.0
        col_width = (grid_right - grid_left) / 2.0
        left_leads = ["I", "II", "III", "aVR", "aVL", "aVF"]
        right_leads = ["V1", "V2", "V3", "V4", "V5", "V6"]

        for r_idx in range(6):
            b_y = grid_top + (r_idx + 0.6) * row_height
            draw_trace(left_leads[r_idx], 0.0, 5.0, grid_left, b_y, draw_cal=True)
            draw_trace(right_leads[r_idx], 5.0, 5.0, grid_left + col_width, b_y, draw_cal=True)

    elif cfg.layout == "12x1":
        # 12 rows, single column (10.0s per lead)
        row_height = grid_usable_height / 12.0
        for r_idx, lead in enumerate(LEAD_NAMES_12):
            b_y = grid_top + (r_idx + 0.6) * row_height
            draw_trace(lead, 0.0, 10.0, grid_left, b_y, draw_cal=True)

    # 5. Image Degradations & Perturbations
    if cfg.low_quality_blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(cfg.low_quality_blur_radius))

    if cfg.rotation_deg != 0.0:
        # Rotate and expand to avoid clipping
        img = img.rotate(cfg.rotation_deg, resample=Image.BICUBIC, expand=True, fillcolor=colors["background"])

    return img


def generate_synthetic_ecg_fixture(
    render_config: EcgRenderConfig | None = None,
    noise_config: NoiseConfig | None = None,
    calibration_config: CalibrationPulseConfig | None = None,
    missing_leads: list[str] | tuple[str, ...] | None = None,
    seed: int = 42,
    use_noisy_signal_for_rendering: bool = False,
) -> RenderedFixtureOutput:
    """
    Generates a full synthetic ECG report package:
    - Numerical ground truth (clean signal, separate noise, separate calibration pulse)
    - High-resolution rendered PDF
    - Manifest and technical metadata
    """
    if render_config is None:
        render_config = EcgRenderConfig()
    if calibration_config is None:
        calibration_config = CalibrationPulseConfig(amplitude_mv=render_config.calibration_amplitude_mv)

    # 1. Generate numerical ground truth independently
    ground_truth = generate_12lead_ecg(
        duration_s=10.0,
        sample_rate_hz=500,
        heart_rate_bpm=72.0,
        noise_config=noise_config,
        calibration_config=calibration_config,
        missing_leads=missing_leads,
        seed=seed,
    )

    # 2. Render image on millimeter grid
    img = render_ecg_page(ground_truth, render_config, use_noisy_signal=use_noisy_signal_for_rendering)

    # 3. Compile to PDF format in memory
    pdf_buffer = io.BytesIO()
    img.save(pdf_buffer, format="PDF", resolution=render_config.dpi)
    pdf_bytes = pdf_buffer.getvalue()

    # 4. Compile fixture manifest
    manifest = {
        "fixture_type": "synthetic_12lead_ecg",
        "is_synthetic": True,
        "disclaimer": "SYNTHETIC — NOT REAL PATIENT DATA",
        "render_config": asdict(render_config),
        "ground_truth_meta": {
            "duration_s": ground_truth.duration_s,
            "sample_rate_hz": ground_truth.sample_rate_hz,
            "heart_rate_bpm": ground_truth.heart_rate_bpm,
            "lead_count": len(ground_truth.lead_names),
            "lead_names": ground_truth.lead_names,
            "missing_leads": list(missing_leads) if missing_leads else [],
            "math_validation": ground_truth.math_validation,
            "calibration_pulse": ground_truth.calibration_pulse,
            "has_noise": ground_truth.noisy_signals is not None,
        },
        "seed": seed,
    }

    return RenderedFixtureOutput(
        pdf_bytes=pdf_bytes,
        ground_truth=ground_truth,
        render_config=render_config,
        manifest=manifest,
    )
