"""D. Fusion contract. A combined result exists ONLY if every prerequisite holds; otherwise the result says why not.

Prerequisites (all required): ECG embedding available + CTMT embedding available + both belong to the SAME
pseudonymous patient/encounter + dimensions match the fusion head + the head is registered, clinically validated
and approved + clinical predictions are enabled by configuration. Missing modalities are never zero-filled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app.ml_contracts.common import Availability, ContractError, EncounterRef, ModelInfo, ValidationStatus
from app.ml_contracts.ctmt_encoder import CtmtEncoding
from app.ml_contracts.ecg_encoder import EcgEncoding


class FusionHead(Protocol):
    info: ModelInfo
    ecg_dim: int
    ctmt_dim: int

    def predict(self, ecg: np.ndarray, ctmt: np.ndarray) -> object: ...


@dataclass(frozen=True)
class FusionResult:
    availability: Availability
    encounter: EncounterRef
    modality_mask: dict[str, bool]               # which modalities were genuinely present
    prediction: object | None = None             # None unless every prerequisite holds
    reasons: tuple[str, ...] = field(default_factory=tuple)
    model: ModelInfo | None = None


def fuse(encounter: EncounterRef, ecg: EcgEncoding | None, ctmt: CtmtEncoding | None, head: FusionHead | None,
         *, clinical_predictions_enabled: bool) -> FusionResult:
    has_ecg = ecg is not None and ecg.availability == Availability.available and ecg.embedding is not None
    has_ctmt = ctmt is not None and ctmt.availability == Availability.available and ctmt.embedding is not None
    mask = {"ecg": has_ecg, "ctmt": has_ctmt}
    reasons: list[str] = []
    if not has_ecg:
        reasons.append("ecg_embedding_unavailable")
    if not has_ctmt:
        reasons.append("ctmt_embedding_unavailable")
    if reasons:
        return FusionResult(Availability.unavailable_no_input, encounter, mask, reasons=tuple(reasons))
    assert ecg is not None and ctmt is not None
    if ecg.encounter != encounter or ctmt.encounter != encounter:
        return FusionResult(Availability.invalid_input, encounter, mask, reasons=("encounter_mismatch",))
    if head is None:
        return FusionResult(Availability.unavailable_no_model, encounter, mask, reasons=("no_fusion_head_registered",))
    if ecg.embedding.shape != (head.ecg_dim,) or ctmt.embedding.shape != (head.ctmt_dim,):  # type: ignore[union-attr]
        return FusionResult(Availability.invalid_input, encounter, mask, reasons=("embedding_dimension_incompatible_with_head",),
                            model=head.info)
    if head.info.validation_status != ValidationStatus.clinically_validated or not head.info.clinical_use_approved:
        return FusionResult(Availability.disabled, encounter, mask, reasons=("fusion_head_not_clinically_validated_and_approved",),
                            model=head.info)
    if not clinical_predictions_enabled:
        return FusionResult(Availability.disabled, encounter, mask, reasons=("clinical_predictions_disabled",), model=head.info)
    return FusionResult(Availability.available, encounter, mask,
                        prediction=head.predict(ecg.embedding, ctmt.embedding), model=head.info)  # type: ignore[arg-type]


def assert_head_consistent(head: FusionHead) -> None:
    if head.ecg_dim < 1 or head.ctmt_dim < 1:
        raise ContractError("fusion head dimensions must be positive")


class ConcatenationFusionHead:
    """Concatenation fusion head implementing FusionHead protocol with linear/MLP projection."""

    def __init__(
        self,
        info: ModelInfo,
        ecg_dim: int,
        ctmt_dim: int,
        weights: np.ndarray | None = None,
        bias: np.ndarray | None = None,
        n_classes: int = 5,
    ) -> None:
        if ecg_dim < 1 or ctmt_dim < 1:
            raise ContractError("embedding dimensions must be positive")
        self.info = info
        self.ecg_dim = ecg_dim
        self.ctmt_dim = ctmt_dim
        self.joint_dim = ecg_dim + ctmt_dim
        self.n_classes = n_classes
        if weights is not None:
            w = np.asarray(weights, dtype=np.float32)
            if w.shape != (self.joint_dim, n_classes):
                raise ContractError(f"weights shape must be ({self.joint_dim}, {n_classes})")
            self.weights = w
        else:
            self.weights = np.zeros((self.joint_dim, n_classes), dtype=np.float32)
        if bias is not None:
            b = np.asarray(bias, dtype=np.float32)
            if b.shape != (n_classes,):
                raise ContractError(f"bias shape must be ({n_classes},)")
            self.bias = b
        else:
            self.bias = np.zeros((n_classes,), dtype=np.float32)

    def predict(self, ecg: np.ndarray, ctmt: np.ndarray) -> np.ndarray:
        if ecg.shape != (self.ecg_dim,) or ctmt.shape != (self.ctmt_dim,):
            raise ContractError("Input embedding dimensions do not match head specification")
        joint = np.concatenate([ecg, ctmt])
        logits = np.dot(joint, self.weights) + self.bias
        return 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))


class GatedFusionHead:
    """Gated multimodal fusion head with learnable or specified cross-modality gating."""

    def __init__(
        self,
        info: ModelInfo,
        ecg_dim: int,
        ctmt_dim: int,
        gate_weight: float = 0.5,
        n_classes: int = 5,
    ) -> None:
        if ecg_dim < 1 or ctmt_dim < 1:
            raise ContractError("embedding dimensions must be positive")
        if not (0.0 <= gate_weight <= 1.0):
            raise ContractError("gate_weight must be in [0.0, 1.0]")
        self.info = info
        self.ecg_dim = ecg_dim
        self.ctmt_dim = ctmt_dim
        self.gate_weight = gate_weight
        self.n_classes = n_classes

    def predict(self, ecg: np.ndarray, ctmt: np.ndarray) -> np.ndarray:
        if ecg.shape != (self.ecg_dim,) or ctmt.shape != (self.ctmt_dim,):
            raise ContractError("Input embedding dimensions do not match head specification")
        norm_ecg = ecg / (np.linalg.norm(ecg) + 1e-8)
        norm_ctmt = ctmt / (np.linalg.norm(ctmt) + 1e-8)
        val_ecg = float(np.mean(norm_ecg))
        val_ctmt = float(np.mean(norm_ctmt))
        combined_val = self.gate_weight * val_ecg + (1.0 - self.gate_weight) * val_ctmt
        prob = 1.0 / (1.0 + np.exp(-combined_val))
        return np.full((self.n_classes,), float(prob), dtype=np.float32)


def fuse_research(
    encounter: EncounterRef,
    ecg: EcgEncoding | None,
    ctmt: CtmtEncoding | None,
    head: FusionHead | None,
    *,
    allow_unimodal_fallback: bool = False,
) -> FusionResult:
    """Research fusion evaluator supporting missing-modality tracking and unimodal fallback."""
    has_ecg = ecg is not None and ecg.availability == Availability.available and ecg.embedding is not None
    has_ctmt = ctmt is not None and ctmt.availability == Availability.available and ctmt.embedding is not None
    mask = {"ecg": has_ecg, "ctmt": has_ctmt}

    if not has_ecg and not has_ctmt:
        return FusionResult(Availability.unavailable_no_input, encounter, mask, reasons=("both_modalities_unavailable",))

    if has_ecg and has_ctmt:
        if ecg.encounter != encounter or ctmt.encounter != encounter:
            return FusionResult(Availability.invalid_input, encounter, mask, reasons=("encounter_mismatch",))
        if head is None:
            return FusionResult(Availability.unavailable_no_model, encounter, mask, reasons=("no_fusion_head_registered",))
        if ecg.embedding.shape != (head.ecg_dim,) or ctmt.embedding.shape != (head.ctmt_dim,):
            return FusionResult(
                Availability.invalid_input,
                encounter,
                mask,
                reasons=("embedding_dimension_incompatible_with_head",),
                model=head.info,
            )
        return FusionResult(Availability.available, encounter, mask, prediction=head.predict(ecg.embedding, ctmt.embedding), model=head.info)

    if not allow_unimodal_fallback:
        missing = "ctmt_embedding_unavailable" if has_ecg else "ecg_embedding_unavailable"
        return FusionResult(Availability.unavailable_no_input, encounter, mask, reasons=(missing,))

    present_modality = "ecg" if has_ecg else "ctmt"
    return FusionResult(
        Availability.available,
        encounter,
        mask,
        prediction={"research_fallback": present_modality},
        reasons=(f"unimodal_{present_modality}_fallback",),
        model=head.info if head else None,
    )
