"""End-to-End Stage B ECG Digitization Pipeline Orchestrator."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import numpy as np

from .calibration import determine_calibration
from .grid_detector import deskew_image, detect_grid_and_region, estimate_skew_angle
from .layout_detector import (
    LeadRegion,
    detect_row_bands,
    segment_leads,
    validate_and_infer_layout,
)
from .schema import (
    CalibrationResult,
    CalibrationState,
    DigitizationResult,
    GridDetectionResult,
    LayoutType,
    LeadExtractionStatus,
    LeadWaveform,
)
from .composite import detect_two_strip_regions
from .orientation import detect_and_correct_90deg_orientation
from .source_loader import load_ecg_page
from .validator import load_ground_truth_json, validate_digitization_against_ground_truth
from .waveform_extractor import extract_lead_waveform


_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def sanitize_doc_id(doc_id: str) -> str:
    """Validate and return an opaque internal document ID (e.g. UUID or token)."""
    cleaned = doc_id.strip()
    if not _SAFE_DOC_ID_RE.fullmatch(cleaned):
        raise ValueError("doc_id must be 1-64 alphanumeric, '-' or '_' characters")
    return cleaned


def build_export_base_name(result: DigitizationResult, doc_id: Optional[str] = None) -> str:
    """Build a PHI-free, collision-resistant export base name using opaque ID and 0-based page."""
    if doc_id is not None:
        opaque_id = sanitize_doc_id(doc_id)
    elif result.source_sha256:
        opaque_id = f"doc_{result.source_sha256[:12]}"
    else:
        opaque_id = "doc_unknown"
    return f"{opaque_id}_page_{result.page_index}"


def _digitize_image_region(
    bgr: np.ndarray,
    gray: np.ndarray,
    *,
    dpi: int,
    auto_deskew: bool,
    auto_orient: bool,
    user_speed_mm_s: Optional[float],
    user_gain_mm_mv: Optional[float],
    ground_truth_calibration: Optional[Dict[str, float]],
) -> tuple[LayoutType, Dict[str, Any], GridDetectionResult, CalibrationResult, Dict[str, LeadWaveform], Dict[str, LeadRegion], List[str]]:
    """Run orientation, deskew, grid, layout, calibration, segmentation, and extraction on one image region."""
    warnings: List[str] = []
    if auto_orient:
        orient = detect_and_correct_90deg_orientation(bgr, gray, dpi=dpi)
        bgr, gray = orient.bgr, orient.gray
        if orient.rotation_cw_deg != 0:
            warnings.append(f"Applied {orient.rotation_cw_deg}-degree clockwise orientation correction")
        elif orient.ambiguous:
            warnings.append("Page orientation uncertain; left unrotated")
        rot_cw = orient.rotation_cw_deg
        rot_ambig = orient.ambiguous
        orig_shape = orient.details.get("original_image_shape")
    else:
        rot_cw = 0
        rot_ambig = False
        orig_shape = [int(gray.shape[0]), int(gray.shape[1])]

    skew_deg = 0.0
    if auto_deskew:
        skew_deg = estimate_skew_angle(gray, bgr)
        if abs(skew_deg) >= 0.2:
            bgr, gray = deskew_image(bgr, gray, skew_deg)
            warnings.append(f"Applied automatic deskew correction of {skew_deg:+.2f} degrees")

    grid = detect_grid_and_region(bgr, gray, dpi=dpi)
    grid.details["detected_rotation_cw_deg"] = rot_cw
    grid.details["orientation_ambiguous"] = rot_ambig
    grid.details["original_image_shape"] = orig_shape
    if skew_deg != 0.0:
        grid.details["detected_skew_deg"] = skew_deg

    row_bands = detect_row_bands(gray, grid.bbox, dpi=dpi)
    layout, layout_evidence = validate_and_infer_layout(row_bands, grid, gray, dpi=dpi)
    if layout == LayoutType.UNKNOWN:
        reason = layout_evidence.get("rejection_reason", "Unrecognized or unverified layout")
        warnings.append(f"Layout verification rejected: {reason}")

    calibration = determine_calibration(
        gray=gray,
        grid=grid,
        row_bands=row_bands,
        dpi=dpi,
        user_speed_mm_s=user_speed_mm_s,
        user_gain_mm_mv=user_gain_mm_mv,
        ground_truth_calibration=ground_truth_calibration,
    )
    if not calibration.is_calibrated:
        warnings.append(
            f"Calibration state is {calibration.state.value}: waveforms remain in raw uncalibrated pixel coordinates"
        )

    px_per_mm_for_seg = calibration.px_per_mm or grid.px_per_mm
    regions = segment_leads(
        gray=gray,
        grid=grid,
        row_bands=row_bands,
        layout=layout,
        px_per_mm=px_per_mm_for_seg,
        dpi=dpi,
        layout_evidence=layout_evidence,
    )
    regions_by_name: Dict[str, LeadRegion] = {r.lead_name: r for r in regions}

    leads: Dict[str, LeadWaveform] = {}
    for region in regions:
        horiz_overflow = False
        if calibration.is_calibrated and calibration.px_per_mm and calibration.paper_speed_mm_s:
            expected_w_px = region.expected_duration_s * calibration.paper_speed_mm_s * calibration.px_per_mm
            avail_w_px = float(region.trace_x_end - region.trace_x_start)
            if expected_w_px > avail_w_px * 1.10:
                horiz_overflow = True

        lw = extract_lead_waveform(
            gray=gray,
            region=region,
            calibration=calibration,
            dpi=dpi,
            horizontal_overflow=horiz_overflow,
        )
        leads[region.lead_name] = lw
        if lw.status != LeadExtractionStatus.SUCCESS:
            warnings.append(f"Lead {region.lead_name}: {lw.status.value} ({lw.error_message})")

    return layout, layout_evidence, grid, calibration, leads, regions_by_name, warnings


def digitize_ecg_pdf(
    source: Union[str, Path, bytes],
    page_index: int = 0,
    dpi: int = 150,
    user_speed_mm_s: Optional[float] = None,
    user_gain_mm_mv: Optional[float] = None,
    ground_truth_json_path: Optional[Union[str, Path]] = None,
    ground_truth_data: Optional[Dict[str, Any]] = None,
    ground_truth_calibration: Optional[Dict[str, float]] = None,
    use_noisy_ground_truth: bool = False,
    auto_deskew: bool = True,
    auto_orient: bool = True,
    doc_id: Optional[str] = None,
) -> DigitizationResult:
    """Digitize an ECG PDF page into numerical waveforms and optional validation metrics.

    Strictly non-destructive: source PDF is read-only and never altered.
    Never guesses lead identities on unverified layouts or defaults speed/gain.
    """
    t0 = time.perf_counter()
    warnings: List[str] = []
    errors: List[str] = []

    opaque_doc_id = sanitize_doc_id(doc_id) if doc_id is not None else None
    fallback_label = opaque_doc_id or ("<bytes>" if isinstance(source, (bytes, bytearray)) else "<pdf>")

    try:
        rendered = load_ecg_page(source, page_index=page_index, dpi=dpi)
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        err_kind = type(exc).__name__
        return DigitizationResult(
            source_file=fallback_label,
            source_sha256="",
            page_index=page_index,
            layout=LayoutType.UNKNOWN,
            grid=GridDetectionResult(has_grid=False, grid_style="unknown", bbox=(0, 0, 0, 0)),
            calibration=CalibrationResult(
                state=CalibrationState.FAILED,
                evidence={"error": err_kind},
            ),
            leads={},
            processing_time_s=elapsed,
            errors=[f"Failed to load PDF page: {err_kind}"],
        )

    source_label = opaque_doc_id or f"doc_{rendered.source_sha256[:12]}"
    review_reasons: List[str] = []

    layout, layout_evidence, grid, calibration, leads, regions_by_name, reg_warnings = _digitize_image_region(
        rendered.bgr,
        rendered.gray,
        dpi=dpi,
        auto_deskew=auto_deskew,
        auto_orient=auto_orient,
        user_speed_mm_s=user_speed_mm_s,
        user_gain_mm_mv=user_gain_mm_mv,
        ground_truth_calibration=ground_truth_calibration,
    )
    warnings.extend(reg_warnings)

    # Composite two-strip fallback: only when single-sheet layout is UNKNOWN and auto_orient is enabled
    if layout == LayoutType.UNKNOWN and auto_orient:
        strip_regions = detect_two_strip_regions(rendered.gray)
        if len(strip_regions) == 2:
            strip_records: List[Dict[str, Any]] = []
            verified_strips: List[tuple[int, LayoutType, CalibrationResult, Dict[str, LeadWaveform], Dict[str, LeadRegion]]] = []
            for sr_reg in strip_regions:
                x0, y0, x1, y1 = sr_reg.bbox
                sbgr = rendered.bgr[y0:y1, x0:x1]
                sgray = rendered.gray[y0:y1, x0:x1]
                s_layout, _, s_grid, s_cal, s_leads, s_regs, s_warn = _digitize_image_region(
                    sbgr,
                    sgray,
                    dpi=dpi,
                    auto_deskew=auto_deskew,
                    auto_orient=True,
                    user_speed_mm_s=user_speed_mm_s,
                    user_gain_mm_mv=user_gain_mm_mv,
                    ground_truth_calibration=ground_truth_calibration,
                )
                strip_records.append(
                    {
                        "strip_index": sr_reg.strip_index,
                        "original_page_bbox": [x0, y0, x1, y1],
                        "detected_rotation_cw_deg": s_grid.details.get("detected_rotation_cw_deg", 0),
                        "orientation_ambiguous": bool(s_grid.details.get("orientation_ambiguous", False)),
                        "layout": s_layout.value,
                        "calibration_state": s_cal.state.value,
                        "paper_speed_mm_s": s_cal.paper_speed_mm_s,
                        "voltage_gain_mm_mv": s_cal.voltage_gain_mm_mv,
                        "lead_names": list(s_leads.keys()),
                    }
                )
                if s_layout != LayoutType.UNKNOWN and s_leads:
                    verified_strips.append((sr_reg.strip_index, s_layout, s_cal, s_leads, s_regs))

            if verified_strips:
                layout = LayoutType.COMPOSITE_2STRIP
                grid.details["composite_strips"] = strip_records
                merged_leads: Dict[str, LeadWaveform] = {}
                merged_regs: Dict[str, LeadRegion] = {}
                dup_leads: List[str] = []
                first_cal = verified_strips[0][2]
                cal_conflict = False

                for _, _, s_cal, s_leads, s_regs in verified_strips:
                    if (
                        s_cal.is_calibrated != first_cal.is_calibrated
                        or s_cal.paper_speed_mm_s != first_cal.paper_speed_mm_s
                        or s_cal.voltage_gain_mm_mv != first_cal.voltage_gain_mm_mv
                    ):
                        cal_conflict = True
                    for lname, lw in s_leads.items():
                        if lname in merged_leads:
                            if lname not in dup_leads:
                                dup_leads.append(lname)
                        else:
                            merged_leads[lname] = lw
                            if lname in s_regs:
                                merged_regs[lname] = s_regs[lname]

                leads = merged_leads
                regions_by_name = merged_regs
                calibration = first_cal
                if dup_leads:
                    review_reasons.append("composite_duplicate_lead_labels")
                    warnings.append(
                        f"Composite strips share duplicate lead labels ({', '.join(dup_leads)}); "
                        "second-strip duplicates were not overwritten and require manual review"
                    )
                if cal_conflict:
                    review_reasons.append("composite_conflicting_calibration")
                    warnings.append(
                        "Composite strips have differing calibration evidence; review per-strip calibration"
                    )
                if len(verified_strips) < len(strip_regions):
                    review_reasons.append("composite_partial_extraction")
                    warnings.append("One composite strip region could not be verified and requires review")

    if not leads:
        errors.append("No verified leads could be segmented or extracted from page")
        if "no_verified_leads" not in review_reasons:
            review_reasons.append("no_verified_leads")

    # 6. Optional ground-truth validation
    gt_obj = ground_truth_data
    if gt_obj is None and ground_truth_json_path is not None:
        gt_obj = load_ground_truth_json(ground_truth_json_path)

    validation = None
    if gt_obj is not None and leads:
        validation = validate_digitization_against_ground_truth(
            leads=leads,
            regions_by_name=regions_by_name,
            gt_data=gt_obj,
            use_noisy_ground_truth=use_noisy_ground_truth,
        )

    elapsed = time.perf_counter() - t0
    return DigitizationResult(
        source_file=source_label,
        source_sha256=rendered.source_sha256,
        page_index=page_index,
        layout=layout,
        grid=grid,
        calibration=calibration,
        leads=leads,
        validation=validation,
        layout_evidence=layout_evidence,
        processing_time_s=elapsed,
        warnings=warnings,
        errors=errors,
        review_reasons=review_reasons,
    )


def save_digitization_outputs(
    result: DigitizationResult,
    output_dir: Union[str, Path],
    base_name: Optional[str] = None,
    *,
    overwrite: bool = False,
) -> Dict[str, str]:
    """Serialize DigitizationResult to a structured JSON report and NumPy .npz archive."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    resolved_base = base_name if base_name is not None else build_export_base_name(result)
    json_path = out / f"{resolved_base}_report.json"
    npz_path = out / f"{resolved_base}_waveforms.npz"

    if not overwrite and (json_path.exists() or npz_path.exists()):
        raise FileExistsError(
            f"Refusing to overwrite existing export for '{resolved_base}' (pass overwrite=True to replace)"
        )

    report_dict = result.to_dict()
    for lead_dict in report_dict.get("leads", {}).values():
        lead_dict.pop("time_seconds", None)
        lead_dict.pop("voltage_mv", None)
        lead_dict.pop("raw_x_pixels", None)
        lead_dict.pop("raw_y_pixels", None)

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_dict, f, indent=2)

    npz_payload: Dict[str, np.ndarray] = {}
    for lead_name, lw in result.leads.items():
        if lw.is_calibrated and lw.voltage_mv is not None and lw.time_seconds is not None:
            npz_payload[f"{lead_name}_time_s"] = np.asarray(lw.time_seconds, dtype=np.float32)
            npz_payload[f"{lead_name}_voltage_mv"] = np.asarray(lw.voltage_mv, dtype=np.float32)
        else:
            npz_payload[f"{lead_name}_raw_x_px"] = np.asarray(lw.raw_x_pixels, dtype=np.int32)
            npz_payload[f"{lead_name}_raw_y_px"] = np.asarray(lw.raw_y_pixels, dtype=np.float32)

    np.savez_compressed(npz_path, **npz_payload)

    return {
        "report_json": str(json_path),
        "waveforms_npz": str(npz_path),
    }
