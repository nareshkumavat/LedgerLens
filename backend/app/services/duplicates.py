"""Duplicate-invoice lookup using invoices already stored in the local database.

Primary indicators: supplier identifier and normalised invoice number.
Supporting indicators: invoice date and invoice total. File hashes are not used.
Only earlier-stored invoices (lower document id) are considered, so the earliest
invoice for a key is never flagged as a duplicate of a later copy.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Document, ExtractedField, Transaction
from app.services.rules.models import DuplicateInfo, EvidenceItem
from app.utils.money import normalize_document_number

DUPLICATE_EVIDENCE_FIELDS = ("document_number", "document_date", "supplier_gstin", "stated_total")
DUPLICATE_LOOKUP_FIELDS = ("document_number", "supplier_gstin")
_FieldTriple = tuple[str | None, str | None, str | None]


def _field_map(doc: Document) -> dict:
    return {field.field_name: field for field in doc.extracted_fields}


def _non_empty(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _effective_triple(values: _FieldTriple | None) -> str | None:
    if values is None:
        return None
    corrected, normalised, raw = values
    return _non_empty(corrected) or _non_empty(normalised) or _non_empty(raw)


def _effective(field) -> str | None:
    """Return effective value: non-empty corrected, normalised, then raw."""
    if field is None:
        return None
    return _effective_triple((field.corrected_value, field.normalised_value, field.raw_value))


def _resolve_lookup_keys(
    number_values: _FieldTriple | None,
    gstin_values: _FieldTriple | None,
    fallback_supplier: str | None,
    fallback_number: str | None,
    fallback_number_norm: str | None,
    *,
    allow_column_fallback: bool = True,
) -> tuple[str | None, str | None, str | None]:
    if number_values is not None:
        corrected, normalised, raw = number_values
        number_value = _effective_triple(number_values)
        display_number = _non_empty(corrected) or _non_empty(raw) or _non_empty(normalised)
        number_norm = normalize_document_number(number_value) if number_value else None
    elif allow_column_fallback:
        display_number = fallback_number
        number_norm = fallback_number_norm
    else:
        display_number = None
        number_norm = None

    if gstin_values is not None:
        gstin_value = _effective_triple(gstin_values)
        supplier_identifier = gstin_value.upper() if gstin_value else None
    elif allow_column_fallback:
        supplier_identifier = fallback_supplier
    else:
        supplier_identifier = None

    return supplier_identifier, display_number, number_norm


def effective_lookup_keys(
    doc: Document,
    *,
    allow_column_fallback: bool = True,
) -> tuple[str | None, str | None, str | None]:
    """Return (supplier_identifier, document_number, document_number_norm) from effective headers.

    When allow_column_fallback is True (default), missing ExtractedField rows fall
    back to the existing denormalised Document columns. Pass False when syncing from
    an authoritative full extraction so removed fields clear stale lookup values.
    """
    fields = _field_map(doc)
    number_field = fields.get("document_number")
    gstin_field = fields.get("supplier_gstin")
    number_values = (
        (number_field.corrected_value, number_field.normalised_value, number_field.raw_value)
        if number_field is not None
        else None
    )
    gstin_values = (
        (gstin_field.corrected_value, gstin_field.normalised_value, gstin_field.raw_value)
        if gstin_field is not None
        else None
    )
    return _resolve_lookup_keys(
        number_values,
        gstin_values,
        doc.supplier_identifier,
        doc.document_number,
        doc.document_number_norm,
        allow_column_fallback=allow_column_fallback,
    )


def sync_document_lookup_fields(doc: Document, *, allow_column_fallback: bool = True) -> bool:
    """Synchronise denormalised Document lookup columns from effective extracted fields.

    Returns True when any column value changed.
    """
    supplier_identifier, display_number, number_norm = effective_lookup_keys(
        doc,
        allow_column_fallback=allow_column_fallback,
    )
    changed = (
        doc.supplier_identifier != supplier_identifier
        or doc.document_number != display_number
        or doc.document_number_norm != number_norm
    )
    doc.supplier_identifier = supplier_identifier
    doc.document_number = display_number
    doc.document_number_norm = number_norm
    return changed


def _field_evidence(doc: Document, role: str) -> list[EvidenceItem]:
    fields = _field_map(doc)
    items: list[EvidenceItem] = []
    for name in DUPLICATE_EVIDENCE_FIELDS:
        field = fields.get(name)
        if field is None:
            continue
        items.append(
            EvidenceItem(
                role=role,
                document_id=doc.id,
                page=field.page,
                bbox=field.bbox,
                field_name=name,
            )
        )
    return items


def find_duplicate_invoice(
    session: Session,
    invoice_doc: Document,
    transaction: Transaction,
) -> DuplicateInfo | None:
    """Return duplicate candidate information, or None when no earlier invoice matches."""
    supplier_identifier, _display_number, number_norm = effective_lookup_keys(invoice_doc)
    if not supplier_identifier or not number_norm:
        return None

    # Fetch lightweight lookup columns for every earlier supplier invoice plus a single
    # batched lookup-header query so stale rows are never missed (including rows whose
    # corrected_value is NULL or was previously cleared) without N+1 relationship loads
    # or hydrating full Document objects and raw_text for non-matching invoices.
    base_filters = [
        Document.document_type == "supplier_tax_invoice",
        Document.id < invoice_doc.id,
    ]
    if transaction.id is not None:
        base_filters.append(
            or_(Document.transaction_id.is_(None), Document.transaction_id != transaction.id)
        )

    candidate_rows = session.execute(
        select(
            Document.id,
            Document.supplier_identifier,
            Document.document_number,
            Document.document_number_norm,
        )
        .where(*base_filters)
        .order_by(Document.id)
    ).all()
    if not candidate_rows:
        return None

    earlier_doc_ids = select(Document.id).where(*base_filters)
    header_rows = session.execute(
        select(
            ExtractedField.document_id,
            ExtractedField.field_name,
            ExtractedField.corrected_value,
            ExtractedField.normalised_value,
            ExtractedField.raw_value,
        ).where(
            ExtractedField.field_name.in_(DUPLICATE_LOOKUP_FIELDS),
            ExtractedField.document_id.in_(earlier_doc_ids),
        )
    ).all()

    fields_by_doc: dict[int, dict[str, _FieldTriple]] = {}
    for doc_id, field_name, corrected, normalised, raw in header_rows:
        fields_by_doc.setdefault(doc_id, {})[field_name] = (corrected, normalised, raw)

    earlier_id: int | None = None
    for doc_id, fallback_supplier, fallback_number, fallback_number_norm in candidate_rows:
        doc_fields = fields_by_doc.get(doc_id, {})
        cand_supplier, _cand_number, cand_number_norm = _resolve_lookup_keys(
            doc_fields.get("document_number"),
            doc_fields.get("supplier_gstin"),
            fallback_supplier,
            fallback_number,
            fallback_number_norm,
            allow_column_fallback=True,
        )
        if cand_supplier != supplier_identifier:
            continue
        if cand_number_norm != number_norm:
            continue
        earlier_id = doc_id
        break
    if earlier_id is None:
        return None

    earlier = session.scalar(
        select(Document)
        .options(selectinload(Document.extracted_fields))
        .where(Document.id == earlier_id)
    )
    if earlier is None:
        return None

    current_fields = _field_map(invoice_doc)
    other_fields = _field_map(earlier)
    supplier_name = _effective(current_fields.get("supplier_name"))
    invoice_number_field = current_fields.get("document_number")
    invoice_number = (
        _non_empty(invoice_number_field.corrected_value if invoice_number_field is not None else None)
        or _non_empty(invoice_number_field.raw_value if invoice_number_field is not None else None)
        or _display_number
        or _effective(invoice_number_field)
    )
    invoice_date_field = current_fields.get("document_date")
    invoice_date = (
        _non_empty(invoice_date_field.corrected_value if invoice_date_field is not None else None)
        or _non_empty(invoice_date_field.raw_value if invoice_date_field is not None else None)
        or _effective(invoice_date_field)
    )
    stated_total = _effective(current_fields.get("stated_total"))

    indicators = ["supplier identifier", "normalized invoice number"]
    current_date = _effective(current_fields.get("document_date"))
    other_date = _effective(other_fields.get("document_date"))
    if current_date and other_date and current_date == other_date:
        indicators.append("invoice date")
    current_total = _effective(current_fields.get("stated_total"))
    other_total = _effective(other_fields.get("stated_total"))
    if current_total and other_total and current_total == other_total:
        indicators.append("total amount")

    other_transaction = (
        session.get(Transaction, earlier.transaction_id) if earlier.transaction_id else None
    )
    evidence = _field_evidence(invoice_doc, "invoice") + _field_evidence(
        earlier, "invoice_history"
    )
    return DuplicateInfo(
        other_document_id=earlier.id,
        other_transaction_id=other_transaction.id if other_transaction is not None else None,
        other_transaction_reference=(
            other_transaction.reference if other_transaction is not None else None
        ),
        supplier_name=supplier_name,
        supplier_identifier=supplier_identifier,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        stated_total=stated_total,
        supporting_indicators=tuple(indicators),
        evidence=tuple(evidence),
    )
