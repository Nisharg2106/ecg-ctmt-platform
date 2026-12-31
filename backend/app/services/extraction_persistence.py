"""Phase 11 Stage D transactional persistence for Stage B ECG and Stage C CTMT runs.

Key invariants:
1. Authoritative ownership: `upload_id` is derived from `PdfManifestPage -> PdfProcessingJob -> Upload`.
2. Run-scoped artifact keys: every deliberate rerun uses a new `extraction_id` and new artifact keys,
   promoting the new run to `is_current=True` only after both artifact writes and DB inserts succeed.
3. Idempotent retry: when `rerun=False`, an existing `is_current=True` run is reused without
   duplicating rows or overwriting artifacts.
4. Review immutability: once `locked_by_review_id` is set, the reviewed run and its child rows/artifacts
   cannot be modified or overwritten.
"""
from __future__ import annotations

import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import numpy as np

import numpy as np
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.uploads import Upload

STAGE_B_EXTRACTOR_VERSION = "stage_b_v1"
STAGE_C_EXTRACTOR_VERSION = "stage_c_alpha_v1"
STAGE_C_GEMINI_ADX_EXTRACTOR_VERSION = "stage_c_gemini_adx_v2"
STAGE_C_RMS_VEGA_201_EXTRACTOR_VERSION = "stage_c_rms_vega_201_v1"
STAGE_C_GE_CARDIOSOFT_EXTRACTOR_VERSION = "stage_c_ge_cardiosoft_v1"


def stage_c_extractor_version_for_template(template_name: str) -> str:
    if template_name == "gemini_adx":
        return STAGE_C_GEMINI_ADX_EXTRACTOR_VERSION
    if template_name == "rms_vega_201":
        return STAGE_C_RMS_VEGA_201_EXTRACTOR_VERSION
    if template_name == "ge_cardiosoft":
        return STAGE_C_GE_CARDIOSOFT_EXTRACTOR_VERSION
    return STAGE_C_EXTRACTOR_VERSION


class ReviewedExtractionLockedError(RuntimeError):
    """Raised if code attempts to mutate a clinician-reviewed extraction run."""


class StaleOperationError(RuntimeError):
    """Raised when a delayed retry of an incomplete operation arrives after a newer run became current."""


class ArtifactWriter(Protocol):
    def write_bytes(self, key: str, data: bytes) -> str: ...


class StorageArtifactWriter:
    """Writes run-scoped Stage B/C artifacts to object storage via storage_service.put_object."""

    def __init__(self, bucket: str) -> None:
        self.bucket = bucket

    def write_bytes(self, key: str, data: bytes) -> str:
        from app.services.storage_service import put_object

        return put_object(self.bucket, key, data)


class LocalDirectoryArtifactWriter:
    """Writes run-scoped artifacts under a local root directory without overwriting."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root = Path(root_dir)

    def write_bytes(self, key: str, data: bytes) -> str:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as fh:
            fh.write(data)
        return str(target)


def compute_extraction_snapshot_id(
    stage_b_ids: list[uuid.UUID | str],
    stage_c_ids: list[uuid.UUID | str],
) -> str | None:
    """Return a deterministic snapshot ID for a set of Stage B/C run IDs, or None if empty."""
    if not stage_b_ids and not stage_c_ids:
        return None
    payload = {
        "b": sorted(str(x) for x in stage_b_ids),
        "c": sorted(str(x) for x in stage_c_ids),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def stage_b_artifact_keys(
    upload_id: uuid.UUID,
    pdf_manifest_page_id: uuid.UUID,
    extraction_id: uuid.UUID,
) -> tuple[str, str]:
    prefix = f"stage_b/{upload_id}/{pdf_manifest_page_id}/{extraction_id}"
    return f"{prefix}_report.json", f"{prefix}_waveforms.npz"


def stage_c_artifact_key(
    upload_id: uuid.UUID,
    job_id: uuid.UUID,
    extraction_id: uuid.UUID,
) -> str:
    return f"stage_c/{upload_id}/{job_id}/{extraction_id}_report.json"


def _serialize_stage_b_artifacts(result: Any) -> tuple[bytes, bytes]:
    report_dict = result.to_dict()
    for ld in report_dict.get("leads", {}).values():
        ld.pop("time_seconds", None)
        ld.pop("voltage_mv", None)
        ld.pop("raw_x_pixels", None)
        ld.pop("raw_y_pixels", None)
    json_bytes = json.dumps(report_dict, indent=2).encode("utf-8")

    npz_payload: dict[str, np.ndarray] = {}
    for lead_name, lw in result.leads.items():
        if lw.is_calibrated and lw.voltage_mv is not None and lw.time_seconds is not None:
            npz_payload[f"{lead_name}_time_s"] = np.asarray(lw.time_seconds, dtype=np.float32)
            npz_payload[f"{lead_name}_voltage_mv"] = np.asarray(lw.voltage_mv, dtype=np.float32)
        else:
            npz_payload[f"{lead_name}_raw_x_px"] = np.asarray(lw.raw_x_pixels, dtype=np.int32)
            npz_payload[f"{lead_name}_raw_y_px"] = np.asarray(lw.raw_y_pixels, dtype=np.float32)

    buf = io.BytesIO()
    np.savez_compressed(buf, **npz_payload)
    return json_bytes, buf.getvalue()


def map_lead_box_to_preview_normalized(
    lead_box: tuple[int, int, int, int] | None,
    *,
    grid_details: dict[str, Any] | None,
    layout_value: str,
    preview_rotation_cw_deg: int = 0,
    crop_offset_xy: tuple[int, int] = (0, 0),
) -> dict[str, float] | None:
    """Map Stage B lead_box (after rotation/deskew/crop) onto normalized [0, 1] upright preview coords.

    Returns None when the mapping cannot be verified (e.g. unknown or composite_2strip layouts,
    ambiguous orientation, missing original shape, or degenerate box).
    """
    if lead_box is None or len(lead_box) != 4:
        return None
    if layout_value in ("unknown", "composite_2strip"):
        return None
    details = grid_details or {}
    if details.get("orientation_ambiguous"):
        return None
    orig_shape = details.get("original_image_shape")
    if not orig_shape or len(orig_shape) != 2:
        return None
    h_orig, w_orig = int(orig_shape[0]), int(orig_shape[1])
    if h_orig <= 0 or w_orig <= 0:
        return None

    x0, y0, x1, y1 = (float(lead_box[0]), float(lead_box[1]), float(lead_box[2]), float(lead_box[3]))
    if x1 <= x0 or y1 <= y0:
        return None

    rot_cw = int(details.get("detected_rotation_cw_deg", 0)) % 360
    if rot_cw not in (0, 90, 270):
        return None
    h_rot, w_rot = (w_orig, h_orig) if rot_cw in (90, 270) else (h_orig, w_orig)

    # 1. Invert deskew (if applied) around rotated-image center
    skew_deg = float(details.get("detected_skew_deg", 0.0) or 0.0)
    corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)
    if abs(skew_deg) >= 0.2:
        import cv2

        mat_inv = cv2.getRotationMatrix2D((w_rot / 2.0, h_rot / 2.0), -skew_deg, 1.0)
        ones = np.ones((4, 1), dtype=np.float64)
        corners = (mat_inv @ np.hstack([corners, ones]).T).T

    rx0, ry0 = float(np.min(corners[:, 0])), float(np.min(corners[:, 1]))
    rx1, ry1 = float(np.max(corners[:, 0])), float(np.max(corners[:, 1]))

    # 2. Invert Stage B clockwise rotation back to original unrotated page coordinates
    if rot_cw == 0:
        ox0, oy0, ox1, oy1 = rx0, ry0, rx1, ry1
    elif rot_cw == 90:
        ox0, oy0, ox1, oy1 = ry0, h_orig - rx1, ry1, h_orig - rx0
    else:  # 270 CW
        ox0, oy0, ox1, oy1 = w_orig - ry1, rx0, w_orig - ry0, rx1

    cx, cy = crop_offset_xy
    ox0 = max(0.0, min(float(w_orig), ox0 + cx))
    ox1 = max(0.0, min(float(w_orig), ox1 + cx))
    oy0 = max(0.0, min(float(h_orig), oy0 + cy))
    oy1 = max(0.0, min(float(h_orig), oy1 + cy))
    if ox1 <= ox0 or oy1 <= oy0:
        return None

    # Normalize on original unrotated page [0, 1]
    nx0, ny0, nx1, ny1 = ox0 / w_orig, oy0 / h_orig, ox1 / w_orig, oy1 / h_orig

    # 3. Forward-rotate onto the upright Stage A preview image (preview_uri)
    prev_rot = int(preview_rotation_cw_deg or 0) % 360
    if prev_rot == 90:
        px0, py0, px1, py1 = 1.0 - ny1, nx0, 1.0 - ny0, nx1
    elif prev_rot == 180:
        px0, py0, px1, py1 = 1.0 - nx1, 1.0 - ny1, 1.0 - nx0, 1.0 - ny0
    elif prev_rot == 270:
        px0, py0, px1, py1 = ny0, 1.0 - nx1, ny1, 1.0 - nx0
    else:
        px0, py0, px1, py1 = nx0, ny0, nx1, ny1

    px0 = max(0.0, min(1.0, px0))
    px1 = max(0.0, min(1.0, px1))
    py0 = max(0.0, min(1.0, py0))
    py1 = max(0.0, min(1.0, py1))
    if px1 <= px0 or py1 <= py0:
        return None

    return {
        "x0": round(px0, 5),
        "y0": round(py0, 5),
        "x1": round(px1, 5),
        "y1": round(py1, 5),
    }


async def persist_stage_b_extraction(
    session: AsyncSession,
    *,
    pdf_manifest_page_id: uuid.UUID,
    result: Any,
    artifact_writer: ArtifactWriter,
    expected_upload_id: uuid.UUID | None = None,
    extractor_version: str = STAGE_B_EXTRACTOR_VERSION,
    operation_id: str | None = None,
    rerun: bool = False,
    preview_rotation_cw_deg: int | None = None,
) -> StageBEcgExtraction:
    """Persist a Stage B DigitizationResult for a PdfManifestPage."""
    page_row = (
        await session.execute(select(PdfManifestPage).where(PdfManifestPage.id == pdf_manifest_page_id))
    ).scalar_one_or_none()
    if page_row is None:
        raise ValueError(f"PdfManifestPage {pdf_manifest_page_id} not found")

    job = (
        await session.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == page_row.job_id))
    ).scalar_one()

    if expected_upload_id is not None and job.upload_id != expected_upload_id:
        raise ValueError("expected_upload_id does not match PdfManifestPage's authoritative upload_id")

    # Lock Upload first (compatible with Stage E2 review approval lock order), then page.
    await session.execute(select(Upload.id).where(Upload.id == job.upload_id).with_for_update())
    page = (
        await session.execute(
            select(PdfManifestPage).where(PdfManifestPage.id == pdf_manifest_page_id).with_for_update()
        )
    ).scalar_one()

    if operation_id is not None:
        by_op = (
            await session.execute(
                select(StageBEcgExtraction).where(
                    StageBEcgExtraction.pdf_manifest_page_id == pdf_manifest_page_id,
                    StageBEcgExtraction.operation_id == operation_id,
                )
            )
        ).scalar_one_or_none()
        if by_op is not None:
            return by_op

    existing = (
        await session.execute(
            select(StageBEcgExtraction).where(
                StageBEcgExtraction.pdf_manifest_page_id == pdf_manifest_page_id,
                StageBEcgExtraction.is_current.is_(True),
            )
        )
    ).scalar_one_or_none()

    if existing is not None and not rerun:
        if operation_id is not None and existing.operation_id is not None and existing.operation_id != operation_id:
            raise StaleOperationError(
                f"Stage B operation '{operation_id}' is stale; newer run '{existing.operation_id}' is current"
            )
        return existing

    extraction_id = uuid.uuid4()
    report_key, npz_key = stage_b_artifact_keys(job.upload_id, pdf_manifest_page_id, extraction_id)

    # Write artifacts BEFORE mutating DB; if this raises, previous DB & artifacts stay intact.
    report_bytes, npz_bytes = _serialize_stage_b_artifacts(result)
    report_uri = artifact_writer.write_bytes(report_key, report_bytes)
    npz_uri = artifact_writer.write_bytes(npz_key, npz_bytes)

    if existing is not None:
        # Demote previous run (never mutate its values, lock, or artifact URIs).
        await session.execute(
            update(StageBEcgExtraction)
            .where(StageBEcgExtraction.id == existing.id)
            .values(is_current=False)
        )
        await session.flush()

    cal = result.calibration
    grid = result.grid
    structured_reasons = list(getattr(result, "review_reasons", []) or [])
    if result.errors:
        ext_status = "failed"
    elif structured_reasons and result.leads:
        ext_status = "partial"
    elif cal.is_calibrated:
        ext_status = "extracted"
    else:
        ext_status = "uncalibrated"

    review_reasons = list(dict.fromkeys(structured_reasons + list(result.warnings) + list(result.errors)))
    review_required = bool(result.errors or structured_reasons or not cal.is_calibrated or not result.leads)

    header = StageBEcgExtraction(
        id=extraction_id,
        upload_id=job.upload_id,
        job_id=job.id,
        pdf_manifest_page_id=page.id,
        operation_id=operation_id,
        source_sha256=result.source_sha256 or "",
        page_index=result.page_index,
        extractor_version=extractor_version,
        layout_type=result.layout.value,
        has_grid=bool(grid.has_grid),
        grid_style=grid.grid_style,
        grid_px_per_mm=grid.px_per_mm,
        calibration_state=cal.state.value,
        paper_speed_mm_s=cal.paper_speed_mm_s,
        voltage_gain_mm_mv=cal.voltage_gain_mm_mv,
        px_per_mm=cal.px_per_mm,
        report_json_uri=report_uri,
        extraction_status=ext_status,
        review_required=review_required,
        review_reasons=review_reasons,
        warnings=list(result.warnings),
        errors=list(result.errors),
        is_current=True,
    )
    session.add(header)
    await session.flush()

    eff_prev_rot = int(page.rotation_cw_deg or 0) if preview_rotation_cw_deg is None else int(preview_rotation_cw_deg)
    grid_details = getattr(result.grid, "details", None) or {}
    layout_val = result.layout.value if hasattr(result.layout, "value") else str(result.layout)

    for lead_name, lw in result.leads.items():
        src_box = map_lead_box_to_preview_normalized(
            getattr(lw, "lead_box", None),
            grid_details=grid_details,
            layout_value=layout_val,
            preview_rotation_cw_deg=eff_prev_rot,
        )
        session.add(
            StageBEcgLead(
                id=uuid.uuid4(),
                extraction_id=extraction_id,
                lead_name=lead_name,
                status=lw.status.value,
                is_calibrated=bool(lw.is_calibrated),
                sampling_rate_hz=float(lw.sampling_rate_hz) if lw.sampling_rate_hz is not None else None,
                duration_s=float(lw.duration_seconds) if lw.duration_seconds is not None else None,
                calibration_mv_per_px=getattr(lw, "calibration_mv_per_px", None),
                calibration_ms_per_px=getattr(lw, "calibration_ms_per_px", None),
                signal_quality_snr=getattr(lw, "signal_quality_snr", None),
                confidence=getattr(lw, "confidence", None),
                waveforms_npz_uri=npz_uri,
                source_page_box=src_box,
                error_message=lw.error_message,
            )
        )

    await session.flush()
    return header


async def persist_stage_c_extraction(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    result: Any,
    artifact_writer: ArtifactWriter,
    expected_upload_id: uuid.UUID | None = None,
    extractor_version: str | None = None,
    operation_id: str | None = None,
    rerun: bool = False,
) -> StageCCtmtExtraction:
    """Persist a Stage C CtmtExtractionResult for a PdfProcessingJob."""
    job_row = (
        await session.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == job_id))
    ).scalar_one_or_none()
    if job_row is None:
        raise ValueError(f"PdfProcessingJob {job_id} not found")

    if expected_upload_id is not None and job_row.upload_id != expected_upload_id:
        raise ValueError("expected_upload_id does not match PdfProcessingJob's authoritative upload_id")

    # Lock Upload first (compatible with Stage E2 review approval lock order), then job.
    await session.execute(select(Upload.id).where(Upload.id == job_row.upload_id).with_for_update())
    job = (
        await session.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == job_id).with_for_update())
    ).scalar_one()

    if operation_id is not None:
        by_op = (
            await session.execute(
                select(StageCCtmtExtraction).where(
                    StageCCtmtExtraction.job_id == job_id,
                    StageCCtmtExtraction.operation_id == operation_id,
                )
            )
        ).scalar_one_or_none()
        if by_op is not None:
            return by_op

    existing = (
        await session.execute(
            select(StageCCtmtExtraction).where(
                StageCCtmtExtraction.job_id == job_id,
                StageCCtmtExtraction.is_current.is_(True),
            )
        )
    ).scalar_one_or_none()

    if existing is not None and not rerun:
        if operation_id is not None and existing.operation_id is not None and existing.operation_id != operation_id:
            raise StaleOperationError(
                f"Stage C operation '{operation_id}' is stale; newer run '{existing.operation_id}' is current"
            )
        return existing

    pages = (
        await session.execute(
            select(PdfManifestPage).where(PdfManifestPage.job_id == job_id)
        )
    ).scalars().all()
    page_by_num = {p.page_number: p for p in pages}

    extraction_id = uuid.uuid4()
    report_key = stage_c_artifact_key(job.upload_id, job_id, extraction_id)
    report_bytes = json.dumps(result.to_dict(), indent=2).encode("utf-8")
    report_uri = artifact_writer.write_bytes(report_key, report_bytes)

    if existing is not None:
        await session.execute(
            update(StageCCtmtExtraction)
            .where(StageCCtmtExtraction.id == existing.id)
            .values(is_current=False)
        )
        await session.flush()

    if result.template == "unknown":
        ext_status = "unsupported"
    elif result.errors:
        ext_status = "unreadable"
    elif result.review_required:
        ext_status = "needs_review"
    else:
        ext_status = "extracted"

    resolved_extractor_version = extractor_version or stage_c_extractor_version_for_template(result.template)
    header = StageCCtmtExtraction(
        id=extraction_id,
        upload_id=job.upload_id,
        job_id=job_id,
        operation_id=operation_id,
        template_name=result.template,
        extractor_version=resolved_extractor_version,
        extraction_methods_used=list(result.extraction_methods_used),
        report_json_uri=report_uri,
        extraction_status=ext_status,
        review_required=bool(result.review_required),
        review_reasons=list(result.review_reasons),
        warnings=list(result.warnings),
        errors=list(result.errors),
        is_current=True,
    )
    session.add(header)
    await session.flush()

    def _normalize_source_region(region: Any) -> list[float] | None:
        if region is None:
            return None
        if len(region) != 4:
            raise ValueError("source_region must have exactly 4 coordinates [x0, y0, x1, y1]")
        x0, y0, x1, y1 = (float(v) for v in region)
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ValueError(f"source_region out of [0, 1] bounds or inverted: {region}")
        return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]

    def _resolve_source_page(src_page: int | None) -> tuple[uuid.UUID | None, int | None]:
        if src_page is None:
            return None, None
        mp = page_by_num.get(src_page)
        if mp is None:
            raise ValueError(f"source_page {src_page} does not exist in PdfProcessingJob {job_id}")
        return mp.id, mp.page_number

    for field_name, ef in result.summary.items():
        mp_id, pg_num = _resolve_source_page(ef.source_page)
        session.add(
            StageCCtmtMeasurement(
                id=uuid.uuid4(),
                extraction_id=extraction_id,
                job_id=job_id,
                scope="summary",
                phase="",
                field_name=field_name,
                value_text=ef.value,
                numeric_value=ef.numeric,
                systolic=ef.systolic,
                diastolic=ef.diastolic,
                unit=ef.unit,
                source_manifest_page_id=mp_id,
                source_page=pg_num,
                source_region=_normalize_source_region(ef.source_region),
                original_text=ef.original_text,
                extraction_method=ef.extraction_method,
                status=ef.status,
            )
        )

    for phase_name, cols_map in result.stages.items():
        for field_name, ef in cols_map.items():
            mp_id, pg_num = _resolve_source_page(ef.source_page)
            session.add(
                StageCCtmtMeasurement(
                    id=uuid.uuid4(),
                    extraction_id=extraction_id,
                    job_id=job_id,
                    scope="stage",
                    phase=phase_name,
                    field_name=field_name,
                    value_text=ef.value,
                    numeric_value=ef.numeric,
                    systolic=ef.systolic,
                    diastolic=ef.diastolic,
                    unit=ef.unit,
                    source_manifest_page_id=mp_id,
                    source_page=pg_num,
                    source_region=_normalize_source_region(ef.source_region),
                    original_text=ef.original_text,
                    extraction_method=ef.extraction_method,
                    status=ef.status,
                )
            )

    await session.flush()
    return header


async def lock_extractions_for_review(
    session: AsyncSession,
    *,
    draft_report_id: uuid.UUID,
    stage_b_extraction_ids: list[uuid.UUID] | None = None,
    stage_c_extraction_ids: list[uuid.UUID] | None = None,
) -> None:
    """Bind a clinician review (`DraftReport`) to the exact Stage B/C run IDs shown."""
    now = datetime.now(timezone.utc)
    if stage_b_extraction_ids:
        await session.execute(
            update(StageBEcgExtraction)
            .where(StageBEcgExtraction.id.in_(stage_b_extraction_ids))
            .values(locked_by_review_id=draft_report_id, locked_at=now)
        )
    if stage_c_extraction_ids:
        await session.execute(
            update(StageCCtmtExtraction)
            .where(StageCCtmtExtraction.id.in_(stage_c_extraction_ids))
            .values(locked_by_review_id=draft_report_id, locked_at=now)
        )
    await session.flush()


def assert_extraction_mutable(extraction: StageBEcgExtraction | StageCCtmtExtraction) -> None:
    if extraction.locked_by_review_id is not None:
        raise ReviewedExtractionLockedError(
            f"Extraction {extraction.id} is locked by clinician review {extraction.locked_by_review_id}"
        )
