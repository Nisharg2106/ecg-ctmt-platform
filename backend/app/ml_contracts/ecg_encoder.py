"""B. ECG encoder contract: digital 1-D waveforms only. Report IMAGES are a different input type and are refused."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app.ml_contracts.common import Availability, ContractError, EncounterRef, ModelInfo


@dataclass(frozen=True)
class EcgInputSpec:
    """What a specific encoder requires. Values come from the model's documentation after it is evaluated;
    there are deliberately NO defaults here (an unevaluated model has no known requirements)."""
    n_leads: int
    lead_names: tuple[str, ...]
    sampling_rate_hz: float
    min_seconds: float
    max_seconds: float
    units: str = "mV"
    normalisation: str = ""                      # e.g. name of the preprocessing the model was trained with

    def __post_init__(self) -> None:
        if self.n_leads != len(self.lead_names) or self.n_leads < 1:
            raise ContractError("n_leads must equal len(lead_names)")
        if not (0 < self.min_seconds <= self.max_seconds) or self.sampling_rate_hz <= 0:
            raise ContractError("invalid duration / sampling-rate bounds")


@dataclass(frozen=True)
class EcgWaveformInput:
    signal: np.ndarray                           # shape (n_leads, n_samples), float
    sampling_rate_hz: float
    lead_names: tuple[str, ...]
    encounter: EncounterRef
    source_reference: str = ""                   # e.g. "<doc_hash>:<record>", for traceability

    def validate(self, spec: EcgInputSpec) -> list[str]:
        p: list[str] = []
        s = self.signal
        if s.ndim != 2:
            return ["signal must be 2-D (leads x samples)"]
        if s.shape[0] != spec.n_leads:
            p.append(f"expected {spec.n_leads} leads, got {s.shape[0]}")
        if tuple(self.lead_names) != spec.lead_names:
            p.append("lead order/names differ from the model's required order")
        if abs(self.sampling_rate_hz - spec.sampling_rate_hz) > 1e-6:
            p.append(f"sampling rate must be {spec.sampling_rate_hz} Hz (resample explicitly before encoding)")
        secs = s.shape[1] / self.sampling_rate_hz if self.sampling_rate_hz > 0 else 0.0
        if not (spec.min_seconds <= secs <= spec.max_seconds):
            p.append(f"duration {secs:.2f}s outside [{spec.min_seconds}, {spec.max_seconds}]s")
        if not np.issubdtype(s.dtype, np.floating):
            p.append("signal must be floating point")
        elif not np.isfinite(s).all():
            p.append("signal contains NaN/inf")
        return p


@dataclass(frozen=True)
class EcgReportImageInput:
    """A scanned/photographed ECG report page. It is NOT a waveform and cannot be given to a waveform encoder."""
    image: np.ndarray
    encounter: EncounterRef
    digitisation_method: str | None = None       # a digitised trace is an approximation, never an original waveform


@dataclass(frozen=True)
class EcgEncoding:
    availability: Availability
    encounter: EncounterRef | None = None
    embedding: np.ndarray | None = None          # shape (dim,)
    reasons: tuple[str, ...] = field(default_factory=tuple)
    model: ModelInfo | None = None


class EcgEncoder(Protocol):
    info: ModelInfo
    spec: EcgInputSpec | None

    def encode(self, x: EcgWaveformInput | EcgReportImageInput) -> EcgEncoding: ...


class UnavailableEcgEncoder:
    """Default until a waveform encoder is evaluated (license, weights, preprocessing, hardware) and registered."""
    spec = None

    def __init__(self, reason: str = "no_compatible_waveform_encoder_registered") -> None:
        self.info = ModelInfo(name="ecg_encoder", version="none", input_contract="digital 12-lead waveform")
        self._reason = reason

    def encode(self, x: EcgWaveformInput | EcgReportImageInput) -> EcgEncoding:
        if isinstance(x, EcgReportImageInput):
            return EcgEncoding(Availability.unsupported_input, x.encounter,
                               reasons=("report_image_is_not_a_waveform",), model=self.info)
        return EcgEncoding(Availability.unavailable_no_model, x.encounter, reasons=(self._reason,), model=self.info)


class WaveformEncoder:
    """Validating wrapper for a real backend: callable(np.ndarray (leads, samples)) -> np.ndarray (dim,)."""

    def __init__(self, info: ModelInfo, spec: EcgInputSpec, backend) -> None:
        if info.output_dim is None or info.output_dim < 1:
            raise ContractError("ModelInfo.output_dim must be declared")
        self.info, self.spec, self._backend = info, spec, backend

    def encode(self, x: EcgWaveformInput | EcgReportImageInput) -> EcgEncoding:
        if isinstance(x, EcgReportImageInput):
            return EcgEncoding(Availability.unsupported_input, x.encounter,
                               reasons=("report_image_is_not_a_waveform",), model=self.info)
        problems = x.validate(self.spec)
        if problems:
            return EcgEncoding(Availability.invalid_input, x.encounter, reasons=tuple(problems), model=self.info)
        emb = np.asarray(self._backend(x.signal))
        if emb.shape != (self.info.output_dim,) or not np.isfinite(emb).all():
            raise ContractError("backend output contradicts declared output_dim or is non-finite")
        return EcgEncoding(Availability.available, x.encounter, emb, (), self.info)


STANDARD_12_LEADS: tuple[str, ...] = ("I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6")


def create_standard_ecg_spec(
    sampling_rate_hz: float = 500.0,
    min_seconds: float = 5.0,
    max_seconds: float = 12.0,
    lead_names: tuple[str, ...] = STANDARD_12_LEADS,
) -> EcgInputSpec:
    """Standard 12-lead ECG waveform input specification matching the digitization target."""
    return EcgInputSpec(
        n_leads=len(lead_names),
        lead_names=lead_names,
        sampling_rate_hz=sampling_rate_hz,
        min_seconds=min_seconds,
        max_seconds=max_seconds,
        units="mV",
        normalisation="z_score_per_lead",
    )
