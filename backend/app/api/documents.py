"""Document upload, listing, processing, extraction and deletion routes."""
from __future__ import annotations

import hashlib

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Request, Response, UploadFile
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.database import utcnow
from app.errors import AppError
from app.models import AuditLog, Document, ExtractedField, LineItem
from app.schemas.audit import DocumentHistoryEventOut, DocumentHistoryOut
from app.schemas.document import DocumentList, DocumentOut, DocumentTypePatch
from app.schemas.extraction import (
    ConflictResolution,
    ExtractionOut,
    ExtractionPatch,
    ExtractedFieldOut,
    LineItemOut,
)
from app.schemas.job import JobOut
from app.services.audit import record_audit
from app.services.classify import classify_text
from app.services.duplicates import sync_document_lookup_fields
from app.services.evidence import (
    RENDER_SCALE,
    image_page_info,
    page_cache_path,
    render_pdf_page,
    safe_download_name,
)
from app.services.ingest import (
    RAW_LINE_KEYS,
    _line_correction_matches,
    delete_document,
    document_reconciliation_status,
    open_line_conflict_keys,
    process_document,  # noqa: F401  (kept discoverable for service tests)
)
from app.services.jobs import (
    enqueue_document_processing,
    job_to_out,
    run_document_job,
)
from app.services.storage import Storage
from app.services.validate import validate_upload
from app.utils.money import (
    normalize_money,
    normalize_quantity,
    normalize_tax_rate,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])

QUANTITY_KEYS = ("quantity", "ordered_qty", "received_qty", "accepted_qty", "rejected_qty")
MONEY_KEYS = ("unit_price", "line_amount")
NUMERIC_HEADER_FIELDS = frozenset(
    {"taxable_subtotal", "cgst", "sgst", "igst", "stated_total", "other_charges", "discounts"}
)


def _get_document(db: Session, document_id: int) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise AppError(404, "document_not_found", "Document not found.")
    return doc


def _document_out(db: Session, doc: Document) -> DocumentOut:
    return DocumentOut.from_document(doc, document_reconciliation_status(db, doc))


def _line_item_out(db: Session, item: LineItem) -> LineItemOut:
    out = LineItemOut.model_validate(item)
    if "correction_conflict" in (item.validation_flags or []):
        open_keys = open_line_conflict_keys(db, item.id)
        out.conflicting_field_keys = [
            key
            for key in RAW_LINE_KEYS
            if key in open_keys and getattr(item, f"{key}_corrected") is not None
        ]
    else:
        out.conflicting_field_keys = []
    return out


def _extraction_out(db: Session, doc: Document) -> ExtractionOut:
    return ExtractionOut(
        document_id=doc.id,
        document_type=doc.document_type,
        processing_status=doc.status,
        reconciliation_status=document_reconciliation_status(db, doc),
        extraction_status=doc.extraction_status,
        extractor_version=doc.extractor_version,
        extraction_method=doc.extraction_method,
        needs_ocr=doc.needs_ocr,
        error_message=doc.error_message,
        extraction_warnings=doc.extraction_warnings,
        fields=[ExtractedFieldOut.model_validate(f) for f in doc.extracted_fields],
        line_items=[_line_item_out(db, item) for item in doc.line_items],
    )


@router.post("/upload", response_model=DocumentOut, status_code=201)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> DocumentOut:
    settings: Settings = request.app.state.settings
    storage: Storage = request.app.state.storage

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > settings.max_upload_bytes:
            limit_mb = settings.max_upload_bytes / (1024 * 1024)
            raise AppError(
                413,
                "file_too_large",
                f"The file is too large. The maximum size is {limit_mb:.1f} MB.",
            )
        chunks.append(chunk)
    data = b"".join(chunks)

    validation = validate_upload(file.filename, data, settings)
    classification = classify_text(validation.first_page_text or "")
    storage_key = storage.save(data, validation.extension)
    file_hash = hashlib.sha256(data).hexdigest()

    doc = Document(
        original_filename=validation.original_filename,
        media_type=validation.media_type,
        size_bytes=len(data),
        file_hash=file_hash,
        storage_key=storage_key,
        page_count=validation.page_count,
        document_type=classification.document_type,
        predicted_document_type=classification.document_type,
        doc_type_source="predicted",
        corrected_document_type=None,
        classification_method=classification.method,
        classification_evidence=classification.evidence or [],
        status="uploaded",
        extraction_status="not_started",
        needs_ocr=False,
    )
    try:
        db.add(doc)
        db.flush()
        record_audit(
            db,
            "document",
            str(doc.id),
            "document_uploaded",
            after={
                "document_type": doc.document_type,
                "media_type": doc.media_type,
                "size_bytes": doc.size_bytes,
            },
            actor=settings.actor,
        )
        db.commit()
        db.refresh(doc)
    except Exception:
        db.rollback()
        storage.delete(storage_key)
        raise
    return _document_out(db, doc)


@router.get("", response_model=DocumentList)
def list_documents(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> DocumentList:
    total = db.scalar(select(func.count()).select_from(Document)) or 0
    docs = db.scalars(
        select(Document).order_by(Document.id.desc()).limit(limit).offset(offset)
    ).all()
    return DocumentList(
        items=[_document_out(db, doc) for doc in docs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, db: Session = Depends(get_db)) -> DocumentOut:
    return _document_out(db, _get_document(db, document_id))


@router.patch("/{document_id}", response_model=DocumentOut)
def correct_document_type(
    document_id: int,
    payload: DocumentTypePatch,
    request: Request,
    db: Session = Depends(get_db),
) -> DocumentOut:
    settings: Settings = request.app.state.settings
    doc = _get_document(db, document_id)
    before = {
        "document_type": doc.document_type,
        "doc_type_source": doc.doc_type_source,
        "corrected_document_type": doc.corrected_document_type,
    }
    doc.corrected_document_type = payload.document_type
    doc.document_type = payload.document_type
    doc.doc_type_source = "user"
    doc.updated_at = utcnow()
    record_audit(
        db,
        "document",
        str(doc.id),
        "document_type_corrected",
        before=before,
        after={"document_type": doc.document_type, "doc_type_source": "user"},
        reason=payload.reason,
        actor=settings.actor,
    )
    db.commit()
    db.refresh(doc)
    return _document_out(db, doc)


@router.post("/{document_id}/process", response_model=JobOut, status_code=202)
def process_document_route(
    document_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> JobOut:
    settings: Settings = request.app.state.settings
    storage: Storage = request.app.state.storage
    doc = _get_document(db, document_id)
    job, created = enqueue_document_processing(db, doc.id)
    if created:
        background_tasks.add_task(
            run_document_job,
            request.app.state.session_factory,
            settings,
            storage,
            job.id,
        )
    return job_to_out(db, job)


@router.get("/{document_id}/extraction", response_model=ExtractionOut)
def get_extraction(document_id: int, db: Session = Depends(get_db)) -> ExtractionOut:
    doc = _get_document(db, document_id)
    return _extraction_out(db, doc)


@router.get("/{document_id}/file")
def get_document_file(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    """Serve the original stored file through the API only."""
    storage: Storage = request.app.state.storage
    doc = _get_document(db, document_id)
    try:
        data = storage.read(doc.storage_key)
    except (FileNotFoundError, ValueError) as exc:
        raise AppError(404, "file_not_found", "The stored file is not available.") from exc
    filename = safe_download_name(doc.original_filename, "document")
    return Response(
        content=data,
        media_type=doc.media_type,
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{document_id}/pages/{page_number}")
def get_document_page(
    document_id: int,
    page_number: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    """Render one local page as PNG (PDF) or return the image (PNG/JPEG).

    Page numbers are 1-based, the same as extraction provenance. Response headers
    give the page size in the original coordinate system and the rendered image
    size in pixels, so the browser can scale evidence boxes exactly.
    """
    settings: Settings = request.app.state.settings
    storage: Storage = request.app.state.storage
    doc = _get_document(db, document_id)
    if page_number < 1:
        raise AppError(404, "page_not_found", "Page numbers start at 1.")
    if doc.media_type == "application/pdf":
        from app.services.storage import atomic_write_bytes, ensure_contained

        try:
            cache = page_cache_path(settings, doc.storage_key, page_number)
        except ValueError as exc:
            raise AppError(404, "file_not_found", "The stored file is not available.") from exc
        if cache.is_file():
            try:
                safe_cache = ensure_contained(settings.pages_dir, cache)
                png = safe_cache.read_bytes()
                orig_path = storage.path_for(doc.storage_key)
            except (FileNotFoundError, ValueError) as exc:
                raise AppError(404, "file_not_found", "The stored file is not available.") from exc
            info = _page_info_from_pdf_path(orig_path, page_number, settings.max_pdf_page_points)
            info["image_width"], info["image_height"] = _png_dimensions(png)
        else:
            try:
                data = storage.read(doc.storage_key)
            except (FileNotFoundError, ValueError) as exc:
                raise AppError(404, "file_not_found", "The stored file is not available.") from exc
            png, info = render_pdf_page(
                data,
                page_number,
                max_pixels=settings.max_image_pixels,
                max_page_points=settings.max_pdf_page_points,
            )
            try:
                atomic_write_bytes(cache, png)
            except OSError:
                pass
        media_type = "image/png"
    else:
        try:
            data = storage.read(doc.storage_key)
        except (FileNotFoundError, ValueError) as exc:
            raise AppError(404, "file_not_found", "The stored file is not available.") from exc
        info = image_page_info(
            data,
            doc.media_type,
            page_number,
            max_pixels=settings.max_image_pixels,
        )
        png = data
        media_type = doc.media_type

    return Response(
        content=png,
        media_type=media_type,
        headers={
            "X-Page-Number": str(info["page"]),
            "X-Page-Count": str(info["page_count"]),
            "X-Page-Width-Points": f'{info["page_width"]:.2f}',
            "X-Page-Height-Points": f'{info["page_height"]:.2f}',
            "X-Image-Width-Px": str(info["image_width"]),
            "X-Image-Height-Px": str(info["image_height"]),
            "X-Page-Render-Scale": str(info.get("scale", 1.0)),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


def _page_info_from_pdf_path(path: Path, page_number: int, max_page_points: float) -> dict:
    import math
    import pymupdf

    doc = pymupdf.open(filename=str(path), filetype="pdf")
    try:
        if page_number > doc.page_count:
            raise AppError(404, "page_not_found", "The requested page does not exist.")
        rect = doc[page_number - 1].rect
        if (
            not math.isfinite(rect.width)
            or not math.isfinite(rect.height)
            or rect.width <= 0
            or rect.height <= 0
        ):
            raise AppError(400, "corrupted_pdf", "The PDF page has invalid dimensions.")
        if rect.width > max_page_points or rect.height > max_page_points:
            raise AppError(
                400,
                "pdf_page_too_large",
                "The PDF page dimensions exceed the maximum supported size for rendering.",
            )
        return {
            "page": page_number,
            "page_count": doc.page_count,
            "page_width": round(float(rect.width), 2),
            "page_height": round(float(rect.height), 2),
            "scale": RENDER_SCALE,
        }
    finally:
        doc.close()


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return 0, 0


@router.get("/{document_id}/history", response_model=DocumentHistoryOut)
def get_document_history(document_id: int, db: Session = Depends(get_db)) -> DocumentHistoryOut:
    """Audit history for a document, its fields and its line items."""
    doc = _get_document(db, document_id)
    field_ids = [str(item.id) for item in doc.extracted_fields]
    line_ids = [str(item.id) for item in doc.line_items]
    conditions = [
        and_(AuditLog.entity == "document", AuditLog.entity_id == str(doc.id)),
    ]
    if field_ids:
        conditions.append(
            and_(AuditLog.entity == "extracted_field", AuditLog.entity_id.in_(field_ids))
        )
    if line_ids:
        conditions.append(
            and_(AuditLog.entity == "line_item", AuditLog.entity_id.in_(line_ids))
        )
    rows = db.scalars(
        select(AuditLog).where(or_(*conditions)).order_by(AuditLog.id)
    ).all()
    return DocumentHistoryOut(
        document_id=doc.id,
        events=[DocumentHistoryEventOut.model_validate(row) for row in rows],
    )


@router.post("/{document_id}/conflicts/resolve", response_model=ExtractionOut)
def resolve_conflict(
    document_id: int,
    payload: ConflictResolution,
    request: Request,
    db: Session = Depends(get_db),
) -> ExtractionOut:
    """Apply a deliberate user decision to a reprocessing correction conflict."""
    settings: Settings = request.app.state.settings
    doc = _get_document(db, document_id)
    now = utcnow()
    action = (
        "extraction_correction_kept"
        if payload.decision == "keep_correction"
        else "extraction_correction_replaced"
    )

    if payload.target == "field":
        if not payload.field_name:
            raise AppError(
                422,
                "invalid_conflict_resolution",
                "field_name is required for a field conflict.",
            )
        field = next(
            (item for item in doc.extracted_fields if item.field_name == payload.field_name),
            None,
        )
        if field is None:
            raise AppError(
                404,
                "field_not_found",
                f"Extracted field '{payload.field_name}' was not found for this document.",
            )
        flags = list(field.validation_flags or [])
        if "correction_conflict" not in flags or field.corrected_value is None:
            raise AppError(
                422,
                "conflict_not_found",
                "The selected field has no open correction conflict.",
            )
        before = {
            "field_name": field.field_name,
            "raw_value": field.raw_value,
            "normalised_value": field.normalised_value,
            "corrected_value": field.corrected_value,
            "validation_flags": flags,
        }
        if payload.decision == "accept_extraction":
            field.corrected_value = None
            field.corrected_by = None
            field.corrected_at = None
        new_flags = [flag for flag in flags if flag != "correction_conflict"]
        field.validation_flags = new_flags or None
        field.needs_review = bool(new_flags)
        record_audit(
            db,
            "extracted_field",
            str(field.id),
            action,
            before=before,
            after={
                "decision": payload.decision,
                "corrected_value": field.corrected_value,
                "validation_flags": field.validation_flags,
                "needs_review": field.needs_review,
            },
            reason=payload.reason,
            actor=settings.actor,
        )
    else:
        if payload.line_item_id is None or payload.key not in RAW_LINE_KEYS:
            raise AppError(
                422,
                "invalid_conflict_resolution",
                "line_item_id and a valid line key are required for a line conflict.",
            )
        item = next((row for row in doc.line_items if row.id == payload.line_item_id), None)
        if item is None:
            raise AppError(
                404,
                "line_item_not_found",
                f"Line item {payload.line_item_id} was not found for this document.",
            )
        flags = list(item.validation_flags or [])
        attr = f"{payload.key}_corrected"
        corrected = getattr(item, attr)
        open_keys = open_line_conflict_keys(db, item.id)
        if (
            "correction_conflict" not in flags
            or corrected is None
            or (open_keys and payload.key not in open_keys)
        ):
            raise AppError(
                422,
                "conflict_not_found",
                "The selected line value has no open correction conflict.",
            )
        before = {
            "field": payload.key,
            "raw_value": getattr(item, f"{payload.key}_raw"),
            "normalised_value": getattr(item, f"{payload.key}_norm"),
            "corrected_value": corrected,
            "validation_flags": flags,
        }
        if payload.decision == "accept_extraction":
            setattr(item, attr, None)
        open_keys.discard(payload.key)
        remaining = [
            key
            for key in RAW_LINE_KEYS
            if key in open_keys
            and getattr(item, f"{key}_corrected") is not None
            and not _line_correction_matches(
                key, getattr(item, f"{key}_corrected"), getattr(item, f"{key}_norm")
            )
        ]
        new_flags = [flag for flag in flags if flag != "correction_conflict"]
        if remaining:
            new_flags.append("correction_conflict")
        item.validation_flags = new_flags or None
        item.needs_review = bool(new_flags)
        if _any_line_correction(item):
            item.corrected_by = settings.actor
            item.corrected_at = now
        else:
            item.corrected_by = None
            item.corrected_at = None
        record_audit(
            db,
            "line_item",
            str(item.id),
            action,
            before=before,
            after={
                "field": payload.key,
                "decision": payload.decision,
                "corrected_value": getattr(item, attr),
                "validation_flags": item.validation_flags,
                "needs_review": item.needs_review,
            },
            reason=payload.reason,
            actor=settings.actor,
        )

    sync_document_lookup_fields(doc)
    db.commit()
    db.refresh(doc)
    return _extraction_out(db, doc)


def _any_line_correction(item: LineItem) -> bool:
    for key in ("sku", "description", "unit", "quantity", "ordered_qty", "received_qty",
                "accepted_qty", "rejected_qty", "unit_price", "tax_rate", "line_amount"):
        if getattr(item, f"{key}_corrected") is not None:
            return True
    return False


@router.patch("/{document_id}/extraction", response_model=ExtractionOut)
def correct_extraction(
    document_id: int,
    payload: ExtractionPatch,
    request: Request,
    db: Session = Depends(get_db),
) -> ExtractionOut:
    settings: Settings = request.app.state.settings
    doc = _get_document(db, document_id)
    fields_by_name = {item.field_name: item for item in doc.extracted_fields}
    items_by_id = {item.id: item for item in doc.line_items}
    now = utcnow()

    for correction in payload.fields:
        item = fields_by_name.get(correction.field_name)
        if item is None:
            raise AppError(
                404,
                "field_not_found",
                f"Extracted field '{correction.field_name}' was not found for this document.",
            )
        new_value = None
        if correction.corrected_value is not None:
            stripped = correction.corrected_value.strip()
            if stripped != "":
                if correction.field_name in NUMERIC_HEADER_FIELDS:
                    try:
                        new_value = normalize_money(stripped, correction.field_name)
                    except ValueError as exc:
                        raise AppError(
                            422,
                            "invalid_correction",
                            f"Invalid correction for '{correction.field_name}': {exc}",
                        ) from exc
                else:
                    new_value = stripped
        old_value = item.corrected_value
        if new_value == old_value:
            continue
        before = {
            "field_name": item.field_name,
            "raw_value": item.raw_value,
            "normalised_value": item.normalised_value,
            "corrected_value": old_value,
        }
        item.corrected_value = new_value
        item.corrected_by = settings.actor if new_value is not None else None
        item.corrected_at = now if new_value is not None else None
        record_audit(
            db,
            "extracted_field",
            str(item.id),
            "extracted_field_corrected",
            before=before,
            after={"corrected_value": new_value},
            reason=payload.reason,
            actor=settings.actor,
        )

    for patch in payload.line_items:
        item = items_by_id.get(patch.id)
        if item is None:
            raise AppError(
                404,
                "line_item_not_found",
                f"Line item {patch.id} was not found for this document.",
            )
        updates = patch.model_dump(exclude_unset=True, exclude={"id"})
        for key, value in updates.items():
            new_value: str | None = None
            if value is not None:
                stripped = str(value).strip()
                if stripped != "":
                    try:
                        if key in QUANTITY_KEYS:
                            new_value = normalize_quantity(stripped, key)
                        elif key in MONEY_KEYS:
                            new_value = normalize_money(stripped, key)
                        elif key == "tax_rate":
                            new_value = normalize_tax_rate(stripped, key)
                        else:
                            new_value = stripped
                    except ValueError as exc:
                        raise AppError(
                            422,
                            "invalid_correction",
                            f"Invalid correction for '{key}': {exc}",
                        ) from exc
            attr = f"{key}_corrected"
            old_value = getattr(item, attr)
            if new_value == old_value:
                continue
            before = {
                "field": key,
                "raw_value": getattr(item, f"{key}_raw"),
                "normalised_value": getattr(item, f"{key}_norm"),
                "corrected_value": old_value,
            }
            setattr(item, attr, new_value)
            record_audit(
                db,
                "line_item",
                str(item.id),
                "line_item_corrected",
                before=before,
                after={"field": key, "corrected_value": new_value},
                reason=payload.reason,
                actor=settings.actor,
            )
        if _any_line_correction(item):
            item.corrected_by = settings.actor
            item.corrected_at = now
        else:
            item.corrected_by = None
            item.corrected_at = None

    sync_document_lookup_fields(doc)
    db.commit()
    db.refresh(doc)
    return _extraction_out(db, doc)


@router.delete("/{document_id}", status_code=204)
def delete_document_route(
    document_id: int,
    request: Request,
    confirm: bool = Query(False),
    reason: str | None = Query(default=None, max_length=500),
    db: Session = Depends(get_db),
) -> Response:
    if not confirm:
        raise AppError(
            400,
            "confirmation_required",
            "Deletion requires explicit confirmation. Send confirm=true.",
        )
    settings: Settings = request.app.state.settings
    storage: Storage = request.app.state.storage
    cleanup_errors: list[str] = []
    deleted = delete_document(
        db,
        settings,
        storage,
        document_id,
        reason=reason,
        cleanup_errors=cleanup_errors,
    )
    if not deleted:
        raise AppError(404, "document_not_found", "Document not found.")
    if cleanup_errors:
        raise AppError(
            500,
            "cleanup_incomplete",
            "The document record was removed, but some local files could not be deleted "
            f"({', '.join(cleanup_errors)}). Close any open viewer and check local storage.",
        )
    return Response(status_code=204)
