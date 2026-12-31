"""Document ingestion, extraction persistence and deletion services.

Route handlers stay thin. This module runs the native extraction pipeline, saves
structured fields and line items with provenance, and handles confirmed deletion.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import utcnow
from app.models import AuditLog, Document, ExtractedField, Job, LineItem
from app.services.audit import record_audit
from app.services.classify import classify_text
from app.services.extract.fields import ExtractedFieldData, extract_header_fields
from app.services.extract.native_pdf import (
    MIN_USABLE_TEXT_CHARS,
    PageText,
    extract_native_pdf,
)
from app.services.extract.ocr import (
    OcrError,
    OcrUnavailableError,
    format_extractor_version,
    run_ocr_for_image,
    run_ocr_for_pdf_pages,
    scale_bbox,
)
from app.services.extract.tables import (
    DOC_KEY_TO_TYPE,
    ExtractedRow,
    detect_layout,
    extract_table_rows,
)
from app.services.duplicates import sync_document_lookup_fields
from app.services.storage import Storage

RAW_LINE_KEYS = (
    "sku",
    "description",
    "unit",
    "quantity",
    "ordered_qty",
    "received_qty",
    "accepted_qty",
    "rejected_qty",
    "unit_price",
    "tax_rate",
    "line_amount",
)


@dataclass
class StructuredExtraction:
    effective_doc_type: str
    fields: list[ExtractedFieldData] = field(default_factory=list)
    line_items: list[ExtractedRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    template: str | None = None


def extract_structured(pages: list[PageText], doc_type: str) -> StructuredExtraction:
    """Run layout detection, field extraction and line-item grouping on all pages.

    Header fields are merged across pages: the first real value wins, so repeated
    party blocks on continuation pages are not duplicated. Totals boxes on a
    later page fill only fields that page 1 did not have. Each page with a known
    table header contributes rows; row numbering stays continuous across pages.
    Pages that contain a table for a different document type are ignored.
    """
    if not pages:
        return StructuredExtraction(
            effective_doc_type=doc_type,
            warnings=["no_pages"],
        )
    from app.services.extract.native_pdf import fragments_from_page

    page_fragments = [(page, fragments_from_page(page)) for page in pages]
    page_by_number = {page.number: page for page in pages}
    layouts = [
        detect_layout(
            fragments,
            y_tolerance=7.0 if page.method == "ocr" else 2.5,
            doc_type=doc_type,
        )
        for page, fragments in page_fragments
    ]
    main_layout = next((layout for layout in layouts if layout is not None), None)
    warnings: list[str] = []
    effective_type = doc_type
    template = None

    if main_layout is not None:
        template = main_layout.template
        layout_type = DOC_KEY_TO_TYPE[main_layout.doc_key]
        if effective_type == "unknown":
            effective_type = layout_type
            warnings.append("document_type_detected_from_layout")
        elif effective_type != layout_type:
            warnings.append("layout_document_type_mismatch")
    else:
        warnings.append("line_items_not_found")

    merged_fields: dict[str, ExtractedFieldData] = {}
    field_order: list[str] = []
    main_doc_key = main_layout.doc_key if main_layout is not None else None
    for (page, _fragments), layout in zip(page_fragments, layouts):
        if layout is not None and main_doc_key is not None and layout.doc_key != main_doc_key:
            if "unrelated_page_ignored" not in warnings:
                warnings.append("unrelated_page_ignored")
            continue
        for item in extract_header_fields(page, effective_type):
            existing = merged_fields.get(item.field_name)
            if existing is None:
                merged_fields[item.field_name] = item
                field_order.append(item.field_name)
            elif existing.raw_value is None and item.raw_value is not None:
                merged_fields[item.field_name] = item
    fields = [merged_fields[name] for name in field_order]

    line_items: list[ExtractedRow] = []
    for (page, _fragments), layout in zip(page_fragments, layouts):
        if layout is None:
            continue
        if main_doc_key is not None and layout.doc_key != main_doc_key:
            continue
        line_items.extend(extract_table_rows(page, layout, start_index=len(line_items)))

    # Map virtual image extraction coordinates back to exact original image pixels.
    for item in fields:
        src_page = page_by_number.get(item.page)
        if src_page is not None and (src_page.coord_scale_x != 1.0 or src_page.coord_scale_y != 1.0):
            scaled = scale_bbox(item.bbox, src_page.coord_scale_x, src_page.coord_scale_y)
            if scaled is not None:
                item.bbox = scaled
    for row in line_items:
        src_page = page_by_number.get(row.page)
        if src_page is not None and (src_page.coord_scale_x != 1.0 or src_page.coord_scale_y != 1.0):
            scaled = scale_bbox(row.bbox, src_page.coord_scale_x, src_page.coord_scale_y)
            if scaled is not None:
                row.bbox = scaled

    if any(p.has_unmapped_ocr for p in pages):
        warnings.append("ocr_evidence_unmapped")

    if not fields:
        warnings.append("no_recognized_fields")
    return StructuredExtraction(
        effective_doc_type=effective_type,
        fields=fields,
        line_items=line_items,
        warnings=warnings,
        template=template,
    )


def _norm_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).lower().split())
    return text or None


def _old_sku(row: LineItem) -> str | None:
    value = row.sku_corrected if row.sku_corrected is not None else row.sku_norm
    text = " ".join(str(value).upper().split()) if value is not None else ""
    return text or None


def _old_desc(row: LineItem) -> str | None:
    value = row.description_corrected if row.description_corrected is not None else row.description_norm
    return _norm_text(value)


def _old_has_correction(row: LineItem) -> bool:
    return any(getattr(row, f"{key}_corrected") is not None for key in RAW_LINE_KEYS)


def _field_correction_matches(field_name: str, corrected: str, new_value: str | None) -> bool:
    if new_value is None:
        return False
    if field_name in ("taxable_subtotal", "cgst", "sgst", "igst", "stated_total"):
        try:
            from decimal import Decimal

            return Decimal(str(corrected).replace(",", "").strip()) == Decimal(
                str(new_value).replace(",", "").strip()
            )
        except Exception:
            return str(corrected).strip() == str(new_value).strip()
    if field_name in ("supplier_gstin", "buyer_gstin"):
        return str(corrected).strip().upper() == str(new_value).strip().upper()
    return _norm_text(corrected) == _norm_text(new_value)


def _same_field_value(field_name: str, first: str | None, second: str | None) -> bool:
    if first is None and second is None:
        return True
    if first is None or second is None:
        return False
    return _field_correction_matches(field_name, first, second)


def _same_line_value(key: str, first: str | None, second: str | None) -> bool:
    if first is None and second is None:
        return True
    if first is None or second is None:
        return False
    return _line_correction_matches(key, first, second)


def _line_correction_matches(key: str, corrected: str, new_value: str | None) -> bool:
    if new_value is None:
        return False
    if key in (
        "quantity",
        "ordered_qty",
        "received_qty",
        "accepted_qty",
        "rejected_qty",
        "unit_price",
        "line_amount",
        "tax_rate",
    ):
        try:
            from decimal import Decimal

            return Decimal(str(corrected).replace(",", "").strip()) == Decimal(
                str(new_value).replace(",", "").strip()
            )
        except Exception:
            return str(corrected).strip() == str(new_value).strip()
    if key in ("sku", "unit"):
        return " ".join(str(corrected).upper().split()) == " ".join(str(new_value).upper().split())
    return _norm_text(corrected) == _norm_text(new_value)


def open_line_conflict_keys(session: Session, line_item_id: int) -> set[str]:
    """Recover exact unresolved conflicting line-item field keys from AuditLog."""
    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.entity == "line_item",
            AuditLog.entity_id == str(line_item_id),
            AuditLog.action.in_(
                (
                    "extraction_line_correction_conflict",
                    "extraction_correction_kept",
                    "extraction_correction_replaced",
                    "extraction_line_correction_conflict_resolved",
                )
            ),
        )
        .order_by(AuditLog.id)
    ).all()
    open_keys: set[str] = set()
    for row in rows:
        after = row.after_value if isinstance(row.after_value, dict) else {}
        before = row.before_value if isinstance(row.before_value, dict) else {}
        if row.action == "extraction_line_correction_conflict":
            for name in after.get("conflicting_corrected_fields") or ():
                if isinstance(name, str) and name.endswith("_corrected"):
                    key = name[: -len("_corrected")]
                    if key in RAW_LINE_KEYS:
                        open_keys.add(key)
        elif row.action in ("extraction_correction_kept", "extraction_correction_replaced"):
            key = after.get("field") or before.get("field")
            if isinstance(key, str):
                open_keys.discard(key)
        elif row.action == "extraction_line_correction_conflict_resolved":
            resolved = after.get("resolved_fields")
            if isinstance(resolved, list):
                for name in resolved:
                    if isinstance(name, str) and name.endswith("_corrected"):
                        open_keys.discard(name[: -len("_corrected")])
            else:
                open_keys.clear()
    return open_keys


def _pair_line_items(
    old_rows: list[LineItem], new_rows: list[ExtractedRow]
) -> tuple[list[tuple[LineItem, ExtractedRow]], set[int], set[int]]:
    """Pair old stored rows with newly extracted rows without dropping corrections."""
    used_old: set[int] = set()
    used_new: set[int] = set()
    pairs: list[tuple[LineItem, ExtractedRow]] = []

    # Pass A: effective SKU.
    for new_index, new_row in enumerate(new_rows):
        new_sku = (new_row.norm.get("sku") or "").strip().upper() or None
        if not new_sku:
            continue
        for old_index, old_row in enumerate(old_rows):
            if old_index in used_old:
                continue
            if _old_sku(old_row) == new_sku:
                pairs.append((old_row, new_row))
                used_old.add(old_index)
                used_new.add(new_index)
                break

    # Pass B: effective description, unless SKUs conflict.
    for new_index, new_row in enumerate(new_rows):
        if new_index in used_new:
            continue
        new_desc = _norm_text(new_row.norm.get("description"))
        if not new_desc:
            continue
        new_sku = (new_row.norm.get("sku") or "").strip().upper() or None
        for old_index, old_row in enumerate(old_rows):
            if old_index in used_old:
                continue
            old_sku = _old_sku(old_row)
            if old_sku and new_sku and old_sku != new_sku:
                continue
            if _old_desc(old_row) == new_desc:
                pairs.append((old_row, new_row))
                used_old.add(old_index)
                used_new.add(new_index)
                break

    # Pass C: same row position for rows that carry a user correction.
    for new_index, new_row in enumerate(new_rows):
        if new_index in used_new:
            continue
        new_sku = (new_row.norm.get("sku") or "").strip().upper() or None
        for old_index, old_row in enumerate(old_rows):
            if old_index in used_old:
                continue
            if not _old_has_correction(old_row):
                continue
            if old_row.row_index != new_row.row_index:
                continue
            old_sku = _old_sku(old_row)
            if old_sku and new_sku and old_sku != new_sku:
                continue
            pairs.append((old_row, new_row))
            used_old.add(old_index)
            used_new.add(new_index)
            break

    return pairs, used_old, used_new


def _fail_document(doc: Document, extraction_status: str, message: str) -> None:
    doc.status = "failed"
    doc.extraction_status = extraction_status
    doc.error_message = message
    doc.processed_at = utcnow()
    doc.updated_at = utcnow()


def process_document(
    session: Session,
    settings: Settings,
    storage: Storage,
    document_id: int,
) -> dict:
    """Process one stored document while serialized against concurrent deletion."""
    with _get_document_lock(int(document_id)):
        return _process_document_locked(session, settings, storage, document_id)


def _process_document_locked(
    session: Session,
    settings: Settings,
    storage: Storage,
    document_id: int,
) -> dict:
    """Process one stored document: native text, classification and extraction.

    Uses the caller's database session. Returns a small outcome dictionary.
    """
    doc = session.get(Document, document_id)
    if doc is None:
        return {"ok": False, "error": "The document no longer exists."}

    doc.status = "validating"
    doc.updated_at = utcnow()
    session.commit()

    try:
        data = storage.read(doc.storage_key)
    except (FileNotFoundError, ValueError):
        _fail_document(doc, "failed", "The stored file is missing.")
        session.commit()
        return {"ok": False, "error": doc.error_message}

    doc.status = "extracting"
    doc.updated_at = utcnow()
    session.commit()

    pages: list[PageText]
    extraction_method: str
    extractor_version: str

    if doc.media_type != "application/pdf":
        try:
            ocr_page, ocr_result = run_ocr_for_image(data, doc.media_type, settings)
        except OcrUnavailableError as exc:
            doc.needs_ocr = True
            doc.extraction_method = None
            _fail_document(doc, "requires_ocr", str(exc))
            session.commit()
            return {"ok": False, "error": doc.error_message, "requires_ocr": True}
        except OcrError as exc:
            doc.needs_ocr = True
            doc.extraction_method = "ocr"
            _fail_document(doc, "failed", str(exc))
            session.commit()
            return {"ok": False, "error": doc.error_message, "requires_ocr": True}
        except Exception:
            doc.needs_ocr = True
            doc.extraction_method = "ocr"
            _fail_document(doc, "failed", "The image could not be processed with offline OCR.")
            session.commit()
            return {"ok": False, "error": doc.error_message, "requires_ocr": True}

        doc.page_count = 1
        doc.raw_text = ocr_page.text
        extraction_method = "ocr"
        extractor_version = format_extractor_version(
            settings.extractor_version, ocr_result.engine, ocr_result.version, mixed=False
        )
        doc.extraction_method = extraction_method
        doc.extractor_version = extractor_version
        doc.updated_at = utcnow()

        if len("".join(ocr_page.text.split())) < MIN_USABLE_TEXT_CHARS:
            doc.needs_ocr = True
            _fail_document(
                doc,
                "failed",
                "No readable text was found by offline OCR. Check the image quality or handle this document manually.",
            )
            session.commit()
            return {"ok": False, "error": doc.error_message, "requires_ocr": True}
        pages = [ocr_page]
    else:
        try:
            native = extract_native_pdf(data)
        except Exception:
            _fail_document(doc, "failed", "The PDF could not be processed.")
            session.commit()
            return {"ok": False, "error": doc.error_message}

        doc.page_count = len(native.pages)
        ocr_page_numbers = [
            page.number
            for page in native.pages
            if len("".join(page.text.split())) < MIN_USABLE_TEXT_CHARS
        ]

        if not ocr_page_numbers:
            pages = native.pages
            extraction_method = "native"
            extractor_version = settings.extractor_version
            doc.raw_text = native.full_text
            doc.extraction_method = extraction_method
            doc.extractor_version = extractor_version
            doc.updated_at = utcnow()
        else:
            try:
                ocr_pages_map, ocr_result = run_ocr_for_pdf_pages(
                    data, ocr_page_numbers, settings
                )
            except OcrUnavailableError as exc:
                doc.raw_text = native.full_text
                doc.needs_ocr = True
                doc.extraction_method = "native" if len(ocr_page_numbers) < len(native.pages) else None
                doc.extractor_version = settings.extractor_version
                _fail_document(doc, "requires_ocr", str(exc))
                session.commit()
                return {"ok": False, "error": doc.error_message, "requires_ocr": True}
            except OcrError as exc:
                doc.raw_text = native.full_text
                doc.needs_ocr = True
                doc.extraction_method = "mixed" if len(ocr_page_numbers) < len(native.pages) else "ocr"
                _fail_document(doc, "failed", str(exc))
                session.commit()
                return {"ok": False, "error": doc.error_message, "requires_ocr": True}
            except Exception:
                doc.raw_text = native.full_text
                doc.needs_ocr = True
                doc.extraction_method = "mixed" if len(ocr_page_numbers) < len(native.pages) else "ocr"
                _fail_document(doc, "failed", "Offline OCR failed while processing this PDF.")
                session.commit()
                return {"ok": False, "error": doc.error_message, "requires_ocr": True}

            pages = [ocr_pages_map.get(page.number, page) for page in native.pages]
            is_mixed = len(ocr_page_numbers) < len(native.pages)
            extraction_method = "mixed" if is_mixed else "ocr"
            extractor_version = format_extractor_version(
                settings.extractor_version,
                ocr_result.engine,
                ocr_result.version,
                mixed=is_mixed,
            )
            doc.raw_text = "\f".join(page.text for page in pages)
            doc.extraction_method = extraction_method
            doc.extractor_version = extractor_version
            doc.updated_at = utcnow()

            total_chars = sum(len("".join(page.text.split())) for page in pages)
            if total_chars < MIN_USABLE_TEXT_CHARS:
                doc.needs_ocr = True
                _fail_document(
                    doc,
                    "failed",
                    "No readable text was found by offline OCR. Check the scan quality or handle this document manually.",
                )
                session.commit()
                return {"ok": False, "error": doc.error_message, "requires_ocr": True}

    first_page_text = pages[0].text if pages else ""
    if doc.doc_type_source != "user" and doc.document_type == "unknown":
        result = classify_text(first_page_text)
        doc.predicted_document_type = result.document_type
        doc.document_type = result.document_type
        doc.classification_method = result.method
        doc.classification_evidence = result.evidence

    structured = extract_structured(pages, doc.document_type)
    if (
        doc.doc_type_source != "user"
        and doc.document_type == "unknown"
        and structured.effective_doc_type != "unknown"
    ):
        doc.document_type = structured.effective_doc_type
        doc.predicted_document_type = structured.effective_doc_type

    low_conf_threshold = settings.ocr_low_confidence_threshold
    any_low_ocr = False
    any_unmapped_ocr = "ocr_evidence_unmapped" in structured.warnings
    for item in structured.fields:
        if item.method != "ocr":
            continue
        if item.confidence is not None and item.confidence < low_conf_threshold:
            if "low_ocr_confidence" not in item.validation_flags:
                item.validation_flags.append("low_ocr_confidence")
            any_low_ocr = True
        if not item.bbox or len(item.bbox) != 4:
            if "ocr_evidence_unmapped" not in item.validation_flags:
                item.validation_flags.append("ocr_evidence_unmapped")
            any_unmapped_ocr = True
    for row_item in structured.line_items:
        if row_item.method != "ocr":
            continue
        if row_item.confidence is not None and row_item.confidence < low_conf_threshold:
            if "low_ocr_confidence" not in row_item.validation_flags:
                row_item.validation_flags.append("low_ocr_confidence")
            any_low_ocr = True
        if not row_item.bbox or len(row_item.bbox) != 4:
            if "ocr_evidence_unmapped" not in row_item.validation_flags:
                row_item.validation_flags.append("ocr_evidence_unmapped")
            any_unmapped_ocr = True
    if any_low_ocr and "ocr_low_confidence" not in structured.warnings:
        structured.warnings.append("ocr_low_confidence")
    if any_unmapped_ocr and "ocr_evidence_unmapped" not in structured.warnings:
        structured.warnings.append("ocr_evidence_unmapped")

    # Reprocessing rebuilds raw and normalised extraction values from the stored
    # file, but never deletes a user correction or its audit history. If new
    # extraction results conflict with an existing correction, the row is
    # flagged "correction_conflict" and marked for review.
    preserved_fields = 0
    preserved_lines = 0
    field_conflicts = 0
    line_conflicts = 0

    existing_fields = {item.field_name: item for item in list(doc.extracted_fields)}
    new_fields = {item.field_name: item for item in structured.fields}
    for name, row in list(existing_fields.items()):
        if name in new_fields:
            continue
        if row.corrected_value is not None:
            flags = list(row.validation_flags or [])
            if "correction_source_missing" not in flags:
                flags.append("correction_source_missing")
            row.validation_flags = flags
            row.needs_review = True
            preserved_fields += 1
            record_audit(
                session,
                "extracted_field",
                str(row.id),
                "extraction_correction_source_missing",
                before={
                    "field_name": name,
                    "raw_value": row.raw_value,
                    "normalised_value": row.normalised_value,
                    "corrected_value": row.corrected_value,
                },
                after={"needs_review": True, "validation_flags": flags},
                actor=settings.actor,
            )
        else:
            doc.extracted_fields.remove(row)
    session.flush()

    for name, item in new_fields.items():
        row = existing_fields.get(name)
        if row is None:
            doc.extracted_fields.append(
                ExtractedField(
                    field_name=name,
                    raw_value=item.raw_value,
                    normalised_value=item.normalised_value,
                    corrected_value=None,
                    page=item.page,
                    bbox=item.bbox,
                    source_text=item.source_text,
                    method=item.method,
                    confidence=item.confidence,
                    validation_flags=item.validation_flags or None,
                    needs_review=bool(item.validation_flags),
                )
            )
            continue
        old_conflict = "correction_conflict" in (row.validation_flags or [])
        flags = list(item.validation_flags or [])
        extraction_changed = not _same_field_value(
            name, row.normalised_value, item.normalised_value
        )
        conflict = (
            row.corrected_value is not None
            and (extraction_changed or old_conflict)
            and not _field_correction_matches(name, row.corrected_value, item.normalised_value)
        )
        if conflict:
            flags.append("correction_conflict")
            field_conflicts += 1
        if row.corrected_value is not None:
            preserved_fields += 1
        before = {
            "field_name": name,
            "raw_value": row.raw_value,
            "normalised_value": row.normalised_value,
            "corrected_value": row.corrected_value,
        }
        row.raw_value = item.raw_value
        row.normalised_value = item.normalised_value
        row.page = item.page
        row.bbox = item.bbox
        row.source_text = item.source_text
        row.method = item.method
        row.confidence = item.confidence
        row.validation_flags = flags or None
        row.needs_review = bool(flags)
        if conflict and not old_conflict:
            record_audit(
                session,
                "extracted_field",
                str(row.id),
                "extraction_correction_conflict",
                before=before,
                after={
                    "raw_value": row.raw_value,
                    "normalised_value": row.normalised_value,
                    "corrected_value": row.corrected_value,
                    "validation_flags": flags,
                    "needs_review": True,
                },
                actor=settings.actor,
            )
        elif old_conflict and not conflict:
            record_audit(
                session,
                "extracted_field",
                str(row.id),
                "extraction_correction_conflict_resolved",
                before=before,
                after={
                    "raw_value": row.raw_value,
                    "normalised_value": row.normalised_value,
                    "corrected_value": row.corrected_value,
                    "validation_flags": flags,
                    "needs_review": bool(flags),
                },
                actor=settings.actor,
            )
    session.flush()

    old_rows = sorted(list(doc.line_items), key=lambda item: (item.row_index, item.id))
    original_index = {id(item): item.row_index for item in old_rows}
    new_rows = list(structured.line_items)
    pairs, used_old, used_new = _pair_line_items(old_rows, new_rows)

    # Move old rows to safe temporary indexes so the unique (document, row_index)
    # constraint cannot collide while rows are renumbered.
    for position, row in enumerate(old_rows):
        row.row_index = -(position + 1)
    session.flush()

    max_index = max(
        [new_row.row_index for _old, new_row in pairs]
        + [new_row.row_index for new_row in new_rows],
        default=-1,
    )
    orphan_next = max_index + 1
    for old_index, old_row in enumerate(old_rows):
        if old_index in used_old:
            continue
        if _old_has_correction(old_row):
            old_row.row_index = orphan_next
            orphan_next += 1
            flags = list(old_row.validation_flags or [])
            if "correction_source_missing" not in flags:
                flags.append("correction_source_missing")
            old_row.validation_flags = flags
            old_row.needs_review = True
            preserved_lines += 1
            record_audit(
                session,
                "line_item",
                str(old_row.id),
                "extraction_line_correction_source_missing",
                before={
                    "row_index": original_index[id(old_row)],
                    "sku_norm": old_row.sku_norm,
                    "description_norm": old_row.description_norm,
                },
                after={"needs_review": True, "validation_flags": flags},
                actor=settings.actor,
            )
        else:
            doc.line_items.remove(old_row)
    session.flush()

    for old_row, new_row in pairs:
        old_conflict = "correction_conflict" in (old_row.validation_flags or [])
        open_keys = open_line_conflict_keys(session, old_row.id) if old_conflict else set()
        flags = list(new_row.validation_flags or [])
        conflict_fields: list[str] = []
        for key in RAW_LINE_KEYS:
            corrected = getattr(old_row, f"{key}_corrected")
            if corrected is None:
                continue
            new_value = new_row.norm.get(key)
            old_value = getattr(old_row, f"{key}_norm")
            if (
                not _same_line_value(key, old_value, new_value) or key in open_keys
            ) and not _line_correction_matches(key, corrected, new_value):
                conflict_fields.append(key)
        conflict = bool(conflict_fields)
        new_conflict_fields = [key for key in conflict_fields if key not in open_keys]
        resolved_auto_keys = [key for key in open_keys if key not in conflict_fields]
        if conflict:
            flags.append("correction_conflict")
            line_conflicts += 1
        if _old_has_correction(old_row):
            preserved_lines += 1
        before = {
            "row_index": original_index[id(old_row)],
            "page": old_row.page,
            **{f"{key}_raw": getattr(old_row, f"{key}_raw") for key in RAW_LINE_KEYS},
            **{f"{key}_norm": getattr(old_row, f"{key}_norm") for key in RAW_LINE_KEYS},
        }
        old_row.row_index = new_row.row_index
        old_row.page = new_row.page
        old_row.bbox = new_row.bbox
        old_row.method = new_row.method
        old_row.confidence = new_row.confidence
        for key in RAW_LINE_KEYS:
            setattr(old_row, f"{key}_raw", new_row.raw.get(key))
            setattr(old_row, f"{key}_norm", new_row.norm.get(key))
        old_row.validation_flags = flags or None
        old_row.needs_review = bool(flags)
        if new_conflict_fields:
            record_audit(
                session,
                "line_item",
                str(old_row.id),
                "extraction_line_correction_conflict",
                before=before,
                after={
                    "row_index": old_row.row_index,
                    "validation_flags": flags,
                    "needs_review": True,
                    "conflicting_corrected_fields": [
                        f"{key}_corrected" for key in new_conflict_fields
                    ],
                },
                actor=settings.actor,
            )
        if resolved_auto_keys:
            record_audit(
                session,
                "line_item",
                str(old_row.id),
                "extraction_line_correction_conflict_resolved",
                before=before,
                after={
                    "row_index": old_row.row_index,
                    "validation_flags": flags,
                    "needs_review": bool(flags),
                    "resolved_fields": [
                        f"{key}_corrected" for key in resolved_auto_keys
                    ],
                },
                actor=settings.actor,
            )
    session.flush()

    for new_index, row in enumerate(new_rows):
        if new_index in used_new:
            continue
        payload: dict = {
            "row_index": row.row_index,
            "page": row.page,
            "bbox": row.bbox,
            "method": row.method,
            "confidence": row.confidence,
            "validation_flags": row.validation_flags or None,
            "needs_review": bool(row.validation_flags),
        }
        for key in RAW_LINE_KEYS:
            payload[f"{key}_raw"] = row.raw.get(key)
            payload[f"{key}_norm"] = row.norm.get(key)
        doc.line_items.append(LineItem(**payload))

    sync_document_lookup_fields(doc, allow_column_fallback=False)

    doc.extraction_status = "extracted"
    doc.needs_ocr = False
    doc.status = "awaiting_review"
    doc.error_message = None
    doc.extraction_warnings = structured.warnings or None
    doc.processed_at = utcnow()
    doc.updated_at = utcnow()

    record_audit(
        session,
        "document",
        str(doc.id),
        "extraction_completed",
        after={
            "extractor_version": extractor_version,
            "extraction_method": extraction_method,
            "extracted_fields": len(structured.fields),
            "line_items": len(structured.line_items),
            "template": structured.template,
            "preserved_field_corrections": preserved_fields,
            "preserved_line_corrections": preserved_lines,
            "field_correction_conflicts": field_conflicts,
            "line_correction_conflicts": line_conflicts,
        },
        actor=settings.actor,
    )
    session.commit()
    return {"ok": True, "warnings": structured.warnings}


def document_reconciliation_status(session: Session, doc: Document) -> str | None:
    if doc.transaction_id is None:
        return None
    from app.models import Transaction

    transaction = session.get(Transaction, doc.transaction_id)
    return transaction.status if transaction is not None else None


def _get_document_lock(document_id: int):
    from app.services.locks import document_lock

    return document_lock(document_id)


def delete_document(
    session: Session,
    settings: Settings,
    storage: Storage,
    document_id: int,
    *,
    reason: str | None = None,
    cleanup_errors: list[str] | None = None,
) -> bool:
    """Delete a document and its application-managed data.

    Lock hierarchy (strictly ordered to prevent deadlocks):
        transaction_lock(txn_id) -> document_lock(doc_id) -> sorted run_locks

    Removes the original file, derived page images, cached PDF reports for linked
    reconciliation runs, extraction rows, jobs and earlier audit rows that may hold
    extracted content. Writes one deletion audit event with non-sensitive metadata
    only. If any post-commit cleanup fails, records a durable
    `document_cleanup_incomplete` audit row containing opaque identifiers only
    (`storage_key`, `affected_run_ids`, `failed_artifacts`) so the local
    maintenance command (`backend/cleanup_pending.py`) can retry safely.
    """
    from contextlib import ExitStack

    from app.models import ReconciliationRun, Transaction
    from app.services.locks import acquire_run_locks, document_lock, transaction_lock
    from app.services.report import remove_cached_report_for_run
    from app.services.transactions import missing_document_types

    for _attempt in range(3):
        peek_txn_id = session.scalar(
            select(Document.transaction_id).where(Document.id == document_id)
        )
        with ExitStack() as stack:
            if peek_txn_id is not None:
                stack.enter_context(transaction_lock(peek_txn_id))
            stack.enter_context(document_lock(int(document_id)))
            doc = session.get(Document, document_id, populate_existing=True)
            if doc is None:
                return False
            if doc.transaction_id != peek_txn_id:
                # Document was linked/unlinked concurrently before acquiring locks; retry.
                session.expire(doc)
                continue

            linked_transaction_id = doc.transaction_id
            affected_run_ids: list[int] = []
            if linked_transaction_id is not None:
                # Protected by transaction_lock(linked_transaction_id): no concurrent
                # reconcile_transaction() can insert a new run outside this set.
                affected_run_ids = list(
                    session.scalars(
                        select(ReconciliationRun.id).where(
                            ReconciliationRun.transaction_id == linked_transaction_id
                        )
                    ).all()
                )

            stack.enter_context(acquire_run_locks(affected_run_ids))
            storage_key = doc.storage_key
            field_ids = [str(item.id) for item in doc.extracted_fields]
            line_ids = [str(item.id) for item in doc.line_items]
            audit_metadata = {
                "document_type": doc.document_type,
                "media_type": doc.media_type,
                "size_bytes": doc.size_bytes,
                "page_count": doc.page_count,
                "extracted_fields_removed": len(field_ids),
                "line_items_removed": len(line_ids),
            }

            # Earlier audit rows can hold extracted field values; remove them with the document.
            conditions = [
                and_(AuditLog.entity == "document", AuditLog.entity_id == str(doc.id)),
            ]
            if line_ids:
                conditions.append(
                    and_(AuditLog.entity == "line_item", AuditLog.entity_id.in_(line_ids))
                )
            if field_ids:
                conditions.append(
                    and_(AuditLog.entity == "extracted_field", AuditLog.entity_id.in_(field_ids))
                )
            session.execute(delete(AuditLog).where(or_(*conditions)))
            session.execute(
                delete(Job).where(Job.target_type == "document", Job.target_id == doc.id)
            )

            session.delete(doc)
            session.flush()
            record_audit(
                session,
                "document",
                str(document_id),
                "document_deleted",
                before=audit_metadata,
                after=None,
                reason=reason,
                actor=settings.actor,
            )

            # A deleted linked document leaves the transaction incomplete. Earlier runs
            # and findings stay for history, but their source evidence is now unavailable.
            if linked_transaction_id is not None:
                transaction = session.get(Transaction, linked_transaction_id)
                if transaction is not None:
                    session.expire(transaction, ["documents"])
                    old_status = transaction.status
                    transaction.status = "Incomplete"
                    transaction.updated_at = utcnow()
                    missing_roles = missing_document_types(transaction)
                    session.flush()
                    record_audit(
                        session,
                        "transaction",
                        str(transaction.id),
                        "transaction_document_deleted",
                        before={"status": old_status},
                        after={
                            "status": "Incomplete",
                            "deleted_document_id": document_id,
                            "missing_document_types": missing_roles,
                        },
                        reason=reason,
                        actor=settings.actor,
                    )
            session.commit()

            # Isolate each independent cleanup step so one locked file never skips the rest.
            failures: list[str] = []
            try:
                storage.delete(storage_key)
            except OSError:
                failures.append("original_file")
            try:
                storage.delete_derived_pages(storage_key)
            except OSError:
                failures.append("derived_pages")
            for run_id in affected_run_ids:
                try:
                    remove_cached_report_for_run(settings, run_id)
                except OSError:
                    failures.append(f"cached_report_run_{run_id}")

            if failures:
                # Store opaque identifiers only (never absolute OS paths) for durable retry.
                record_audit(
                    session,
                    "document",
                    str(document_id),
                    "document_cleanup_incomplete",
                    after={
                        "document_id": int(document_id),
                        "storage_key": storage_key,
                        "affected_run_ids": affected_run_ids,
                        "failed_artifacts": failures,
                    },
                    reason=reason,
                    actor=settings.actor,
                )
                session.commit()
                if cleanup_errors is not None:
                    cleanup_errors.extend(failures)
            return True
    raise RuntimeError("Document transaction link changed repeatedly during deletion.")
