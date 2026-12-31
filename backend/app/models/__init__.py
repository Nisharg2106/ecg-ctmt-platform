"""
Import every model module here so `Base.metadata` is fully populated for
Alembic autogeneration and for `Base.metadata.create_all` in tests.
"""
from app.models.audit_and_registry import AuditLog, FhirPushLog, ModelVersion
from app.models.base import Base
from app.models.ctmt import TmtMedianCapture, TmtStageMeasurement
from app.models.draft_context import DraftReportContext
from app.models.findings import CtmtFinding, EcgFinding, MultimodalFinding
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.pipeline import DigitizedSignal, ExtractedField, PreprocessingResult
from app.models.review import DraftReport, ReviewActionRecord, ValidatedCase
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.study_adjudication import (
    AdjudicationReview,
    ClinicalAdjudication,
    StudyVisit,
    StudyVisitUpload,
)
from app.models.uploads import Upload, UploadDocument
from app.models.users import User

__all__ = [
    "AdjudicationReview",
    "AuditLog",
    "Base",
    "ClinicalAdjudication",
    "CtmtFinding",
    "DigitizedSignal",
    "DraftReport",
    "EcgFinding",
    "ExtractedField",
    "FhirPushLog",
    "ModelVersion",
    "DraftReportContext",
    "MultimodalFinding",
    "PdfManifestPage",
    "PdfProcessingJob",
    "PreprocessingResult",
    "ReviewActionRecord",
    "StageBEcgExtraction",
    "StageBEcgLead",
    "StageCCtmtExtraction",
    "StageCCtmtMeasurement",
    "StageDExtractionTask",
    "StudyVisit",
    "StudyVisitUpload",
    "TmtMedianCapture",
    "TmtStageMeasurement",
    "Upload",
    "UploadDocument",
    "User",
    "ValidatedCase",
]
