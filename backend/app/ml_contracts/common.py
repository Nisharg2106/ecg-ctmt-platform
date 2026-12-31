from __future__ import annotations

import enum
from dataclasses import dataclass, field


class ContractError(ValueError):
    """Raised for programmer/configuration errors (e.g. an encoder whose output dimension contradicts its metadata)."""


class Availability(str, enum.Enum):
    available = "available"
    unavailable_no_model = "unavailable_no_model"      # no registered/validated encoder or weights
    unavailable_no_input = "unavailable_no_input"      # required input absent or unusable
    unsupported_input = "unsupported_input"            # input kind is incompatible (e.g. report image for a waveform model)
    invalid_input = "invalid_input"                    # input present but violates the contract
    disabled = "disabled"                              # blocked by policy (clinical predictions disabled / not approved)


class ValidationStatus(str, enum.Enum):
    unvalidated = "unvalidated"
    development_validated = "development_validated"    # evaluated on development data only
    clinically_validated = "clinically_validated"      # approved external/clinical validation (none exist yet)


@dataclass(frozen=True)
class ModelInfo:
    """Traceability metadata recorded with every result."""
    name: str
    version: str
    sha256: str | None = None                  # checksum of the weights file, if any
    license: str | None = None
    preprocessing_version: str | None = None
    input_contract: str = ""
    output_dim: int | None = None
    training_data_ref: str | None = None
    validation_status: ValidationStatus = ValidationStatus.unvalidated
    clinical_use_approved: bool = False


@dataclass(frozen=True)
class EncounterRef:
    """Pseudonymous identity an encoding belongs to; fusion only combines encodings with the SAME ref."""
    pseudo_patient_id: str
    encounter_id: str


@dataclass(frozen=True)
class Result:
    availability: Availability
    reasons: tuple[str, ...] = field(default_factory=tuple)
