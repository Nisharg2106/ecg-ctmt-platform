"""
ECG 12-Lead Biomedical Signal Processing Service.

Provides:
1. Calibrated mathematical generation of standard 12-lead waveforms
   (I, II, III, aVR, aVL, aVF, V1, V2, V3, V4, V5, V6).
2. Multiple clinical simulation scenarios (Normal Sinus, Bradycardia, Tachycardia,
   ST-Depression Ischemia, Artifact/Noise).
3. Preprocessing and standardization via EcgWaveformNormalizer (Z-score / Robust).
4. Automated signal quality assessment (SNR dB, flatline detection, bounds checks).

Strictly non-clinical research data only.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

import numpy as np

from app.ml.preprocessing.ecg_normalizer import (
    DEFAULT_12_LEADS,
    EcgWaveformNormalizer,
    PreprocessingInputError,
)
from app.schemas.ecg import (  # noqa: E402
    EcgLeadData,
    EcgScenarioInfo,
    EcgSignalResponse,
    EcgValidationRequest,
    EcgValidationResponse,
)

STANDARD_12_LEADS = list(DEFAULT_12_LEADS)

SCENARIOS: dict[str, EcgScenarioInfo] = {
    "normal_sinus": EcgScenarioInfo(
        id="normal_sinus",
        name="Normal Sinus Rhythm",
        description="Standard adult sinus rhythm at 72 bpm with normal axis, regular P-QRS-T complexes, and isoelectric ST segments.",
        default_hr_bpm=72,
        has_ischemia=False,
        has_noise=False,
    ),
    "sinus_bradycardia": EcgScenarioInfo(
        id="sinus_bradycardia",
        name="Sinus Bradycardia",
        description="Regular rhythm with normal P-QRS-T morphology at 48 bpm, showing prolonged TP segments.",
        default_hr_bpm=48,
        has_ischemia=False,
        has_noise=False,
    ),
    "sinus_tachycardia": EcgScenarioInfo(
        id="sinus_tachycardia",
        name="Sinus Tachycardia",
        description="Accelerated sinus rhythm at 115 bpm with shortened PR and TP intervals.",
        default_hr_bpm=115,
        has_ischemia=False,
        has_noise=False,
    ),
    "st_depression_ischemia": EcgScenarioInfo(
        id="st_depression_ischemia",
        name="Subendocardial Ischemia (ST Depression)",
        description="Simulated ischemic changes with 0.15-0.25 mV ST-segment horizontal/downsloping depression and asymmetric T-wave inversion in inferior/lateral leads (II, III, aVF, V4-V6).",
        default_hr_bpm=75,
        has_ischemia=True,
        has_noise=False,
    ),
    "artifact_tremor": EcgScenarioInfo(
        id="artifact_tremor",
        name="Physiological Artifact & Tremor",
        description="Sinus rhythm at 80 bpm with physiological high-frequency somatic muscle tremor, 50 Hz powerline hum, and low-frequency baseline respiration wander.",
        default_hr_bpm=80,
        has_ischemia=False,
        has_noise=True,
    ),
}


def list_available_scenarios() -> list[EcgScenarioInfo]:
    """Returns the list of available synthetic ECG simulation scenarios."""
    return list(SCENARIOS.values())


def compute_snr_db(signal: np.ndarray, sampling_rate_hz: float = 500.0) -> float:
    """
    Estimates the Signal-to-Noise Ratio (SNR) in decibels (dB).
    Uses a 5-point moving average to separate low/mid-frequency cardiac signal
    from high-frequency noise residuals.
    """
    if len(signal) < 10 or np.var(signal) < 1e-8:
        return 0.0

    # Smooth signal with a small moving window (~10 ms at 500 Hz = 5 points)
    kernel_size = max(3, int(sampling_rate_hz * 0.01))
    if kernel_size % 2 == 0:
        kernel_size += 1
    kernel = np.ones(kernel_size) / kernel_size
    smoothed = np.convolve(signal, kernel, mode="same")
    noise = signal - smoothed

    signal_power = float(np.mean(smoothed ** 2))
    noise_power = float(np.mean(noise ** 2))

    if noise_power < 1e-10:
        return 40.0  # Clean upper ceiling

    snr = 10.0 * math.log10(max(signal_power / noise_power, 1e-4))
    return float(np.clip(snr, -10.0, 45.0))


def generate_cardiac_vectors(
    duration_s: float = 10.0,
    sampling_rate_hz: float = 500.0,
    hr_bpm: int = 72,
    has_ischemia: bool = False,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Generates orthogonal 3D cardiac dipole components [Dx(t), Dy(t), Dz(t)].
    - Dx: Left-Right frontal axis
    - Dy: Superior-Inferior frontal axis (toward feet)
    - Dz: Anterior-Posterior horizontal axis
    """
    rng = np.random.RandomState(seed)
    n_samples = int(duration_s * sampling_rate_hz)
    t = np.linspace(0, duration_s, n_samples, endpoint=False)

    dx = np.zeros(n_samples, dtype=np.float64)
    dy = np.zeros(n_samples, dtype=np.float64)
    dz = np.zeros(n_samples, dtype=np.float64)

    beat_period_s = 60.0 / hr_bpm
    # Start beats slightly early to handle boundaries cleanly
    beat_times = np.arange(0.1, duration_s + beat_period_s, beat_period_s)

    for bt in beat_times:
        # Slight physiological beat-to-beat variability (~1.5%)
        jitter = rng.uniform(-0.005, 0.005)
        b_time = bt + jitter

        # 1. P-Wave (Atrial depolarization: vector points down and left)
        # Duration ~80 ms, peak at bt - 0.14s
        p_t0 = b_time - 0.14
        p_env = np.exp(-((t - p_t0) ** 2) / (2 * 0.022 ** 2))
        dx += 0.08 * p_env
        dy += 0.14 * p_env
        dz += -0.05 * p_env

        # 2. Q-Wave (Septal depolarization: vector points left-to-right, slightly superior)
        # Peak at bt - 0.035s
        q_t0 = b_time - 0.035
        q_env = np.exp(-((t - q_t0) ** 2) / (2 * 0.007 ** 2))
        dx -= 0.12 * q_env
        dy -= 0.08 * q_env
        dz += 0.15 * q_env

        # 3. R-Wave (Main ventricular depolarization: massive vector down and left)
        # Peak at b_time
        r_env = np.exp(-((t - b_time) ** 2) / (2 * 0.012 ** 2))
        dx += 0.75 * r_env
        dy += 1.45 * r_env
        dz += -0.65 * r_env

        # 4. S-Wave (Late basal ventricular depolarization: vector points superior and right)
        # Peak at bt + 0.038s
        s_t0 = b_time + 0.038
        s_env = np.exp(-((t - s_t0) ** 2) / (2 * 0.009 ** 2))
        dx -= 0.25 * s_env
        dy -= 0.35 * s_env
        dz += 0.40 * s_env

        # 5. ST Segment & T-Wave (Ventricular repolarization)
        # Normally: positive T-wave down and left.
        # If ischemia: ST depression (negative displacement) + flattened/inverted T-wave
        t_t0 = b_time + 0.26
        t_env = np.exp(-((t - t_t0) ** 2) / (2 * 0.048 ** 2))

        if has_ischemia:
            # ST depression plateau from bt + 0.06 to bt + 0.20
            st_env = np.exp(-((t - (b_time + 0.13)) ** 2) / (2 * 0.055 ** 2))
            dx -= 0.12 * st_env
            dy -= 0.28 * st_env
            dz += 0.20 * st_env

            # Flattened / inverted T-wave
            dx += 0.02 * t_env
            dy -= 0.15 * t_env
            dz += 0.10 * t_env
        else:
            dx += 0.15 * t_env
            dy += 0.38 * t_env
            dz += -0.18 * t_env

    return dx, dy, dz


def project_12_leads(
    dx: np.ndarray,
    dy: np.ndarray,
    dz: np.ndarray,
    has_noise: bool = False,
    seed: int = 42,
) -> dict[str, np.ndarray]:
    """
    Projects orthogonal 3D cardiac vector components into standard 12 leads
    using Einthoven limb relations and standard precordial lead coordinates.
    """
    rng = np.random.RandomState(seed)
    n_samples = len(dx)
    t = np.linspace(0, n_samples / 500.0, n_samples, endpoint=False)

    # Frontal limb leads:
    # Lead I = Dx
    lead_I = dx.copy()
    # Lead II = 0.5 * Dx + (sqrt(3)/2) * Dy
    lead_II = 0.5 * dx + (math.sqrt(3.0) / 2.0) * dy
    # Lead III = Lead II - Lead I = -0.5 * Dx + (sqrt(3)/2) * Dy (Einthoven's Law: I + III = II)
    lead_III = lead_II - lead_I
    # Augmented limb leads (Goldberger's equations):
    lead_aVR = -(lead_I + lead_II) / 2.0
    lead_aVL = (lead_I - lead_III) / 2.0
    lead_aVF = (lead_II + lead_III) / 2.0

    # Precordial chest leads (V1 - V6 horizontal projections):
    # V1: Septum / Right ventricle -> strong negative Dz
    lead_V1 = -0.20 * dx + 0.10 * dy - 0.90 * dz
    # V2: Anteroseptal -> negative Dz
    lead_V2 = -0.05 * dx + 0.15 * dy - 0.85 * dz
    # V3: Anterior transition zone -> equiphasic
    lead_V3 = 0.25 * dx + 0.22 * dy - 0.60 * dz
    # V4: Anterolateral -> transition to dominant R
    lead_V4 = 0.55 * dx + 0.30 * dy - 0.25 * dz
    # V5: Lateral -> dominant R wave
    lead_V5 = 0.80 * dx + 0.25 * dy + 0.10 * dz
    # V6: Mid-axillary lateral -> tall R wave
    lead_V6 = 0.70 * dx + 0.20 * dy + 0.35 * dz

    leads_map: dict[str, np.ndarray] = {
        "I": lead_I,
        "II": lead_II,
        "III": lead_III,
        "aVR": lead_aVR,
        "aVL": lead_aVL,
        "aVF": lead_aVF,
        "V1": lead_V1,
        "V2": lead_V2,
        "V3": lead_V3,
        "V4": lead_V4,
        "V5": lead_V5,
        "V6": lead_V6,
    }

    # Add realistic physiological artifacts if requested
    if has_noise:
        for name, sig in leads_map.items():
            # 1. Respiration baseline wander (0.15 Hz sinusoidal drift)
            drift = 0.18 * np.sin(2.0 * math.pi * 0.15 * t + rng.uniform(0, math.pi))
            # 2. 50 Hz powerline hum
            hum = 0.035 * np.sin(2.0 * math.pi * 50.0 * t)
            # 3. High frequency muscle EMG tremor
            emg = rng.normal(0.0, 0.045, n_samples)
            leads_map[name] = sig + drift + hum + emg

    return leads_map


def generate_synthetic_12lead_ecg(
    scenario_id: str = "normal_sinus",
    duration_s: float = 10.0,
    sampling_rate_hz: float = 500.0,
    paper_speed_mm_s: float = 25.0,
    gain_mm_per_mv: float = 10.0,
    normalizer_mode: str = "zscore",
) -> EcgSignalResponse:
    """
    Generates a full 12-lead calibrated synthetic ECG recording.
    Fits and applies EcgWaveformNormalizer to generate preprocessed waveforms.
    """
    scenario = SCENARIOS.get(scenario_id, SCENARIOS["normal_sinus"])
    duration_s = max(1.0, min(duration_s, 30.0))
    sampling_rate_hz = max(100.0, min(sampling_rate_hz, 1000.0))

    # Generate 3D vector components
    dx, dy, dz = generate_cardiac_vectors(
        duration_s=duration_s,
        sampling_rate_hz=sampling_rate_hz,
        hr_bpm=scenario.default_hr_bpm,
        has_ischemia=scenario.has_ischemia,
    )

    # Project to 12 leads
    leads_dict = project_12_leads(dx, dy, dz, has_noise=scenario.has_noise)

    # Stack into (12, n_samples) array matching STANDARD_12_LEADS order
    lead_matrix = np.array([leads_dict[lead] for lead in STANDARD_12_LEADS], dtype=np.float32)

    # Preprocess with EcgWaveformNormalizer
    normalizer = EcgWaveformNormalizer(
        n_leads=12,
        lead_names=STANDARD_12_LEADS,
        mode=normalizer_mode,
        per_lead=True,
    )
    # Fit on this baseline recording (or normal cohort representation)
    normalizer.fit(lead_matrix)
    normalized_matrix = normalizer.transform(lead_matrix)
    param_hash = normalizer.parameter_hash()

    n_samples = lead_matrix.shape[1]
    lead_data_list: list[EcgLeadData] = []

    for i, lead_name in enumerate(STANDARD_12_LEADS):
        raw_samples = lead_matrix[i]
        norm_samples = normalized_matrix[i]

        p2p = float(np.ptp(raw_samples))
        var = float(np.var(raw_samples))
        is_flatline = var < 1e-5
        snr = compute_snr_db(raw_samples, sampling_rate_hz)

        lead_data_list.append(
            EcgLeadData(
                lead_name=lead_name,
                samples_mv=[round(float(v), 4) for v in raw_samples],
                samples_preprocessed=[round(float(v), 4) for v in norm_samples],
                sampling_rate_hz=sampling_rate_hz,
                duration_seconds=duration_s,
                amplitude_min_mv=round(float(np.min(raw_samples)), 4),
                amplitude_max_mv=round(float(np.max(raw_samples)), 4),
                amplitude_peak_to_peak_mv=round(p2p, 4),
                snr_db=round(snr, 1),
                is_flatline=is_flatline,
            )
        )

    return EcgSignalResponse(
        scenario_id=scenario.id,
        scenario_name=scenario.name,
        sampling_rate_hz=sampling_rate_hz,
        duration_seconds=duration_s,
        total_samples_per_lead=n_samples,
        paper_speed_mm_s=paper_speed_mm_s,
        gain_mm_per_mv=gain_mm_per_mv,
        leads=lead_data_list,
        heart_rate_bpm=scenario.default_hr_bpm,
        is_synthetic=True,
        normalizer_mode=normalizer_mode,
        normalizer_parameter_hash=param_hash,
        lead_order=STANDARD_12_LEADS,
    )


def validate_and_preprocess_uploaded_ecg(
    request: EcgValidationRequest,
) -> EcgValidationResponse:
    """
    Validates a 2D multi-lead digital waveform array, checks bounds, flatlines,
    and applies EcgWaveformNormalizer.
    """
    matrix_raw = request.signal_matrix
    if not matrix_raw or len(matrix_raw) == 0:
        return EcgValidationResponse(
            valid=False,
            n_leads=0,
            n_samples=0,
            duration_seconds=0.0,
            sampling_rate_hz=request.sampling_rate_hz,
            anomalies=["Signal matrix is empty."],
        )

    n_leads = len(matrix_raw)
    n_samples = len(matrix_raw[0])

    if n_samples == 0:
        return EcgValidationResponse(
            valid=False,
            n_leads=n_leads,
            n_samples=0,
            duration_seconds=0.0,
            sampling_rate_hz=request.sampling_rate_hz,
            anomalies=["Time series length is 0."],
        )

    # Check for jagged arrays
    for idx, row in enumerate(matrix_raw):
        if len(row) != n_samples:
            return EcgValidationResponse(
                valid=False,
                n_leads=n_leads,
                n_samples=n_samples,
                duration_seconds=float(n_samples) / request.sampling_rate_hz,
                sampling_rate_hz=request.sampling_rate_hz,
                anomalies=[f"Inconsistent sample count at lead index {idx}: expected {n_samples}, got {len(row)}."],
            )

    arr = np.array(matrix_raw, dtype=np.float32)

    # Non-finite check
    if not np.isfinite(arr).all():
        return EcgValidationResponse(
            valid=False,
            n_leads=n_leads,
            n_samples=n_samples,
            duration_seconds=float(n_samples) / request.sampling_rate_hz,
            sampling_rate_hz=request.sampling_rate_hz,
            anomalies=["Signal contains non-finite values (NaN or Inf)."],
        )

    # Lead names
    lead_names = request.lead_names
    if not lead_names:
        if n_leads == 12:
            lead_names = STANDARD_12_LEADS
        else:
            lead_names = [f"Lead_{i+1}" for i in range(n_leads)]

    anomalies: list[str] = []
    flatlines: list[str] = []
    snr_dict: dict[str, float] = {}

    for idx, name in enumerate(lead_names):
        sig = arr[idx]
        var = float(np.var(sig))
        if var < 1e-5:
            flatlines.append(name)
            anomalies.append(f"Lead {name} appears to be flatlined or disconnected (variance={var:.2e}).")
        snr_dict[name] = round(compute_snr_db(sig, request.sampling_rate_hz), 1)

    # Attempt normalization
    try:
        normalizer = EcgWaveformNormalizer(
            n_leads=n_leads,
            lead_names=lead_names,
            mode=request.normalizer_mode,
            per_lead=True,
        )
        normalizer.fit(arr)
        norm_arr = normalizer.transform(arr)
    except PreprocessingInputError as exc:
        return EcgValidationResponse(
            valid=False,
            n_leads=n_leads,
            n_samples=n_samples,
            duration_seconds=float(n_samples) / request.sampling_rate_hz,
            sampling_rate_hz=request.sampling_rate_hz,
            anomalies=[f"Normalizer error: {str(exc)}"],
        )

    duration_s = float(n_samples) / request.sampling_rate_hz
    processed_leads: list[EcgLeadData] = []
    for idx, name in enumerate(lead_names):
        raw_row = arr[idx]
        norm_row = norm_arr[idx]
        p2p = float(np.ptp(raw_row))
        processed_leads.append(
            EcgLeadData(
                lead_name=name,
                samples_mv=[round(float(v), 4) for v in raw_row],
                samples_preprocessed=[round(float(v), 4) for v in norm_row],
                sampling_rate_hz=request.sampling_rate_hz,
                duration_seconds=duration_s,
                amplitude_min_mv=round(float(np.min(raw_row)), 4),
                amplitude_max_mv=round(float(np.max(raw_row)), 4),
                amplitude_peak_to_peak_mv=round(p2p, 4),
                snr_db=snr_dict[name],
                is_flatline=(name in flatlines),
            )
        )

    return EcgValidationResponse(
        valid=len(anomalies) == 0 or len(flatlines) < n_leads,
        n_leads=n_leads,
        n_samples=n_samples,
        duration_seconds=round(duration_s, 3),
        sampling_rate_hz=request.sampling_rate_hz,
        anomalies=anomalies,
        flatline_leads=flatlines,
        snr_per_lead=snr_dict,
        preprocessed_leads=processed_leads,
    )
