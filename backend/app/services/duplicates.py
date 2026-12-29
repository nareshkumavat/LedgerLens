"""Duplicate-invoice lookup using invoices already stored in the local database.

Primary indicators: supplier identifier and normalised invoice number.
Supporting indicators: invoice date and invoice total. File hashes are not used.
Only earlier-stored invoices (lower document id) are considered, so the earliest
invoice for a key is never flagged as a duplicate of a later copy.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, Transaction
from app.services.rules.models import DuplicateInfo, EvidenceItem

DUPLICATE_EVIDENCE_FIELDS = ("document_number", "document_date", "supplier_gstin", "stated_total")


def _field_map(doc: Document) -> dict:
    return {field.field_name: field for field in doc.extracted_fields}


def _effective(field) -> str | None:
    if field is None:
        return None
    value = field.corrected_value if field.corrected_value is not None else field.normalised_value
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip()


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
    supplier_identifier = invoice_doc.supplier_identifier
    number_norm = invoice_doc.document_number_norm
    if not supplier_identifier or not number_norm:
        return None

    candidates = session.scalars(
        select(Document)
        .where(
            Document.document_type == "supplier_tax_invoice",
            Document.supplier_identifier == supplier_identifier,
            Document.document_number_norm == number_norm,
            Document.id < invoice_doc.id,
        )
        .order_by(Document.id)
    ).all()
    earlier = None
    for candidate in candidates:
        if transaction.id is not None and candidate.transaction_id == transaction.id:
            continue
        # Compare with the stored document header as well as the denormalised key.
        if candidate.supplier_identifier != supplier_identifier:
            continue
        if candidate.document_number_norm != number_norm:
            continue
        earlier = candidate
        break
    if earlier is None:
        return None

    current_fields = _field_map(invoice_doc)
    other_fields = _field_map(earlier)
    supplier_name = _effective(current_fields.get("supplier_name"))
    invoice_number_field = current_fields.get("document_number")
    invoice_number = (
        (invoice_number_field.raw_value if invoice_number_field is not None else None)
        or invoice_doc.document_number
        or _effective(invoice_number_field)
    )
    invoice_date_field = current_fields.get("document_date")
    invoice_date = (
        (invoice_date_field.raw_value if invoice_date_field is not None else None)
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
