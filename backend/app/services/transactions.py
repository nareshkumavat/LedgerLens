"""Transaction linking helpers and serialisation.

The MVP uses one PO, one GRN and one invoice per transaction. The database still
links documents through documents.transaction_id, so several GRNs or invoices
can be linked later without a schema change.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Document, ReconciliationRun, Transaction
from app.schemas.transaction import (
    RunSummaryOut,
    SuggestionOut,
    TransactionDocumentOut,
    TransactionOut,
    TransactionSuggestionsOut,
)
from app.utils.money import normalize_document_number, parse_decimal

ROLE_DOCUMENT_TYPE = {
    "po": "purchase_order",
    "grn": "goods_received_note",
    "invoice": "supplier_tax_invoice",
}
DOCUMENT_TYPE_ROLE = {value: key for key, value in ROLE_DOCUMENT_TYPE.items()}
ROLE_ORDER = ("po", "grn", "invoice")
TOLERANCE_KEYS = ("quantity_tolerance", "price_tolerance")


def role_for_document_type(document_type: str | None) -> str | None:
    return DOCUMENT_TYPE_ROLE.get(document_type or "")


def effective_field_value(doc: Document, field_name: str) -> str | None:
    for field in doc.extracted_fields:
        if field.field_name != field_name:
            continue
        value = field.corrected_value if field.corrected_value is not None else field.normalised_value
        if value is None or str(value).strip() == "":
            return None
        return str(value).strip()
    return None


def _documents_by_role(transaction: Transaction) -> dict[str, list[Document]]:
    grouped: dict[str, list[Document]] = {role: [] for role in ROLE_ORDER}
    for doc in sorted(transaction.documents, key=lambda item: item.id):
        role = role_for_document_type(doc.document_type)
        if role is not None:
            grouped[role].append(doc)
    return grouped


def missing_document_types(transaction: Transaction) -> list[str]:
    grouped = _documents_by_role(transaction)
    return [role for role in ROLE_ORDER if not grouped[role]]


def normalize_tolerance_settings(raw: dict | None) -> dict[str, str]:
    result = {"quantity_tolerance": "0", "price_tolerance": "0"}
    if not raw:
        return result
    if not isinstance(raw, dict):
        raise AppError(422, "invalid_tolerance", "Tolerance settings must be an object.")
    if len(raw) > len(TOLERANCE_KEYS):
        raise AppError(422, "invalid_tolerance", "Too many tolerance setting keys.")
    unknown_keys = sorted(str(key) for key in raw.keys() if key not in TOLERANCE_KEYS)
    if unknown_keys:
        raise AppError(
            422,
            "invalid_tolerance",
            f"Unknown tolerance setting key(s): {', '.join(unknown_keys)}.",
        )
    for key in TOLERANCE_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, str) or len(value) > 32:
            raise AppError(
                422,
                "invalid_tolerance",
                f"Tolerance for '{key}' must be a string up to 32 characters.",
            )
        try:
            number = parse_decimal(value, key)
        except ValueError as exc:
            raise AppError(422, "invalid_tolerance", f"Invalid tolerance for '{key}': {exc}") from exc
        if number < 0:
            raise AppError(422, "invalid_tolerance", f"Tolerance for '{key}' must not be negative.")
        if key == "price_tolerance":
            result[key] = f"{number.quantize(Decimal('0.01')):.2f}"
        else:
            text = format(number.normalize(), "f")
            result[key] = "0" if text in ("", "-0") else text
    return result


def tolerance_decimal(settings_dict: dict | None, key: str) -> Decimal:
    if not settings_dict:
        return Decimal("0")
    value = settings_dict.get(key, "0")
    try:
        number = parse_decimal(value, key)
    except ValueError:
        return Decimal("0")
    return number if number > 0 else Decimal("0")


def _run_summary(run: ReconciliationRun) -> RunSummaryOut:
    return RunSummaryOut(
        id=run.id,
        ruleset_version=run.ruleset_version,
        extractor_version=run.extractor_version,
        status=run.status,
        result_status=run.result_status,
        summary=run.summary,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def transaction_to_out(session: Session, transaction: Transaction) -> TransactionOut:
    grouped = _documents_by_role(transaction)
    documents = [
        TransactionDocumentOut(
            id=doc.id,
            original_filename=doc.original_filename,
            document_type=doc.document_type,
            transaction_role=role_for_document_type(doc.document_type),
            processing_status=doc.status,
            extraction_status=doc.extraction_status,
            page_count=doc.page_count,
        )
        for doc in sorted(transaction.documents, key=lambda item: item.id)
    ]
    latest_run = session.scalars(
        select(ReconciliationRun)
        .where(ReconciliationRun.transaction_id == transaction.id)
        .order_by(ReconciliationRun.id.desc())
        .limit(1)
    ).first()
    return TransactionOut(
        id=transaction.id,
        reference=transaction.reference,
        status=transaction.status,
        supplier_name=transaction.supplier_name,
        tolerance_settings=normalize_tolerance_settings(transaction.tolerance_settings),
        created_at=transaction.created_at,
        updated_at=transaction.updated_at,
        po_document_id=grouped["po"][0].id if grouped["po"] else None,
        grn_document_id=grouped["grn"][0].id if grouped["grn"] else None,
        invoice_document_id=grouped["invoice"][0].id if grouped["invoice"] else None,
        missing_document_types=[role for role in ROLE_ORDER if not grouped[role]],
        documents=documents,
        latest_run=_run_summary(latest_run) if latest_run is not None else None,
    )


def suggest_related_documents(session: Session, po_doc: Document) -> TransactionSuggestionsOut:
    """Suggest unlinked GRN and invoice documents whose PO reference matches this PO."""
    po_number = effective_field_value(po_doc, "document_number") or po_doc.document_number
    po_norm = normalize_document_number(po_number) if po_number else None
    suggestions: dict[str, list[SuggestionOut]] = {"grn": [], "invoice": []}
    if po_norm:
        candidates = session.scalars(
            select(Document)
            .where(
                Document.document_type.in_(("goods_received_note", "supplier_tax_invoice")),
                Document.transaction_id.is_(None),
                Document.id != po_doc.id,
            )
            .order_by(Document.id)
        ).all()
        for doc in candidates:
            reference = effective_field_value(doc, "po_reference")
            if not reference or normalize_document_number(reference) != po_norm:
                continue
            role = role_for_document_type(doc.document_type)
            if role not in suggestions:
                continue
            suggestions[role].append(
                SuggestionOut(
                    document_id=doc.id,
                    original_filename=doc.original_filename,
                    document_type=doc.document_type,
                    processing_status=doc.status,
                    extraction_status=doc.extraction_status,
                    basis="po_reference matches PO number",
                    extracted_reference=reference,
                )
            )
    return TransactionSuggestionsOut(
        po_document_id=po_doc.id,
        po_number=po_number,
        grn=suggestions["grn"],
        invoice=suggestions["invoice"],
    )
