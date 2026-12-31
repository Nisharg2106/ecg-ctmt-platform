"""Offline-checkpoint ECG-only research inference service (separate from clinical predictions)."""
from __future__ import annotations

import io
import json
import pathlib
import uuid
from functools import lru_cache
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.stage_d_extractions import StageBEcgExtraction, StageBEcgLead
from app.services.storage_service import get_object

ASSETS_DIR = pathlib.Path(__file__).resolve().parent.parent / "assets" / "ptbxl_research"
CKPT_PATH = ASSETS_DIR / "ptbxl_ecg_only_logreg_checkpoint.json"
DEMO_PATH = ASSETS_DIR / "demo_records.json"

LEADS_12 = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"]
PER_LEAD_STATS = ["mean_abs_mv", "std_mv", "ptp_mv", "q95_abs_mv", "mean_abs_diff_mv"]
EXPECTED_FEATURES = [f"{ld}_{st}" for ld in LEADS_12 for st in PER_LEAD_STATS] + [
    "II_zero_cross_rate",
    "II_asym_proxy",
]
RESEARCH_LABEL = "ECG-only research output"


@lru_cache(maxsize=1)
def load_ptbxl_checkpoint() -> dict[str, Any]:
    ckpt = json.loads(CKPT_PATH.read_text(encoding="utf-8"))
    if ckpt.get("feature_names") != EXPECTED_FEATURES:
        raise ValueError("PTB-XL checkpoint feature order mismatch")
    if float(ckpt.get("threshold", -1)) != 0.56:
        raise ValueError("PTB-XL checkpoint threshold must remain frozen at 0.56")
    return ckpt


@lru_cache(maxsize=1)
def load_demo_records() -> dict[str, Any]:
    return json.loads(DEMO_PATH.read_text(encoding="utf-8"))


def extract_waveform_features(mv: np.ndarray) -> np.ndarray:
    """Extract the exact 62-feature vector in the frozen PTB-XL checkpoint order."""
    if mv.ndim != 2 or mv.shape[1] != 12 or mv.shape[0] < 10:
        raise ValueError(f"Expected (N>=10, 12) waveform matrix, got {mv.shape}")
    centered = mv - np.median(mv, axis=0, keepdims=True)
    abs_c = np.abs(centered)
    mean_abs = abs_c.mean(axis=0)
    std_v = centered.std(axis=0)
    ptp_v = centered.max(axis=0) - centered.min(axis=0)
    q95_v = np.percentile(abs_c, 95, axis=0)
    madiff_v = np.abs(np.diff(centered, axis=0)).mean(axis=0)
    per_lead = np.stack([mean_abs, std_v, ptp_v, q95_v, madiff_v], axis=1).ravel()

    ii = centered[:, 1]
    zcr = float(np.mean((ii[:-1] * ii[1:]) < 0))
    asym = float((ii.mean() - np.median(ii)) / (ii.std() + 1e-6))
    return np.concatenate([per_lead, np.array([zcr, asym], dtype=np.float64)])


def score_ptbxl_waveform(mv_100hz: np.ndarray, ckpt: dict[str, Any] | None = None) -> float:
    model = ckpt or load_ptbxl_checkpoint()
    feats = extract_waveform_features(mv_100hz)
    mean = np.asarray(model["scaler_mean"], dtype=np.float64)
    scale = np.asarray(model["scaler_scale"], dtype=np.float64)
    w = np.asarray(model["coef"], dtype=np.float64)
    b = float(model["intercept"])
    xs = (feats - mean) / scale
    z = float(xs @ w + b)
    return float(1.0 / (1.0 + np.exp(-np.clip(z, -30.0, 30.0))))


def list_demo_records() -> list[dict[str, Any]]:
    doc = load_demo_records()
    return [
        {
            "record_id": r["record_id"],
            "ecg_id": r["ecg_id"],
            "diag_superclasses": r["diag_superclasses"],
            "sample_rate_hz": r["sample_rate_hz"],
        }
        for r in doc["records"]
    ]


def run_demo_record_inference(record_id: str) -> dict[str, Any]:
    doc = load_demo_records()
    match = next((r for r in doc["records"] if r["record_id"] == record_id), None)
    if match is None:
        raise KeyError(f"Unknown demo record: {record_id}")

    ckpt = load_ptbxl_checkpoint()
    thr = float(ckpt["threshold"])
    mv_100hz = np.asarray(match["signals_mv"], dtype=np.float64)
    score = score_ptbxl_waveform(mv_100hz, ckpt)

    return {
        "label": RESEARCH_LABEL,
        "record_id": record_id,
        "input_source": "PTB-XL v1.0.3 100 Hz digital waveform (public demo)",
        "scored": True,
        "score": round(score, 4),
        "raw_score": score,
        "threshold": thr,
        "threshold_status": "above" if score >= thr else "below",
        "withholding_reasons": [],
        "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
    }


def evaluate_stageb_and_score(
    calibration_state: str,
    leads_by_name: dict[str, StageBEcgLead],
    load_npz_fn=get_object,
    min_duration_s: float = 9.5,
    min_coverage: float = 0.90,
) -> tuple[bool, float | None, list[str]]:
    """Verify all 12 calibrated, verified leads meet duration & coverage checks before scoring."""
    reasons: list[str] = []
    if calibration_state != "DETECTED":
        reasons.append(f"calibration_not_detected:{calibration_state}")

    lead_arrays: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for ld_name in LEADS_12:
        lead = leads_by_name.get(ld_name)
        if lead is None:
            reasons.append(f"lead_missing:{ld_name}")
            continue
        if lead.status != "SUCCESS":
            reasons.append(f"lead_not_success:{ld_name}:{lead.status}")
            continue
        if not lead.is_calibrated:
            reasons.append(f"lead_uncalibrated:{ld_name}")
            continue
        dur = float(lead.duration_s or 0.0)
        if dur < min_duration_s:
            reasons.append(f"duration_lt_10s:{ld_name}:{dur:.2f}s")
            continue
        if not lead.waveforms_npz_uri:
            reasons.append(f"waveform_uri_missing:{ld_name}")
            continue

        bucket, _, key = lead.waveforms_npz_uri.removeprefix("s3://").partition("/")
        npz_bytes = load_npz_fn(bucket, key)
        with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as npz:
            t_key = f"{ld_name}_time_s"
            v_key = f"{ld_name}_voltage_mv"
            if t_key not in npz or v_key not in npz:
                reasons.append(f"waveform_arrays_missing:{ld_name}")
                continue
            xt = np.asarray(npz[t_key], dtype=np.float64)
            yv = np.asarray(npz[v_key], dtype=np.float64)

        cov = float(np.sum(np.isfinite(yv))) / max(1, len(yv))
        if cov < min_coverage:
            reasons.append(f"low_coverage:{ld_name}:{cov:.3f}")
            continue
        lead_arrays[ld_name] = (xt, yv)

    if reasons or len(lead_arrays) != 12:
        return False, None, reasons

    t_grid = np.arange(1000, dtype=np.float64) / 100.0
    cols = []
    for ld_name in LEADS_12:
        xt, yv = lead_arrays[ld_name]
        fin = np.isfinite(xt) & np.isfinite(yv)
        cols.append(np.interp(t_grid, xt[fin], yv[fin]))
    mv_100 = np.column_stack(cols)
    score = score_ptbxl_waveform(mv_100)
    return True, score, []


async def run_upload_pdf_research_inference(
    db: AsyncSession,
    upload_id: uuid.UUID,
) -> dict[str, Any]:
    ckpt = load_ptbxl_checkpoint()
    thr = float(ckpt["threshold"])

    exts = (
        await db.execute(
            select(StageBEcgExtraction)
            .where(StageBEcgExtraction.upload_id == upload_id, StageBEcgExtraction.is_current.is_(True))
            .order_by(StageBEcgExtraction.page_index.asc())
        )
    ).scalars().all()

    if not exts:
        return {
            "label": RESEARCH_LABEL,
            "record_id": str(upload_id),
            "input_source": "Stage B PDF-extracted 12-lead waveform",
            "scored": False,
            "score": None,
            "raw_score": None,
            "threshold": thr,
            "threshold_status": None,
            "withholding_reasons": ["no_stage_b_ecg_extraction"],
            "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
        }

    ext = exts[0]
    leads = (
        await db.execute(select(StageBEcgLead).where(StageBEcgLead.extraction_id == ext.id))
    ).scalars().all()
    leads_by_name = {ld.lead_name: ld for ld in leads}

    ok, score, reasons = evaluate_stageb_and_score(ext.calibration_state, leads_by_name)
    return {
        "label": RESEARCH_LABEL,
        "record_id": f"{upload_id} (page {ext.page_index + 1})",
        "input_source": "Stage B PDF-extracted 12-lead waveform",
        "scored": ok,
        "score": round(score, 4) if score is not None else None,
        "raw_score": score,
        "threshold": thr,
        "threshold_status": ("above" if score >= thr else "below") if score is not None else None,
        "withholding_reasons": reasons,
        "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
    }
