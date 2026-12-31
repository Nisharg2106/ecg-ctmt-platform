from fastapi import APIRouter

from app.api.v1 import (
    audit_log,
    auth,
    dashboard,
    demo,
    ecg,
    ecg_research,
    fhir_router,
    pdf_manifest,
    reviews,
    study_adjudication,
    uploads,
    workflow,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(uploads.router)
api_router.include_router(pdf_manifest.router)
api_router.include_router(demo.router)
api_router.include_router(reviews.router)
api_router.include_router(workflow.router)
api_router.include_router(fhir_router.router)
api_router.include_router(audit_log.router)
api_router.include_router(dashboard.router)
api_router.include_router(ecg.router)
api_router.include_router(ecg_research.router)
api_router.include_router(study_adjudication.router)
api_router.include_router(study_adjudication.adjudication_router)
