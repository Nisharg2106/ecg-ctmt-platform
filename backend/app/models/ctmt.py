import uuid

from sqlalchemy import ARRAY, Enum, Float, ForeignKey, Integer
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import PhaseName


class TmtStageMeasurement(Base):
    """One row per exercise phase, parsed from the tmt_summary_table document (§7.5).

    [EVIDENCE-2] (structural review of multiple real vendor bundles, no
    patient data retained — see §20 item 9): added pvc_count, target_hr_pct,
    and st_level_by_lead. Real summary tables print a PVC (premature
    ventricular contraction) count per phase, and a target-HR percentage
    is printed per phase on the median-capture pages. Some vendors report
    ST-level for all 12 leads (not just II/V1/V5) — st_level_by_lead is a
    superset store for that case; the three dedicated columns are kept for
    the common 3-lead-summary case and backward compatibility.
    """

    __tablename__ = "tmt_stage_measurements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False)
    phase_name: Mapped[PhaseName] = mapped_column(Enum(PhaseName, name="phase_name"))
    total_time: Mapped[str | None] = mapped_column(nullable=True)
    stage_time: Mapped[str | None] = mapped_column(nullable=True)
    speed_kmh: Mapped[float | None] = mapped_column(Float, nullable=True)  # n/a for non-exercise phases
    grade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    heart_rate_bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bp_systolic: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bp_diastolic: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpp_x100: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_level_lead_ii_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_level_lead_v1_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_level_lead_v5_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_level_by_lead: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # [EVIDENCE-2]: all-12-lead superset
    mets: Mapped[float | None] = mapped_column(Float, nullable=True)
    pvc_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # [EVIDENCE-2]
    target_hr_pct: Mapped[float | None] = mapped_column(Float, nullable=True)  # [EVIDENCE-2]: "Trgt HR: x% of 170"
    field_confidence: Mapped[float] = mapped_column(Float, nullable=False)


class TmtMedianCapture(Base):
    """One row per per-phase linked-median image (§7.5)."""

    __tablename__ = "tmt_median_captures"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("upload_documents.id"), nullable=False
    )
    phase_name: Mapped[PhaseName] = mapped_column(Enum(PhaseName, name="phase_name"))
    digitized_signal_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    st_deviation_by_lead: Mapped[dict] = mapped_column(JSONB, default=dict)
    linked_to_tmt_stage_measurement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tmt_stage_measurements.id"), nullable=True
    )
