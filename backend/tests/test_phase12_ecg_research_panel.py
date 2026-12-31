"""Phase 12 tests for the ECG Research Model panel backend service."""
from __future__ import annotations

import io
from types import SimpleNamespace

import numpy as np

from app.services.ecg_research_service import (
    LEADS_12,
    RESEARCH_LABEL,
    evaluate_stageb_and_score,
    run_demo_record_inference,
)


def _make_npz(lead_name: str, n: int = 2000, dur_s: float = 10.0, nan_count: int = 0) -> bytes:
    t = np.linspace(0.0, dur_s, n, dtype=np.float64)
    v = 0.3 * np.sin(2.0 * np.pi * 1.2 * t)
    if nan_count > 0:
        v[:nan_count] = np.nan
    buf = io.BytesIO()
    np.savez(buf, **{f"{lead_name}_time_s": t, f"{lead_name}_voltage_mv": v})
    return buf.getvalue()


def test_demo_record_inference_matches_offline_checkpoint():
    res_low = run_demo_record_inference("00001_hr")
    assert res_low["label"] == RESEARCH_LABEL
    assert res_low["record_id"] == "00001_hr"
    assert res_low["threshold"] == 0.56
    assert res_low["score"] == 0.2148
    assert res_low["threshold_status"] == "below"

    res_high = run_demo_record_inference("00040_hr")
    assert res_high["label"] == RESEARCH_LABEL
    assert res_high["score"] == 0.6162
    assert res_high["threshold_status"] == "above"


def test_stageb_pdf_scoring_passes_only_when_all_12_verified_and_withholds_otherwise():
    npz_store: dict[str, bytes] = {}
    leads = {}
    for ld in LEADS_12:
        key = f"leads/{ld}.npz"
        npz_store[key] = _make_npz(ld, n=2000, dur_s=10.0)
        leads[ld] = SimpleNamespace(
            lead_name=ld,
            status="SUCCESS",
            is_calibrated=True,
            duration_s=10.0,
            waveforms_npz_uri=f"s3://bucket/{key}",
        )

    ok, score, reasons = evaluate_stageb_and_score("DETECTED", leads, load_npz_fn=lambda _b, k: npz_store[k])
    assert ok is True
    assert reasons == []
    assert score is not None and 0.0 <= score <= 1.0

    # Clipped lead withheld
    leads["V2"].status = "OVERLAP_OR_CLIPPED"
    ok_c, score_c, reasons_c = evaluate_stageb_and_score("DETECTED", leads, load_npz_fn=lambda _b, k: npz_store[k])
    assert ok_c is False
    assert score_c is None
    assert "lead_not_success:V2:OVERLAP_OR_CLIPPED" in reasons_c
    leads["V2"].status = "SUCCESS"

    # Short duration withheld
    leads["II"].duration_s = 2.44
    ok_d, score_d, reasons_d = evaluate_stageb_and_score("DETECTED", leads, load_npz_fn=lambda _b, k: npz_store[k])
    assert ok_d is False
    assert score_d is None
    assert "duration_lt_10s:II:2.44s" in reasons_d
    leads["II"].duration_s = 10.0

    # Low coverage withheld
    npz_store["leads/V1.npz"] = _make_npz("V1", n=2000, dur_s=10.0, nan_count=400)
    ok_cov, score_cov, reasons_cov = evaluate_stageb_and_score("DETECTED", leads, load_npz_fn=lambda _b, k: npz_store[k])
    assert ok_cov is False
    assert score_cov is None
    assert any(r.startswith("low_coverage:V1:") for r in reasons_cov)
