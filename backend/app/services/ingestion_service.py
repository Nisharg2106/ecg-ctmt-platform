"""
Ingestion service: persists the raw upload, creates one `upload_documents`
row per physical page/file, and enqueues the document-triage task (§7.0)
as the first pipeline stage. Nothing here classifies content — that is
the triage worker's job — this module only performs storage + bookkeeping
so the HTTP request returns quickly (§3.2 point 1: async, non-blocking).
"""
import re
import uuid

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.enums import DataOrigin, PdfProcessingStatus, SourceFormat, UploadDocumentStatus
from app.models.pdf_manifest import PdfProcessingJob
from app.models.uploads import Upload, UploadDocument
from app.services.storage_service import put_object

logger = get_logger(__name__)
settings = get_settings()


class UploadRejected(ValueError):
    """Upload refused before anything was stored. The message never contains file content or names."""


_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _safe_name(filename: str | None) -> str:
    """Client filenames are untrusted (and may contain patient names): never use them verbatim in keys."""
    base = (filename or "file").replace("\\", "/").rsplit("/", 1)[-1]
    return _SAFE.sub("_", base)[:64] or "file"


async def sniff_is_pdf(f: UploadFile) -> bool:
    """Decide by content (magic bytes), not by filename or client-declared content type."""
    head = await f.read(1024)
    await f.seek(0)
    return b"%PDF-" in head


def _infer_source_format(filename: str) -> SourceFormat:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        return SourceFormat.pdf
    return SourceFormat.photo


async def ingest_upload(
    db: AsyncSession,
    *,
    hospital_reference_key: str,
    files: list[UploadFile],
    uploaded_by: uuid.UUID,
    bundle_group_id: uuid.UUID | None = None,
    data_origin: DataOrigin = DataOrigin.unknown,
) -> Upload:
    if not files:
        raise ValueError("At least one file is required per upload")

    upload_id = uuid.uuid4()
    first_file = files[0]
    original_key = f"uploads/{upload_id}/original/{_safe_name(first_file.filename)}"
    original_bytes = await first_file.read()
    original_uri = put_object(settings.s3_bucket_uploads, original_key, original_bytes)

    upload = Upload(
        id=upload_id,
        hospital_reference_key=hospital_reference_key,
        source_format=_infer_source_format(first_file.filename or ""),
        storage_uri=original_uri,
        uploaded_by=uploaded_by,
        bundle_group_id=bundle_group_id,
        data_origin=DataOrigin(data_origin).value,
    )
    db.add(upload)
    await db.flush()

    for idx, f in enumerate(files):
        content = await f.read() if idx > 0 else original_bytes  # first file already read above
        page_key = f"uploads/{upload_id}/pages/{idx}_{_safe_name(f.filename)}"
        page_uri = put_object(settings.s3_bucket_uploads, page_key, content)

        doc = UploadDocument(
            upload_id=upload.id,
            page_index=idx,
            storage_uri=page_uri,
            document_type=None,  # set by the triage worker (§7.0), not here
            status=UploadDocumentStatus.uploaded,
        )
        db.add(doc)
        await db.flush()

        # Enqueue document triage — the first real pipeline stage (§3.1, §7.0).
        from app.workers.triage_worker import triage_document_task

        triage_document_task.delay(str(doc.id))

    logger.info("upload.ingested", upload_id=str(upload.id), document_count=len(files))
    return upload


async def ingest_pdf_upload(
    db: AsyncSession,
    *,
    hospital_reference_key: str,
    files: list[UploadFile],
    uploaded_by: uuid.UUID,
    bundle_group_id: uuid.UUID | None = None,
    data_origin: DataOrigin = DataOrigin.unknown,
) -> tuple[Upload, list[PdfProcessingJob]]:
    """Store one or more PDFs and create a queued PdfProcessingJob per file.

    Only cheap checks happen here (non-empty, size cap, PDF magic already sniffed by the caller).
    Parsing the untrusted PDF (open / encryption / page limit) is deliberately left to the Celery
    worker so the web process never runs the PDF parser on user input.
    The caller must COMMIT and only then enqueue the jobs (otherwise the worker can race the commit).
    """
    if not files:
        raise UploadRejected("At least one file is required per upload")
    if len(files) > settings.pdf_max_files:
        raise UploadRejected(f"At most {settings.pdf_max_files} PDFs per upload")

    payloads: list[bytes] = []
    total = 0
    for f in files:
        # Read in chunks and stop AT the limit: never buffer an arbitrarily large body.
        buf = bytearray()
        while chunk := await f.read(1024 * 1024):
            buf += chunk
            total += len(chunk)
            if len(buf) > settings.pdf_max_bytes:
                raise UploadRejected(f"File exceeds the {settings.pdf_max_bytes // (1024 * 1024)} MB limit")
            if total > settings.pdf_max_total_bytes:
                raise UploadRejected(f"Upload exceeds the {settings.pdf_max_total_bytes // (1024 * 1024)} MB total limit")
        if not buf:
            raise UploadRejected("Empty file")
        payloads.append(bytes(buf))

    upload_id = uuid.uuid4()
    first_uri = put_object(settings.s3_bucket_uploads, f"uploads/{upload_id}/original/0.pdf", payloads[0])
    upload = Upload(
        id=upload_id,
        hospital_reference_key=hospital_reference_key,
        source_format=SourceFormat.pdf,
        storage_uri=first_uri,
        uploaded_by=uploaded_by,
        bundle_group_id=bundle_group_id,
        data_origin=DataOrigin(data_origin).value,
    )
    db.add(upload)
    await db.flush()

    jobs: list[PdfProcessingJob] = []
    for idx, data in enumerate(payloads):
        uri = first_uri if idx == 0 else put_object(
            settings.s3_bucket_uploads, f"uploads/{upload_id}/original/{idx}.pdf", data
        )
        job = PdfProcessingJob(upload_id=upload_id, file_index=idx, source_storage_uri=uri,
                               status=PdfProcessingStatus.queued, attempts=0)
        db.add(job)
        jobs.append(job)
    await db.flush()
    logger.info("upload.pdf_ingested", upload_id=str(upload_id), pdf_count=len(jobs))
    return upload, jobs
