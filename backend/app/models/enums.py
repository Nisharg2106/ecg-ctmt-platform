"""Enum types shared across models and schemas. Mirrors §5.1 field definitions exactly."""
import enum


class SourceFormat(str, enum.Enum):
    pdf = "pdf"
    scan = "scan"
    photo = "photo"


class DocumentType(str, enum.Enum):
    ecg_rhythm_strip = "ecg_rhythm_strip"
    tmt_summary_table = "tmt_summary_table"
    tmt_stage_median_capture = "tmt_stage_median_capture"
    out_of_scope = "out_of_scope"


class PhaseName(str, enum.Enum):
    supine = "supine"
    standing = "standing"
    hypervent = "hypervent"
    stage_1 = "stage_1"
    stage_2 = "stage_2"
    stage_3 = "stage_3"
    stage_4 = "stage_4"
    peak_exercise = "peak_exercise"
    recovery_1 = "recovery_1"
    recovery_2 = "recovery_2"
    recovery_3 = "recovery_3"
    recovery_4 = "recovery_4"
    recovery_5 = "recovery_5"
    recovery_6 = "recovery_6"  # [EVIDENCE-2]: some vendors print up to 6 recovery captures


class UploadDocumentStatus(str, enum.Enum):
    """§8.1 state machine, applied per upload_documents row."""

    uploaded = "uploaded"
    preprocessing = "preprocessing"
    preprocessed = "preprocessed"
    rejected = "rejected"
    ocr_in_progress = "ocr_in_progress"
    ocr_done = "ocr_done"
    digitizing = "digitizing"
    digitized = "digitized"
    classifying = "classifying"
    classified = "classified"
    generating_report = "generating_report"
    pending_review = "pending_review"
    approved = "approved"
    rejected_review = "rejected_review"
    edited_and_approved = "edited_and_approved"
    pushed_to_emr = "pushed_to_emr"
    failed = "failed"


class CalibrationSource(str, enum.Enum):
    ocr_extracted = "ocr_extracted"
    measured_from_grid = "measured_from_grid"


class FieldSource(str, enum.Enum):
    ocr = "ocr"
    manual_override = "manual_override"


class DraftReportStatus(str, enum.Enum):
    pending_review = "pending_review"
    approved = "approved"
    rejected = "rejected"
    edited_and_approved = "edited_and_approved"


class ReviewAction(str, enum.Enum):
    approve = "approve"
    reject = "reject"
    edit_and_approve = "edit_and_approve"


class UserRole(str, enum.Enum):
    clinician = "clinician"
    admin = "admin"
    viewer = "viewer"
    system = "system"


class PdfProcessingStatus(str, enum.Enum):
    """Lifecycle of one uploaded PDF through the page-detection pipeline."""

    queued = "queued"
    processing = "processing"
    completed = "completed"
    failed = "failed"      # unexpected error after retries; safe to resubmit
    rejected = "rejected"  # PDF itself unusable (corrupt/encrypted/over limits); retrying cannot help


class PdfPageType(str, enum.Enum):
    ecg = "ecg"
    ctmt = "ctmt"
    other = "other"
    uncertain = "uncertain"


class PdfExtractionStatus(str, enum.Enum):
    extracted = "extracted"
    skipped = "skipped"
    held_for_review = "held_for_review"
    failed = "failed"


class PdfReviewStatus(str, enum.Enum):
    not_required = "not_required"
    required = "required"


class DataOrigin(str, enum.Enum):
    """Explicit provenance classification for uploads; unknown never defaults to real_clinical."""

    real_clinical = "real_clinical"
    synthetic = "synthetic"
    public_research = "public_research"
    unknown = "unknown"
