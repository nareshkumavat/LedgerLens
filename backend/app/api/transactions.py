"""Transaction creation, linking, suggestions, reconciliation and results routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.database import utcnow
from app.errors import AppError
from app.models import Document, ReconciliationRun, Transaction
from app.schemas.reconciliation import ReconciliationResultOut
from app.schemas.transaction import (
    TransactionCreate,
    TransactionList,
    TransactionOut,
    TransactionPatch,
    TransactionSuggestionsOut,
)
from app.services.audit import record_audit
from app.services.reconcile import reconcile_transaction
from app.services.results import build_result_out
from app.services.transactions import (
    ROLE_DOCUMENT_TYPE,
    ROLE_ORDER,
    effective_field_value,
    missing_document_types,
    normalize_tolerance_settings,
    suggest_related_documents,
    transaction_to_out,
)

router = APIRouter(prefix="/api/transactions", tags=["transactions"])

SLOT_FIELDS = {
    "po": "po_document_id",
    "grn": "grn_document_id",
    "invoice": "invoice_document_id",
}


def _get_transaction(db: Session, transaction_id: int) -> Transaction:
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        raise AppError(404, "transaction_not_found", "Transaction not found.")
    return transaction


def _role_document(transaction: Transaction, role: str) -> Document | None:
    expected = ROLE_DOCUMENT_TYPE[role]
    matches = sorted(
        (doc for doc in transaction.documents if doc.document_type == expected),
        key=lambda doc: doc.id,
    )
    return matches[0] if matches else None


def _validate_document(
    db: Session,
    document_id: int,
    role: str,
    *,
    transaction_id: int | None = None,
) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise AppError(404, "document_not_found", f"Document {document_id} was not found.")
    expected = ROLE_DOCUMENT_TYPE[role]
    if doc.document_type != expected:
        raise AppError(
            422,
            "document_type_mismatch",
            f"Document {doc.id} is '{doc.document_type}'. The {role} slot needs '{expected}'.",
        )
    if doc.transaction_id is not None and doc.transaction_id != transaction_id:
        raise AppError(
            409,
            "document_already_linked",
            f"Document {doc.id} is already linked to another transaction.",
        )
    return doc


def _validate_unique_selection(slots: dict[str, int | None]) -> None:
    chosen = [doc_id for doc_id in slots.values() if doc_id is not None]
    if len(chosen) != len(set(chosen)):
        raise AppError(
            422,
            "duplicate_document_selection",
            "The same document cannot fill two transaction slots.",
        )


def _apply_supplier_name(transaction: Transaction, invoice: Document | None) -> None:
    if transaction.supplier_name or invoice is None:
        return
    supplier = effective_field_value(invoice, "supplier_name")
    if supplier:
        transaction.supplier_name = supplier


@router.post("", response_model=TransactionOut, status_code=201)
def create_transaction(
    payload: TransactionCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> TransactionOut:
    settings: Settings = request.app.state.settings
    slots = {role: getattr(payload, SLOT_FIELDS[role]) for role in ROLE_ORDER}
    _validate_unique_selection(slots)
    selected: dict[str, Document] = {}
    for role in ROLE_ORDER:
        doc_id = slots[role]
        if doc_id is not None:
            selected[role] = _validate_document(db, doc_id, role)

    transaction = Transaction(
        reference=payload.reference.strip() if payload.reference and payload.reference.strip() else None,
        supplier_name=payload.supplier_name.strip() if payload.supplier_name and payload.supplier_name.strip() else None,
        tolerance_settings=normalize_tolerance_settings(payload.tolerance_settings),
        status="Incomplete",
    )
    db.add(transaction)
    db.flush()
    for role in ROLE_ORDER:
        if role in selected:
            transaction.documents.append(selected[role])
    _apply_supplier_name(transaction, selected.get("invoice"))
    transaction.status = "Incomplete"
    db.flush()
    record_audit(
        db,
        "transaction",
        str(transaction.id),
        "transaction_created",
        after={
            "reference": transaction.reference,
            "document_ids": {role: doc.id for role, doc in selected.items()},
            "supplier_name": transaction.supplier_name,
            "missing_document_types": missing_document_types(transaction),
            "tolerance_settings": transaction.tolerance_settings,
        },
        actor=settings.actor,
    )
    db.commit()
    db.refresh(transaction)
    return transaction_to_out(db, transaction)


@router.get("", response_model=TransactionList)
def list_transactions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> TransactionList:
    total = db.scalar(select(func.count()).select_from(Transaction)) or 0
    transactions = db.scalars(
        select(Transaction).order_by(Transaction.id.desc()).limit(limit).offset(offset)
    ).all()
    return TransactionList(
        items=[transaction_to_out(db, transaction) for transaction in transactions],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/suggestions", response_model=TransactionSuggestionsOut)
def transaction_suggestions(
    po_document_id: int = Query(...),
    db: Session = Depends(get_db),
) -> TransactionSuggestionsOut:
    doc = db.get(Document, po_document_id)
    if doc is None:
        raise AppError(404, "document_not_found", "Document not found.")
    if doc.document_type != "purchase_order":
        raise AppError(
            422,
            "document_type_mismatch",
            "Suggestions need a purchase order document.",
        )
    return suggest_related_documents(db, doc)


@router.get("/{transaction_id}", response_model=TransactionOut)
def get_transaction(transaction_id: int, db: Session = Depends(get_db)) -> TransactionOut:
    return transaction_to_out(db, _get_transaction(db, transaction_id))


@router.patch("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: int,
    payload: TransactionPatch,
    request: Request,
    db: Session = Depends(get_db),
) -> TransactionOut:
    settings: Settings = request.app.state.settings
    transaction = _get_transaction(db, transaction_id)
    provided = payload.model_fields_set

    current_docs = {role: _role_document(transaction, role) for role in ROLE_ORDER}
    old_slots = {role: current_docs[role].id if current_docs[role] else None for role in ROLE_ORDER}
    new_slots = dict(old_slots)
    for role in ROLE_ORDER:
        if SLOT_FIELDS[role] in provided:
            new_slots[role] = getattr(payload, SLOT_FIELDS[role])
    _validate_unique_selection(new_slots)
    validated: dict[str, Document | None] = {}
    for role in ROLE_ORDER:
        if new_slots[role] is None:
            validated[role] = None
        elif new_slots[role] != old_slots[role]:
            validated[role] = _validate_document(
                db, new_slots[role], role, transaction_id=transaction.id
            )
        else:
            validated[role] = current_docs[role]

    before = {
        "document_ids": old_slots,
        "supplier_name": transaction.supplier_name,
        "reference": transaction.reference,
        "tolerance_settings": normalize_tolerance_settings(transaction.tolerance_settings),
        "status": transaction.status,
    }
    document_set_changed = False
    for role in ROLE_ORDER:
        if new_slots[role] == old_slots[role]:
            continue
        document_set_changed = True
        old_doc = current_docs[role]
        if old_doc is not None:
            transaction.documents.remove(old_doc)
        new_doc = validated[role]
        if new_doc is not None:
            transaction.documents.append(new_doc)

    if "supplier_name" in provided:
        value = payload.supplier_name
        transaction.supplier_name = value.strip() if value and value.strip() else None
    if "reference" in provided:
        value = payload.reference
        transaction.reference = value.strip() if value and value.strip() else None
    if "tolerance_settings" in provided:
        transaction.tolerance_settings = normalize_tolerance_settings(payload.tolerance_settings)
    _apply_supplier_name(transaction, _role_document(transaction, "invoice"))

    if missing_document_types(transaction) or document_set_changed:
        transaction.status = "Incomplete"
    transaction.updated_at = utcnow()
    db.flush()
    record_audit(
        db,
        "transaction",
        str(transaction.id),
        "transaction_updated",
        before=before,
        after={
            "document_ids": new_slots,
            "supplier_name": transaction.supplier_name,
            "reference": transaction.reference,
            "tolerance_settings": normalize_tolerance_settings(transaction.tolerance_settings),
            "status": transaction.status,
        },
        reason=payload.reason,
        actor=settings.actor,
    )
    db.commit()
    db.refresh(transaction)
    return transaction_to_out(db, transaction)


@router.post("/{transaction_id}/reconcile", response_model=ReconciliationResultOut)
def reconcile_route(
    transaction_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> ReconciliationResultOut:
    settings: Settings = request.app.state.settings
    run = reconcile_transaction(db, settings, transaction_id)
    transaction = _get_transaction(db, transaction_id)
    return build_result_out(db, settings, transaction, run)


@router.get("/{transaction_id}/results", response_model=ReconciliationResultOut)
def results_route(
    transaction_id: int,
    request: Request,
    run_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> ReconciliationResultOut:
    settings: Settings = request.app.state.settings
    transaction = _get_transaction(db, transaction_id)
    if run_id is None:
        run = db.scalars(
            select(ReconciliationRun)
            .where(ReconciliationRun.transaction_id == transaction.id)
            .order_by(ReconciliationRun.id.desc())
            .limit(1)
        ).first()
    else:
        run = db.get(ReconciliationRun, run_id)
        if run is not None and run.transaction_id != transaction.id:
            run = None
    if run is None:
        raise AppError(
            404,
            "reconciliation_run_not_found",
            "No matching reconciliation run exists for this transaction.",
        )
    return build_result_out(db, settings, transaction, run)
