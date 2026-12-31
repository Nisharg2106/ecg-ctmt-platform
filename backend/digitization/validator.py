"""Ground-Truth Validation and Benchmarking Engine for Stage B ECG Digitization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

from .layout_detector import LeadRegion
from .schema import LeadExtractionStatus, LeadValidationMetrics, LeadWaveform

PEARSON_R_MIN = 0.95
MAE_MV_MAX = 0.05
TIME_ERROR_S_MAX = 0.02


def load_ground_truth_json(path: Union[str, Path]) -> Dict[str, Any]:
    """Load a Stage A ground-truth JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _estimate_time_offset_and_align(
    t_ext: np.ndarray,
    v_ext: np.ndarray,
    t_gt_rel: np.ndarray,
    v_gt: np.ndarray,
    max_shift_s: float = 0.05,
) -> Tuple[float, np.ndarray]:
    """Estimate horizontal time alignment offset between extracted and ground-truth signals."""
    v_interp = np.interp(t_gt_rel, t_ext, v_ext)
    if len(t_ext) < 5 or len(v_gt) < 5 or np.std(v_gt) < 1e-8 or np.std(v_interp) < 1e-8:
        return 0.0, v_interp

    dt = float(t_gt_rel[1] - t_gt_rel[0]) if len(t_gt_rel) > 1 else 0.002
    max_lag = int(round(max_shift_s / dt))
    n = len(v_gt)
    if max_lag * 2 >= n:
        return 0.0, v_interp

    best_corr = -2.0
    best_lag = 0

    for lag in range(-max_lag, max_lag + 1):
        # lag > 0 corresponds to evaluating v_interp at t_gt_rel + lag * dt
        if lag > 0:
            a = v_interp[lag:]
            b = v_gt[:-lag]
        elif lag < 0:
            a = v_interp[:lag]
            b = v_gt[-lag:]
        else:
            a = v_interp
            b = v_gt

        a_c = a - np.mean(a)
        b_c = b - np.mean(b)
        denom = float(np.sqrt(np.sum(a_c * a_c) * np.sum(b_c * b_c)))
        if denom < 1e-12:
            continue
        corr = float(np.sum(a_c * b_c) / denom)
        if corr > best_corr:
            best_corr = corr
            best_lag = lag

    return float(best_lag * dt), v_interp


def validate_lead_against_ground_truth(
    lead_waveform: LeadWaveform,
    region: Optional[LeadRegion],
    gt_signal: np.ndarray,
    fs_gt: float,
    expected_start_s: float,
    expected_duration_s: float,
) -> LeadValidationMetrics:
    """Compare an extracted LeadWaveform against its Stage A ground-truth segment."""
    start_idx = int(round(expected_start_s * fs_gt))
    num_gt = int(round(expected_duration_s * fs_gt))
    end_idx = min(len(gt_signal), start_idx + num_gt)
    gt_seg = np.asarray(gt_signal[start_idx:end_idx], dtype=np.float64)
    n_gt = len(gt_seg)

    if not lead_waveform.is_calibrated or lead_waveform.time_seconds is None or lead_waveform.voltage_mv is None:
        return LeadValidationMetrics(
            lead_name=lead_waveform.lead_name,
            pearson_r=None,
            mae_mv=None,
            rmse_mv=None,
            amplitude_error_mv=None,
            time_offset_s=None,
            sample_count_diff=abs(lead_waveform.sample_count - n_gt),
            meets_criteria=False,
            acceptance_status="UNCALIBRATED",
            details={"reason": "Waveform is uncalibrated; cannot compare in mV/s"},
        )

    t_arr = np.asarray(lead_waveform.time_seconds, dtype=np.float64)
    v_arr = np.asarray(lead_waveform.voltage_mv, dtype=np.float64)
    valid_mask = ~np.isnan(v_arr) & ~np.isnan(t_arr)

    if int(np.sum(valid_mask)) < 10 or n_gt < 10:
        return LeadValidationMetrics(
            lead_name=lead_waveform.lead_name,
            pearson_r=None,
            mae_mv=None,
            rmse_mv=None,
            amplitude_error_mv=None,
            time_offset_s=None,
            sample_count_diff=abs(lead_waveform.sample_count - n_gt),
            meets_criteria=False,
            acceptance_status="FAILED",
            details={"reason": "Insufficient valid extracted samples"},
        )

    t_valid = t_arr[valid_mask]
    v_valid = v_arr[valid_mask]

    # Ground-truth relative time axis [0, expected_duration_s)
    t_gt_rel = np.arange(n_gt, dtype=np.float64) / float(fs_gt)

    # Interpolate extracted signal onto ground-truth time grid (zero-shift comparison)
    time_offset_s, v_interp_zero = _estimate_time_offset_and_align(t_valid, v_valid, t_gt_rel, gt_seg)

    # Trim comparison to overlap window supported by extracted trace duration
    t_max_overlap = min(float(t_valid[-1]), float(t_gt_rel[-1]))
    overlap_mask = (t_gt_rel >= float(t_valid[0])) & (t_gt_rel <= t_max_overlap)
    if int(np.sum(overlap_mask)) < 10:
        overlap_mask = np.ones(n_gt, dtype=bool)

    gt_eval = gt_seg[overlap_mask]
    ext_eval = v_interp_zero[overlap_mask]

    mae_zero = float(np.mean(np.abs(ext_eval - gt_eval)))
    rmse_zero = float(np.sqrt(np.mean((ext_eval - gt_eval) ** 2)))

    # Also evaluate at optimal time-shifted alignment (diagnostic separation of timing vs shape)
    v_interp_shifted = np.interp(t_gt_rel[overlap_mask] + time_offset_s, t_valid, v_valid)
    mae_aligned = float(np.mean(np.abs(v_interp_shifted - gt_eval)))

    amp_gt = float(np.ptp(gt_eval))
    amp_ext = float(np.ptp(ext_eval))
    amp_err = float(abs(amp_ext - amp_gt))

    gt_std = float(np.std(gt_eval))
    ext_std = float(np.std(ext_eval))
    pearson_r_aligned: Optional[float] = None

    if gt_std < 1e-7:
        # Ground truth is flatline (e.g., intentionally missing lead)
        pearson_r: Optional[float] = None
        meets = (
            lead_waveform.status == LeadExtractionStatus.MISSING_LEAD
            and mae_zero <= MAE_MV_MAX
        )
        acceptance_status = "MISSING_LEAD_VERIFIED" if meets else "FAILED"
    elif ext_std < 1e-7:
        pearson_r = 0.0
        meets = False
        acceptance_status = "FAILED"
    else:
        pearson_r = float(np.corrcoef(ext_eval, gt_eval)[0, 1])
        if float(np.std(v_interp_shifted)) >= 1e-7:
            pearson_r_aligned = float(np.corrcoef(v_interp_shifted, gt_eval)[0, 1])

        # Strict per-lead engineering acceptance: requires SUCCESS extraction status,
        # zero-lag Pearson r >= 0.95, MAE <= 0.05 mV, and |time_offset| <= 0.02 s.
        metrics_ok = (
            pearson_r >= PEARSON_R_MIN
            and mae_zero <= MAE_MV_MAX
            and abs(time_offset_s) <= TIME_ERROR_S_MAX
        )
        meets = (lead_waveform.status == LeadExtractionStatus.SUCCESS) and metrics_ok

        if meets:
            acceptance_status = "PASSED"
        elif lead_waveform.status == LeadExtractionStatus.OVERLAP_OR_CLIPPED:
            acceptance_status = "OVERLAP_OR_CLIPPED"
        elif lead_waveform.status != LeadExtractionStatus.SUCCESS:
            acceptance_status = lead_waveform.status.value
        elif mae_zero <= MAE_MV_MAX and abs(time_offset_s) <= TIME_ERROR_S_MAX and pearson_r < PEARSON_R_MIN:
            acceptance_status = "BELOW_CORRELATION_THRESHOLD"
        else:
            acceptance_status = "FAILED"

    return LeadValidationMetrics(
        lead_name=lead_waveform.lead_name,
        pearson_r=pearson_r,
        mae_mv=mae_zero,
        rmse_mv=rmse_zero,
        amplitude_error_mv=amp_err,
        time_offset_s=time_offset_s,
        sample_count_diff=abs(int(len(v_valid)) - n_gt),
        meets_criteria=bool(meets),
        acceptance_status=acceptance_status,
        details={
            "pearson_r_aligned": pearson_r_aligned,
            "mae_aligned_mv": mae_aligned,
            "gt_std_mv": gt_std,
            "extracted_duration_s": float(t_valid[-1] - t_valid[0]),
            "expected_duration_s": float(expected_duration_s),
            "gt_samples": n_gt,
            "extracted_raw_samples": len(v_valid),
        },
    )


def validate_digitization_against_ground_truth(
    leads: Dict[str, LeadWaveform],
    regions_by_name: Dict[str, LeadRegion],
    gt_data: Dict[str, Any],
    use_noisy_ground_truth: bool = False,
) -> Dict[str, LeadValidationMetrics]:
    """Validate all extracted leads against Stage A ground-truth dictionary."""
    fs_gt = float(gt_data["sample_rate_hz"])
    signal_key = "noisy_signals" if (use_noisy_ground_truth and gt_data.get("noisy_signals")) else "clean_signals"
    signals_map = gt_data[signal_key]

    metrics: Dict[str, LeadValidationMetrics] = {}
    for lead_name, lw in leads.items():
        gt_key = "II" if lead_name == "II_rhythm" else lead_name
        if gt_key not in signals_map:
            continue

        reg = regions_by_name.get(lead_name)
        exp_start = reg.expected_start_s if reg is not None else 0.0
        exp_dur = reg.expected_duration_s if reg is not None else float(gt_data.get("duration_s", 10.0))

        metrics[lead_name] = validate_lead_against_ground_truth(
            lead_waveform=lw,
            region=reg,
            gt_signal=np.asarray(signals_map[gt_key], dtype=np.float64),
            fs_gt=fs_gt,
            expected_start_s=exp_start,
            expected_duration_s=exp_dur,
        )

    return metrics
