"""
Automated Unit and Integration Tests for ECG 12-Lead Visualization & Validation API.

Verifies:
1. Calibrated 12-lead signal generation for all standard leads (I to V6).
2. Einthoven's limb lead relationship (I + III = II) holds on synthetic dipole projections.
3. Multiple clinical scenarios (Normal Sinus, Bradycardia, Tachycardia, ST Depression, Artifact).
4. EcgWaveformNormalizer integration (both Z-score and Robust modes).
5. Signal quality metrics (SNR dB, peak-to-peak amplitude, flatline detection).
6. Non-clinical disclaimer and synthetic data marking.
7. Validation API bounds, shape checks, and anomaly reporting.
"""
from __future__ import annotations

import math
import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.schemas.ecg import EcgValidationRequest
from app.services.ecg_service import (
    STANDARD_12_LEADS,
    compute_snr_db,
    generate_cardiac_vectors,
    generate_synthetic_12lead_ecg,
    list_available_scenarios,
    project_12_leads,
    validate_and_preprocess_uploaded_ecg,
)


# ---------------------------------------------------------------------------
# Unit Tests — Biomedical Signal Processing Service
# ---------------------------------------------------------------------------


def test_scenario_catalog():
    scenarios = list_available_scenarios()
    assert len(scenarios) >= 5
    scenario_ids = [s.id for s in scenarios]
    assert "normal_sinus" in scenario_ids
    assert "sinus_bradycardia" in scenario_ids
    assert "sinus_tachycardia" in scenario_ids
    assert "st_depression_ischemia" in scenario_ids
    assert "artifact_tremor" in scenario_ids

    for sc in scenarios:
        assert sc.name
        assert sc.description
        assert 30 <= sc.default_hr_bpm <= 220


def test_einthoven_law_satisfaction():
    """
    Einthoven's Law states Lead II = Lead I + Lead III.
    Goldberger equations state aVR + aVL + aVF = 0.
    Verifies that projected limb leads strictly respect cardiovascular dipole physics.
    """
    dx, dy, dz = generate_cardiac_vectors(duration_s=2.0, sampling_rate_hz=500.0, hr_bpm=72)
    leads = project_12_leads(dx, dy, dz, has_noise=False)

    lead_I = leads["I"]
    lead_II = leads["II"]
    lead_III = leads["III"]
    lead_aVR = leads["aVR"]
    lead_aVL = leads["aVL"]
    lead_aVF = leads["aVF"]

    # Test I + III == II
    einthoven_residual = np.max(np.abs(lead_II - (lead_I + lead_III)))
    assert einthoven_residual < 1e-5, f"Einthoven's Law violated: max residual={einthoven_residual}"

    # Test aVR + aVL + aVF == 0
    goldberger_sum = np.max(np.abs(lead_aVR + lead_aVL + lead_aVF))
    assert goldberger_sum < 1e-5, f"Goldberger's law violated: sum={goldberger_sum}"


def test_generate_synthetic_12lead_default():
    """Verifies default 10s 500Hz 12-lead ECG generation."""
    resp = generate_synthetic_12lead_ecg(
        scenario_id="normal_sinus",
        duration_s=10.0,
        sampling_rate_hz=500.0,
        normalizer_mode="zscore",
    )

    assert resp.is_synthetic is True
    assert "SYNTHETIC RESEARCH DATA" in resp.synthetic_disclaimer
    assert resp.total_samples_per_lead == 5000
    assert resp.duration_seconds == 10.0
    assert resp.sampling_rate_hz == 500.0
    assert len(resp.leads) == 12

    # Check lead names and order
    lead_names = [ld.lead_name for ld in resp.leads]
    assert lead_names == STANDARD_12_LEADS

    for lead in resp.leads:
        assert len(lead.samples_mv) == 5000
        assert lead.samples_preprocessed is not None
        assert len(lead.samples_preprocessed) == 5000
        assert lead.amplitude_max_mv >= lead.amplitude_min_mv
        assert lead.amplitude_peak_to_peak_mv > 0.05
        assert lead.is_flatline is False
        assert lead.snr_db > 15.0  # Clean synthetic signal

    assert resp.normalizer_parameter_hash is not None
    assert len(resp.normalizer_parameter_hash) == 64


def test_robust_normalizer_mode():
    """Verifies that robust (median/IQR) normalizer mode works properly."""
    resp = generate_synthetic_12lead_ecg(
        scenario_id="normal_sinus",
        duration_s=2.0,
        sampling_rate_hz=250.0,
        normalizer_mode="robust",
    )
    assert resp.normalizer_mode == "robust"
    assert resp.total_samples_per_lead == 500
    for lead in resp.leads:
        assert lead.samples_preprocessed is not None
        assert len(lead.samples_preprocessed) == 500


def test_ischemia_scenario_morphology():
    """Verifies ischemic ST depression scenario has distinct negative ST deflection in lateral leads."""
    normal_resp = generate_synthetic_12lead_ecg(scenario_id="normal_sinus", duration_s=4.0)
    ischemia_resp = generate_synthetic_12lead_ecg(scenario_id="st_depression_ischemia", duration_s=4.0)

    # Lead V5 in ischemia should have significantly lower minimum voltage due to ST depression
    normal_v5 = next(ld for ld in normal_resp.leads if ld.lead_name == "V5")
    ischemia_v5 = next(ld for ld in ischemia_resp.leads if ld.lead_name == "V5")

    assert ischemia_v5.amplitude_min_mv < normal_v5.amplitude_min_mv


def test_artifact_tremor_snr():
    """Verifies that tremor/artifact scenario exhibits lower SNR than normal sinus."""
    clean_resp = generate_synthetic_12lead_ecg(scenario_id="normal_sinus", duration_s=5.0)
    noisy_resp = generate_synthetic_12lead_ecg(scenario_id="artifact_tremor", duration_s=5.0)

    clean_lead2 = next(ld for ld in clean_resp.leads if ld.lead_name == "II")
    noisy_lead2 = next(ld for ld in noisy_resp.leads if ld.lead_name == "II")

    assert noisy_lead2.snr_db < clean_lead2.snr_db


def test_snr_computation_bounds():
    """Verifies compute_snr_db edge cases."""
    flatline = np.zeros(500)
    assert compute_snr_db(flatline) == 0.0

    short_sig = np.array([1.0, 2.0])
    assert compute_snr_db(short_sig) == 0.0

    pure_tone = np.sin(np.linspace(0, 10, 500))
    snr = compute_snr_db(pure_tone)
    assert 10.0 <= snr <= 45.0


def test_validate_and_preprocess_service():
    """Verifies digital matrix validation and flatline detection."""
    # 1. Valid matrix
    matrix = [[float(math.sin(t / 10.0)) for t in range(500)] for _ in range(12)]
    req = EcgValidationRequest(signal_matrix=matrix, sampling_rate_hz=500.0)
    resp = validate_and_preprocess_uploaded_ecg(req)
    assert resp.valid is True
    assert resp.n_leads == 12
    assert resp.n_samples == 500
    assert len(resp.flatline_leads) == 0

    # 2. Matrix with one flatlined lead
    matrix[2] = [0.0] * 500  # Lead III flatline
    req_flatline = EcgValidationRequest(signal_matrix=matrix, sampling_rate_hz=500.0)
    resp_flatline = validate_and_preprocess_uploaded_ecg(req_flatline)
    assert "III" in resp_flatline.flatline_leads
    assert any("flatlined" in a for a in resp_flatline.anomalies)

    # 3. Empty matrix
    req_empty = EcgValidationRequest(signal_matrix=[], sampling_rate_hz=500.0)
    resp_empty = validate_and_preprocess_uploaded_ecg(req_empty)
    assert resp_empty.valid is False

    # 4. Non-finite values
    matrix_nan = [row.copy() for row in matrix]
    matrix_nan[0][10] = float("nan")
    req_nan = EcgValidationRequest(signal_matrix=matrix_nan, sampling_rate_hz=500.0)
    resp_nan = validate_and_preprocess_uploaded_ecg(req_nan)
    assert resp_nan.valid is False
    assert any("non-finite" in a for a in resp_nan.anomalies)


# ---------------------------------------------------------------------------
# Integration Tests — FastAPI HTTP Endpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_api_get_scenarios():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/api/v1/ecg/scenarios")
        assert res.status_code == 200
        scenarios = res.json()
        assert isinstance(scenarios, list)
        assert len(scenarios) >= 5
        ids = [s["id"] for s in scenarios]
        assert "normal_sinus" in ids


@pytest.mark.asyncio
async def test_api_get_synthetic_default():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/api/v1/ecg/synthetic")
        assert res.status_code == 200
        data = res.json()
        assert data["scenario_id"] == "normal_sinus"
        assert data["total_samples_per_lead"] == 5000
        assert data["duration_seconds"] == 10.0
        assert len(data["leads"]) == 12
        assert data["leads"][0]["lead_name"] == "I"
        assert len(data["leads"][0]["samples_mv"]) == 5000
        assert len(data["leads"][0]["samples_preprocessed"]) == 5000
        assert data["is_synthetic"] is True
        assert "NOT CLINICAL EVIDENCE" in data["synthetic_disclaimer"]


@pytest.mark.asyncio
async def test_api_get_synthetic_custom_params():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get(
            "/api/v1/ecg/synthetic?scenario=sinus_bradycardia&duration_seconds=5.0&sampling_rate_hz=250.0&gain_mm_per_mv=20.0&paper_speed_mm_s=50.0"
        )
        assert res.status_code == 200
        data = res.json()
        assert data["scenario_id"] == "sinus_bradycardia"
        assert data["duration_seconds"] == 5.0
        assert data["sampling_rate_hz"] == 250.0
        assert data["total_samples_per_lead"] == 1250
        assert data["gain_mm_per_mv"] == 20.0
        assert data["paper_speed_mm_s"] == 50.0
        assert data["heart_rate_bpm"] == 48


@pytest.mark.asyncio
async def test_api_validate_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        matrix = [[round(math.sin(i * 0.1), 3) for i in range(200)] for _ in range(12)]
        res = await ac.post(
            "/api/v1/ecg/validate",
            json={"signal_matrix": matrix, "sampling_rate_hz": 500.0, "normalizer_mode": "zscore"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["valid"] is True
        assert data["n_leads"] == 12
        assert data["n_samples"] == 200
        assert len(data["preprocessed_leads"]) == 12
