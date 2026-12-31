"""C. CTMT encoder contract: ordered stage crops (variable count) -> shared 2-D backbone -> sequence aggregator.

An ImageNet-pretrained backbone yields generic image features, NOT CTMT-trained diagnostic representations;
this module only fixes the interfaces, order/traceability and missing-stage handling.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app.ml_contracts.common import Availability, ContractError, EncounterRef, ModelInfo


class StageStatus(str, enum.Enum):
    ok = "ok"
    missing = "missing"          # expected stage with no crop
    unreadable = "unreadable"    # crop exists but failed quality checks
    uncertain = "uncertain"      # page/phase not confidently identified


@dataclass(frozen=True)
class StageCrop:
    stage_index: int             # position in the VERIFIED order (0-based); never inferred from page order alone
    page_number: int             # original page number (traceability)
    source_doc_id: str
    status: StageStatus
    phase_name: str | None = None
    image: np.ndarray | None = None   # HxW or HxWxC uint8

    def usable(self) -> bool:
        return self.status == StageStatus.ok and self.image is not None and self.image.size > 0


@dataclass(frozen=True)
class StageSequence:
    encounter: EncounterRef
    stages: tuple[StageCrop, ...]
    order_basis: str             # "phase_labels" | "unverified" (see paired manifest); unverified order is refused

    def __post_init__(self) -> None:
        idx = [s.stage_index for s in self.stages]
        if idx != sorted(idx) or len(set(idx)) != len(idx):
            raise ContractError("stage_index must be strictly increasing and unique")
        if any(s.stage_index < 0 or s.page_number < 1 for s in self.stages):
            raise ContractError("stage_index >= 0 and page_number >= 1 required")


class StageBackbone(Protocol):
    feature_dim: int

    def extract(self, images: list[np.ndarray]) -> np.ndarray: ...   # -> (n, feature_dim); SAME backbone for every stage


class SequenceAggregator(Protocol):
    output_dim: int

    def aggregate(self, features: np.ndarray, mask: np.ndarray) -> np.ndarray: ...  # (n,d),(n,) bool -> (output_dim,)


class MaskedMeanAggregator:
    """Order-insensitive placeholder aggregator (not a BiLSTM): useful for plumbing tests and as a baseline."""

    def __init__(self, dim: int) -> None:
        self.output_dim = dim

    def aggregate(self, features: np.ndarray, mask: np.ndarray) -> np.ndarray:
        if not mask.any():
            raise ContractError("aggregate called with no valid stages")
        return features[mask].mean(axis=0)


@dataclass(frozen=True)
class CtmtEncoding:
    availability: Availability
    encounter: EncounterRef | None = None
    embedding: np.ndarray | None = None
    stage_trace: tuple[tuple[int, int, str], ...] = ()    # (stage_index, original page, status) for EVERY stage, used or not
    n_used: int = 0
    n_excluded: int = 0
    reasons: tuple[str, ...] = field(default_factory=tuple)
    model: ModelInfo | None = None


class CtmtEncoder:
    def __init__(self, info: ModelInfo, backbone: StageBackbone | None, aggregator: SequenceAggregator | None,
                 min_stages: int = 1) -> None:
        self.info, self._bb, self._agg, self._min = info, backbone, aggregator, min_stages
        if min_stages < 1:
            raise ContractError("min_stages >= 1")

    def encode(self, seq: StageSequence) -> CtmtEncoding:
        trace = tuple((s.stage_index, s.page_number, s.status.value) for s in seq.stages)
        if self._bb is None or self._agg is None:
            return CtmtEncoding(Availability.unavailable_no_model, seq.encounter, stage_trace=trace,
                                reasons=("no_stage_backbone_or_aggregator_registered",), model=self.info)
        if seq.order_basis != "phase_labels":
            return CtmtEncoding(Availability.invalid_input, seq.encounter, stage_trace=trace,
                                reasons=("stage_order_not_verified",), model=self.info)
        mask = np.array([s.usable() for s in seq.stages], dtype=bool)
        if int(mask.sum()) < self._min:
            return CtmtEncoding(Availability.unavailable_no_input, seq.encounter, stage_trace=trace,
                                n_excluded=len(seq.stages), reasons=(f"fewer_than_{self._min}_usable_stages",), model=self.info)
        used = int(mask.sum())
        out = np.asarray(self._bb.extract([s.image for s in seq.stages if s.usable()]), dtype=np.float32)
        if out.shape != (used, self._bb.feature_dim) or not np.isfinite(out).all():
            raise ContractError("backbone output must be finite with shape (n_usable_stages, feature_dim)")
        # Rows of unusable stages are padding only; the aggregator MUST honour `mask` (e.g. packed/masked sequences).
        feats = np.zeros((len(seq.stages), self._bb.feature_dim), dtype=np.float32)
        feats[mask] = out
        emb = np.asarray(self._agg.aggregate(feats, mask))
        if emb.shape != (self._agg.output_dim,) or not np.isfinite(emb).all():
            raise ContractError("aggregator output contradicts output_dim or is non-finite")
        return CtmtEncoding(Availability.available, seq.encounter, emb, trace, used, len(seq.stages) - used, (), self.info)
