"""E. Model registry: metadata + checksum verification. Ships EMPTY: no model has been evaluated or approved."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from app.ml_contracts.common import Availability, ContractError, ModelInfo, ValidationStatus

REQUIRED = ("name", "version", "license", "input_contract", "preprocessing_version", "validation_status")


@dataclass(frozen=True)
class RegisteredModel:
    info: ModelInfo
    weights_path: Path | None
    availability: Availability
    reasons: tuple[str, ...] = ()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_registry(path: Path, weights_root: Path | None = None) -> dict[str, RegisteredModel]:
    """Raises ContractError for a malformed registry; a model whose weights are missing/corrupt is returned as unavailable."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ContractError("model registry is missing or not valid JSON") from None
    if not isinstance(raw, dict) or raw.get("schema_version") != "model-registry/1" or not isinstance(raw.get("models"), list):
        raise ContractError("model registry must have schema_version 'model-registry/1' and a 'models' list")
    out: dict[str, RegisteredModel] = {}
    for i, m in enumerate(raw["models"]):
        missing = [k for k in REQUIRED if not (isinstance(m, dict) and m.get(k))]
        if missing:
            raise ContractError(f"model entry {i} missing required field(s): {missing}")
        try:
            status = ValidationStatus(m["validation_status"])
        except ValueError:
            raise ContractError(f"model entry {i}: unknown validation_status") from None
        approved = bool(m.get("clinical_use_approved", False))
        if approved and status != ValidationStatus.clinically_validated:
            raise ContractError(f"model entry {i}: clinical_use_approved requires validation_status 'clinically_validated'")
        key = f'{m["name"]}@{m["version"]}'
        if key in out:
            raise ContractError(f"duplicate registry entry {key}")
        info = ModelInfo(m["name"], m["version"], m.get("sha256"), m["license"], m["preprocessing_version"], m["input_contract"],
                         m.get("output_dim"), m.get("training_data_ref"), status, approved)
        wp = (weights_root or path.parent) / m["weights_file"] if m.get("weights_file") else None
        if wp is None:
            out[key] = RegisteredModel(info, None, Availability.unavailable_no_model, ("no_weights_declared",))
        elif not wp.is_file():
            out[key] = RegisteredModel(info, wp, Availability.unavailable_no_model, ("weights_file_missing",))
        elif not m.get("sha256") or _sha256(wp) != m["sha256"]:
            out[key] = RegisteredModel(info, wp, Availability.unavailable_no_model, ("weights_checksum_mismatch_or_undeclared",))
        else:
            out[key] = RegisteredModel(info, wp, Availability.available)
    return out
