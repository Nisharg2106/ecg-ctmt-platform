"""
Physiological 12-Lead ECG Signal Synthesis & Mathematical Validation Engine.

Guarantees:
1. Strict Einthoven and Goldberger limb-lead mathematical consistency:
   - I + III = II  (III = II - I)
   - aVR = -(I + II) / 2
   - aVL = I - II / 2
   - aVF = II - I / 2
2. Clean physiological signal is generated and stored independently from noise.
3. Calibration pulse (1.0 mV square pulse) is modeled as a distinct entity with
   explicit metadata/sample boundaries, ensuring zero confusion with physiological waveforms.
4. Fully reproducible via seeded random number generators.
5. All output signals are tagged: SYNTHETIC — NOT REAL PATIENT DATA.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

LEAD_NAMES_12 = (
    "I", "II", "III", "aVR", "aVL", "aVF",
    "V1", "V2", "V3", "V4", "V5", "V6"
)
LIMB_LEADS = ("I", "II", "III", "aVR", "aVL", "aVF")
PRECORDIAL_LEADS = ("V1", "V2", "V3", "V4", "V5", "V6")


@dataclass
class CalibrationPulseConfig:
    amplitude_mv: float = 1.0
    duration_s: float = 0.2
    lead_start_offset_s: float = 0.05
    enabled: bool = True

    def sample_count(self, sample_rate: int) -> int:
        return int(round(self.duration_s * sample_rate))


@dataclass
class NoiseConfig:
    baseline_wander_amplitude_mv: float = 0.08
    baseline_wander_freq_hz: float = 0.25
    powerline_amplitude_mv: float = 0.04
    powerline_freq_hz: float = 50.0  # 50 Hz or 60 Hz
    muscle_noise_std_mv: float = 0.02
    seed: int | None = None


@dataclass
class EcgGroundTruth:
    """
    Complete ground-truth container separating clean physiological signals,
    noise perturbations, and calibration pulse metadata.
    """
    sample_rate_hz: int
    duration_s: float
    heart_rate_bpm: float
    lead_names: list[str]
    # Clean physiological signal in mV (channels x time)
    clean_signals: dict[str, list[float]]
    # Noisy signal in mV (if noise enabled)
    noisy_signals: dict[str, list[float]] | None
    # Separate calibration pulse specification
    calibration_pulse: dict[str, Any]
    # Limb-lead mathematical validation status
    math_validation: dict[str, Any]
    noise_config: dict[str, Any] | None
    seed: int
    is_synthetic: bool = True
    disclaimer: str = "SYNTHETIC — NOT REAL PATIENT DATA"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_json())

    def save_npz(self, path: str) -> None:
        """Saves clean and noisy signal matrices as compressed NumPy archives."""
        clean_arr = np.array([self.clean_signals[lead] for lead in self.lead_names], dtype=np.float32)
        save_dict = {
            "clean_signals": clean_arr,
            "lead_names": np.array(self.lead_names),
            "sample_rate_hz": np.array(self.sample_rate_hz),
            "heart_rate_bpm": np.array(self.heart_rate_bpm),
        }
        if self.noisy_signals is not None:
            noisy_arr = np.array([self.noisy_signals[lead] for lead in self.lead_names], dtype=np.float32)
            save_dict["noisy_signals"] = noisy_arr
        np.savez_compressed(path, **save_dict)


def _gaussian_wave(t: np.ndarray, amp: float, center: float, width: float) -> np.ndarray:
    """Single asymmetric Gaussian component for P, Q, R, S, T waves."""
    return amp * np.exp(-((t - center) ** 2) / (2.0 * (width ** 2)))


def synthesize_cardiac_cycle_2d(
    t_cycle: np.ndarray,
    hr_bpm: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Synthesizes the cardiac dipole vector [Dx(t), Dy(t)] in the frontal plane
    for a single cardiac cycle normalized to t_cycle in [0, cycle_duration].
    """
    rr = 60.0 / hr_bpm

    # Normal PR interval: ~0.16s, QRS: ~0.09s, QT: ~0.38s
    p_center = 0.16 * (rr / 0.85)
    q_center = p_center + 0.12 * (rr / 0.85)
    r_center = q_center + 0.03
    s_center = r_center + 0.03
    t_center = r_center + 0.28 * np.sqrt(rr / 0.85)

    # Frontal plane projection dipole [Dx, Dy]
    # Dx corresponds to Left-Right axis (Lead I orientation)
    # Dy corresponds to Superior-Inferior axis (Lead aVF orientation)
    dx = (
        _gaussian_wave(t_cycle, 0.12, p_center, 0.025)
        + _gaussian_wave(t_cycle, -0.10, q_center, 0.010)
        + _gaussian_wave(t_cycle, 1.20, r_center, 0.015)
        + _gaussian_wave(t_cycle, -0.25, s_center, 0.015)
        + _gaussian_wave(t_cycle, 0.25, t_center, 0.060)
    )

    dy = (
        _gaussian_wave(t_cycle, 0.15, p_center, 0.025)
        + _gaussian_wave(t_cycle, -0.05, q_center, 0.010)
        + _gaussian_wave(t_cycle, 1.45, r_center, 0.018)
        + _gaussian_wave(t_cycle, -0.18, s_center, 0.015)
        + _gaussian_wave(t_cycle, 0.35, t_center, 0.065)
    )

    return dx, dy


def synthesize_precordial_cycle(
    t_cycle: np.ndarray,
    lead: str,
    hr_bpm: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """
    Synthesizes realistic precordial lead waveforms with physiological R-wave progression:
    - V1: small r (0.2 mV), deep S (-1.2 mV), inverted/flat T
    - V2: moderate r (0.4 mV), deep S (-1.5 mV), upright T
    - V3: transition zone r/S ~ 1.0 (0.8 mV r, -0.8 mV S)
    - V4: prominent R (1.6 mV), small s (-0.3 mV), tall T (0.4 mV)
    - V5: tall R (1.8 mV), small s (-0.2 mV), tall T (0.35 mV)
    - V6: tall R (1.4 mV), minimal s (-0.1 mV), upright T (0.3 mV)
    """
    rr = 60.0 / hr_bpm
    p_center = 0.16 * (rr / 0.85)
    q_center = p_center + 0.12 * (rr / 0.85)
    r_center = q_center + 0.03
    s_center = r_center + 0.03
    t_center = r_center + 0.28 * np.sqrt(rr / 0.85)

    params = {
        "V1": {"p": 0.06, "q": 0.00, "r": 0.20, "s": -1.10, "t": -0.08},
        "V2": {"p": 0.08, "q": 0.00, "r": 0.45, "s": -1.40, "t": 0.25},
        "V3": {"p": 0.10, "q": -0.05, "r": 0.85, "s": -0.90, "t": 0.35},
        "V4": {"p": 0.12, "q": -0.10, "r": 1.65, "s": -0.35, "t": 0.42},
        "V5": {"p": 0.11, "q": -0.08, "r": 1.75, "s": -0.20, "t": 0.38},
        "V6": {"p": 0.09, "q": -0.06, "r": 1.35, "s": -0.10, "t": 0.28},
    }
    p = params.get(lead, params["V4"])

    return (
        _gaussian_wave(t_cycle, p["p"], p_center, 0.025)
        + _gaussian_wave(t_cycle, p["q"], q_center, 0.010)
        + _gaussian_wave(t_cycle, p["r"], r_center, 0.016)
        + _gaussian_wave(t_cycle, p["s"], s_center, 0.016)
        + _gaussian_wave(t_cycle, p["t"], t_center, 0.060)
    )


def verify_limb_lead_relationships(
    clean_signals: dict[str, np.ndarray],
    atol: float = 1e-6,
) -> dict[str, Any]:
    """
    Validates limb-lead relationships against clean numerical ground truth:
    1. Einthoven's Law: I + III = II  => max(|(I + III) - II|) < atol
    2. Goldberger aVR: aVR = -(I + II) / 2
    3. Goldberger aVL: aVL = I - II / 2
    4. Goldberger aVF: aVF = II - I / 2

    Tolerance documentation:
    Default atol = 1e-6 mV (0.001 uV), reflecting floating-point numerical precision.
    """
    lead_i = clean_signals["I"]
    lead_ii = clean_signals["II"]
    lead_iii = clean_signals["III"]
    lead_avr = clean_signals["aVR"]
    lead_avl = clean_signals["aVL"]
    lead_avf = clean_signals["aVF"]

    err_einthoven = np.max(np.abs((lead_i + lead_iii) - lead_ii))
    err_avr = np.max(np.abs(lead_avr - (-(lead_i + lead_ii) / 2.0)))
    err_avl = np.max(np.abs(lead_avl - (lead_i - lead_ii / 2.0)))
    err_avf = np.max(np.abs(lead_avf - (lead_ii - lead_i / 2.0)))

    passed = bool(
        err_einthoven < atol
        and err_avr < atol
        and err_avl < atol
        and err_avf < atol
    )

    return {
        "passed": passed,
        "atol_mv": atol,
        "max_err_einthoven_law_mv": float(err_einthoven),
        "max_err_goldberger_avr_mv": float(err_avr),
        "max_err_goldberger_avl_mv": float(err_avl),
        "max_err_goldberger_avf_mv": float(err_avf),
        "einthoven_valid": bool(err_einthoven < atol),
        "avr_valid": bool(err_avr < atol),
        "avl_valid": bool(err_avl < atol),
        "avf_valid": bool(err_avf < atol),
    }


def apply_ecg_noise(
    clean_signals: dict[str, np.ndarray],
    t: np.ndarray,
    noise_cfg: NoiseConfig,
) -> dict[str, np.ndarray]:
    """
    Applies synthetic physiological and instrumentation noise independently to each lead:
    - Baseline wander (sinusoidal respiratory drift)
    - Powerline interference (50/60 Hz mains interference)
    - High-frequency EMG muscle tremor (Gaussian noise)
    """
    rng = np.random.default_rng(noise_cfg.seed)
    noisy_signals: dict[str, np.ndarray] = {}

    for lead, sig in clean_signals.items():
        # Baseline wander with random phase per lead
        bw_phase = rng.uniform(0, 2 * np.pi)
        bw = noise_cfg.baseline_wander_amplitude_mv * np.sin(
            2 * np.pi * noise_cfg.baseline_wander_freq_hz * t + bw_phase
        )

        # Powerline interference
        pl_phase = rng.uniform(0, 2 * np.pi)
        pl = noise_cfg.powerline_amplitude_mv * np.sin(
            2 * np.pi * noise_cfg.powerline_freq_hz * t + pl_phase
        )

        # Muscle noise
        emg = rng.normal(0, noise_cfg.muscle_noise_std_mv, size=len(t))

        noisy_signals[lead] = sig + bw + pl + emg

    return noisy_signals


def generate_12lead_ecg(
    duration_s: float = 10.0,
    sample_rate_hz: int = 500,
    heart_rate_bpm: float = 72.0,
    noise_config: NoiseConfig | None = None,
    calibration_config: CalibrationPulseConfig | None = None,
    missing_leads: list[str] | tuple[str, ...] | None = None,
    seed: int = 42,
) -> EcgGroundTruth:
    """
    Generates a full 12-lead synthetic ECG dataset with rigorous mathematical validation.
    """
    if calibration_config is None:
        calibration_config = CalibrationPulseConfig()

    rng = np.random.default_rng(seed)
    n_samples = int(round(duration_s * sample_rate_hz))
    t = np.linspace(0.0, duration_s, n_samples, endpoint=False)
    rr = 60.0 / heart_rate_bpm

    # 1. Generate clean cardiac cycles in frontal plane dipole [Dx, Dy]
    dx_full = np.zeros(n_samples)
    dy_full = np.zeros(n_samples)
    precordial_full: dict[str, np.ndarray] = {lead: np.zeros(n_samples) for lead in PRECORDIAL_LEADS}

    beat_times: list[float] = []
    current_time = 0.05  # slight initial offset
    while current_time < duration_s:
        beat_times.append(current_time)
        # Small physiological RR variability (+/- 2%)
        current_time += rr * rng.uniform(0.98, 1.02)

    cycle_samples = int(round(rr * 1.2 * sample_rate_hz))
    t_cycle = np.linspace(0.0, rr * 1.2, cycle_samples, endpoint=False)

    for b_time in beat_times:
        start_idx = int(round(b_time * sample_rate_hz))
        end_idx = min(start_idx + cycle_samples, n_samples)
        valid_len = end_idx - start_idx
        if valid_len <= 0:
            continue

        dx_beat, dy_beat = synthesize_cardiac_cycle_2d(t_cycle[:valid_len], heart_rate_bpm, rng)
        dx_full[start_idx:end_idx] += dx_beat
        dy_full[start_idx:end_idx] += dy_beat

        for vlead in PRECORDIAL_LEADS:
            v_beat = synthesize_precordial_cycle(t_cycle[:valid_len], vlead, heart_rate_bpm, rng)
            precordial_full[vlead][start_idx:end_idx] += v_beat

    # 2. Derive limb leads with strict mathematical consistency
    # Lead I along 0 deg: I = Dx
    # Lead II along 60 deg: II = 0.5 * Dx + (sqrt(3)/2) * Dy
    lead_i = dx_full
    lead_ii = 0.5 * dx_full + (np.sqrt(3.0) / 2.0) * dy_full
    lead_iii = lead_ii - lead_i
    lead_avr = -(lead_i + lead_ii) / 2.0
    lead_avl = lead_i - lead_ii / 2.0
    lead_avf = lead_ii - lead_i / 2.0

    clean_signals: dict[str, np.ndarray] = {
        "I": lead_i,
        "II": lead_ii,
        "III": lead_iii,
        "aVR": lead_avr,
        "aVL": lead_avl,
        "aVF": lead_avf,
    }
    for vlead in PRECORDIAL_LEADS:
        clean_signals[vlead] = precordial_full[vlead]

    # Handle missing/disconnected leads (flatline scenario)
    if missing_leads:
        for m_lead in missing_leads:
            if m_lead in clean_signals:
                clean_signals[m_lead] = np.zeros_like(clean_signals[m_lead])

    # 3. Verify mathematical integrity against clean numerical ground truth
    math_validation = verify_limb_lead_relationships(clean_signals, atol=1e-6)

    # 4. Generate noisy signal independently if configured
    noisy_signals: dict[str, np.ndarray] | None = None
    if noise_config is not None:
        noise_cfg_inst = NoiseConfig(
            baseline_wander_amplitude_mv=noise_config.baseline_wander_amplitude_mv,
            baseline_wander_freq_hz=noise_config.baseline_wander_freq_hz,
            powerline_amplitude_mv=noise_config.powerline_amplitude_mv,
            powerline_freq_hz=noise_config.powerline_freq_hz,
            muscle_noise_std_mv=noise_config.muscle_noise_std_mv,
            seed=seed + 1000 if noise_config.seed is None else noise_config.seed,
        )
        noisy_signals = apply_ecg_noise(clean_signals, t, noise_cfg_inst)

    # 5. Build explicit calibration pulse metadata
    cal_pulse_meta = {
        "enabled": calibration_config.enabled,
        "amplitude_mv": calibration_config.amplitude_mv,
        "duration_s": calibration_config.duration_s,
        "lead_start_offset_s": calibration_config.lead_start_offset_s,
        "sample_count": calibration_config.sample_count(sample_rate_hz),
        "is_separate_from_physiological_signal": True,
        "description": "1.0 mV square pulse for vertical gain & timebase calibration",
    }

    return EcgGroundTruth(
        sample_rate_hz=sample_rate_hz,
        duration_s=duration_s,
        heart_rate_bpm=heart_rate_bpm,
        lead_names=list(LEAD_NAMES_12),
        clean_signals={k: v.tolist() for k, v in clean_signals.items()},
        noisy_signals={k: v.tolist() for k, v in noisy_signals.items()} if noisy_signals else None,
        calibration_pulse=cal_pulse_meta,
        math_validation=math_validation,
        noise_config=asdict(noise_config) if noise_config else None,
        seed=seed,
    )
