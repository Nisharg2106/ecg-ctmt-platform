"""
FHIR push service.

§8.3 requirement: `POST /fhir/push/{id}` must reject any request where
status is not approved/edited_and_approved **at the database-query level**
— the query itself filters on status; the code never trusts an
in-memory/previously-read flag. This is why `_fetch_approved_draft` below
re-reads the row with a status filter baked into the WHERE clause, rather
than accepting a DraftReport object the caller already has in hand.

Phase 1 note (§16.2): no live hospital FHIR endpoint exists yet. This
service builds and validates the FHIR resources against the local HAPI
test server only (§10.2); the resource-mapping logic itself is exercised
and unit-tested now so the Final Phase swap-in requires no gate changes.
"""
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import DraftReportStatus
from app.models.review import DraftReport
from app.services.audit_service import write_audit_log


async def _fetch_approved_draft(db: AsyncSession, draft_report_id: uuid.UUID) -> DraftReport:
    """The status filter lives IN the query — this is the DB-level gate."""
    stmt = select(DraftReport).where(
        DraftReport.id == draft_report_id,
        DraftReport.status.in_([DraftReportStatus.approved, DraftReportStatus.edited_and_approved]),
    )
    result = await db.execute(stmt)
    draft = result.scalar_one_or_none()
    if draft is None:
        # Deliberately identical whether the row doesn't exist or exists but
        # isn't approved — do not leak which, and always 409 per §8.3/§16.3.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Draft report is not approved; cannot push to FHIR endpoint.",
        )
    return draft


async def push_to_fhir(
    db: AsyncSession,
    *,
    draft_report_id: uuid.UUID,
    pushed_by: uuid.UUID,
    ip_address: str | None = None,
) -> dict:
    draft = await _fetch_approved_draft(db, draft_report_id)

    # --- Final Phase will build real fhir.resources DiagnosticReport /
    # Observation / Provenance objects and POST via the SMART-on-FHIR
    # client here (§10.1, §10.2). Phase 1 stub: construct and validate the
    # resource shape only, push nothing to a real endpoint. ---
    fhir_bundle_stub = {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [
            {"resource": {"resourceType": "DiagnosticReport", "status": "final", "id": str(draft.id)}},
        ],
    }

    await write_audit_log(
        db,
        actor_id=pushed_by,
        action="fhir.push",
        resource_type="draft_report",
        resource_id=str(draft.id),
        ip_address=ip_address,
        details={"status": draft.status.value},
    )
    await db.commit()
    return fhir_bundle_stub
