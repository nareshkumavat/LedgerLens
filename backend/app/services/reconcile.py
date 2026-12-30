"""Reconciliation service: loads database data, matches lines, runs rules, stores results.

The rules engine itself is pure (see app.services.rules). This module connects it
to the database and persists each run separately. Old runs and findings are kept.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal

from sqlalchemy.orm import Session

from app.config import Settings
from app.database import utcnow
from app.errors import AppError
from app.models import (
    Document,
    Finding,
    ItemMatch,
    ReconciliationRun,
    Transaction,
)
from app.services.audit import record_audit
from app.services.duplicates import find_duplicate_invoice
from app.services.matching import MatchLine, match_line_sets
from app.services.rules import (
    DocData,
    FieldValue,
    MatchedGroup,
    ReconcileResult,
    RuleFinding,
    RuleLine,
    run_rules,
)
from app.services.transactions import (
    ROLE_DOCUMENT_TYPE,
    ROLE_ORDER,
    tolerance_decimal,
)
from app.utils.money import money_str, parse_decimal

ROLE_LINE_FIELDS = (
    "sku",
    "description",
    "unit",
    "quantity",
    "ordered_qty",
    "received_qty",
    "accepted_qty",
    "rejected_qty",
    "unit_price",
    "line_amount",
    "tax_rate",
)


def _to_decimal(value: str | None) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return parse_decimal(value)
    except ValueError:
        return None


def _effective_line(item, key: str) -> str | None:
    corrected = getattr(item, f"{key}_corrected")
    value = corrected if corrected is not None else getattr(item, f"{key}_norm")
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip()


def build_doc_data(doc: Document, role: str) -> DocData:
    fields: dict[str, FieldValue] = {}
    for field in doc.extracted_fields:
        value = field.corrected_value if field.corrected_value is not None else field.normalised_value
        fields[field.field_name] = FieldValue(
            value=None if value is None else str(value),
            raw_value=field.raw_value,
            page=field.page,
            bbox=field.bbox,
            validation_flags=tuple(field.validation_flags or ()),
        )
    lines: list[RuleLine] = []
    for item in sorted(doc.line_items, key=lambda row: (row.row_index, row.id)):
        lines.append(
            RuleLine(
                line_id=item.id,
                row_index=item.row_index,
                document_id=doc.id,
                page=item.page,
                bbox=item.bbox,
                sku=_effective_line(item, "sku"),
                description=_effective_line(item, "description"),
                unit=_effective_line(item, "unit"),
                quantity=_to_decimal(_effective_line(item, "quantity")),
                ordered_qty=_to_decimal(_effective_line(item, "ordered_qty")),
                received_qty=_to_decimal(_effective_line(item, "received_qty")),
                accepted_qty=_to_decimal(_effective_line(item, "accepted_qty")),
                rejected_qty=_to_decimal(_effective_line(item, "rejected_qty")),
                unit_price=_to_decimal(_effective_line(item, "unit_price")),
                line_amount=_to_decimal(_effective_line(item, "line_amount")),
                tax_rate=_to_decimal(_effective_line(item, "tax_rate")),
                validation_flags=tuple(item.validation_flags or ()),
            )
        )
    return DocData(
        role=role,
        document_id=doc.id,
        present=True,
        extracted=doc.extraction_status == "extracted",
        fields=fields,
        lines=lines,
    )


def _match_line(line: RuleLine) -> MatchLine:
    return MatchLine(
        line_id=line.line_id,
        row_index=line.row_index,
        sku=line.sku,
        description=line.description,
        unit=line.unit,
    )


def build_match_groups(
    po_lines: list[RuleLine],
    grn_lines: list[RuleLine],
    invoice_lines: list[RuleLine],
    *,
    fuzzy_threshold: float,
    fuzzy_margin: float,
) -> list[MatchedGroup]:
    po_grn_result = match_line_sets(
        [_match_line(line) for line in po_lines],
        [_match_line(line) for line in grn_lines],
        fuzzy_threshold=fuzzy_threshold,
        fuzzy_margin=fuzzy_margin,
    )
    po_invoice_result = match_line_sets(
        [_match_line(line) for line in po_lines],
        [_match_line(line) for line in invoice_lines],
        fuzzy_threshold=fuzzy_threshold,
        fuzzy_margin=fuzzy_margin,
    )
    po_grn = {pair.left_id: pair for pair in po_grn_result.pairs}
    po_invoice = {pair.left_id: pair for pair in po_invoice_result.pairs}
    grn_by_id = {line.line_id: line for line in grn_lines}
    invoice_by_id = {line.line_id: line for line in invoice_lines}
    used_grn = {pair.right_id for pair in po_grn_result.pairs}
    used_invoice = {pair.right_id for pair in po_invoice_result.pairs}

    groups: list[MatchedGroup] = []
    for po_line in sorted(po_lines, key=lambda row: (row.row_index, row.line_id)):
        grn_pair = po_grn.get(po_line.line_id)
        invoice_pair = po_invoice.get(po_line.line_id)
        grn_line = grn_by_id.get(grn_pair.right_id) if grn_pair is not None else None
        invoice_line = (
            invoice_by_id.get(invoice_pair.right_id) if invoice_pair is not None else None
        )
        if invoice_line is None:
            method = None
            score = None
            group_status = "unmatched"
            identity_ambiguous = False
        else:
            method = invoice_pair.method if invoice_pair is not None else None
            score = invoice_pair.score if invoice_pair is not None else None
            needs_review = (
                invoice_pair is not None and invoice_pair.status == "needs_review"
            ) or (grn_pair is not None and grn_pair.status == "needs_review")
            identity_ambiguous = (
                invoice_pair is not None and invoice_pair.identity_ambiguous
            ) or (grn_pair is not None and grn_pair.identity_ambiguous)
            group_status = "needs_review" if needs_review else "auto"
        groups.append(
            MatchedGroup(
                po=po_line,
                grn=grn_line,
                invoice=invoice_line,
                po_grn_status=grn_pair.status if grn_pair is not None else None,
                po_invoice_status=invoice_pair.status if invoice_pair is not None else None,
                method=method,
                score=score,
                group_status=group_status,
                identity_ambiguous=identity_ambiguous,
            )
        )
    # Extra invoice lines with no PO match.
    for invoice_line in sorted(invoice_lines, key=lambda row: (row.row_index, row.line_id)):
        if invoice_line.line_id in used_invoice:
            continue
        groups.append(
            MatchedGroup(
                po=None,
                grn=None,
                invoice=invoice_line,
                po_grn_status=None,
                po_invoice_status=None,
                method=None,
                score=None,
                group_status="unmatched",
            )
        )
    # GRN lines with no PO match.
    for grn_line in sorted(grn_lines, key=lambda row: (row.row_index, row.line_id)):
        if grn_line.line_id in used_grn:
            continue
        groups.append(
            MatchedGroup(
                po=None,
                grn=grn_line,
                invoice=None,
                po_grn_status=None,
                po_invoice_status=None,
                method=None,
                score=None,
                group_status="unmatched",
            )
        )
    return groups


def _pick_documents(transaction: Transaction) -> dict[str, Document]:
    chosen: dict[str, Document] = {}
    for doc in sorted(transaction.documents, key=lambda item: item.id):
        for role, document_type in ROLE_DOCUMENT_TYPE.items():
            if doc.document_type == document_type and role not in chosen:
                chosen[role] = doc
    return chosen


def reconcile_transaction(
    session: Session,
    settings: Settings,
    transaction_id: int,
) -> ReconciliationRun:
    """Run one reconciliation and store a new, independently identifiable run."""
    from app.services.locks import transaction_lock

    with transaction_lock(int(transaction_id)):
        return _reconcile_transaction_locked(session, settings, transaction_id)


def _reconcile_transaction_locked(
    session: Session,
    settings: Settings,
    transaction_id: int,
) -> ReconciliationRun:
    transaction = session.get(Transaction, transaction_id)
    if transaction is None:
        raise AppError(404, "transaction_not_found", "Transaction not found.")

    chosen = _pick_documents(transaction)
    docs: dict[str, DocData] = {}
    for role in ROLE_ORDER:
        doc = chosen.get(role)
        if doc is None:
            docs[role] = DocData(role=role, document_id=None, present=False, extracted=False)
        else:
            docs[role] = build_doc_data(doc, role)

    groups: list[MatchedGroup] = []
    all_present = all(docs[role].present for role in ROLE_ORDER)
    all_extracted = all_present and all(docs[role].extracted for role in ROLE_ORDER)
    if all_extracted:
        groups = build_match_groups(
            docs["po"].lines,
            docs["grn"].lines,
            docs["invoice"].lines,
            fuzzy_threshold=settings.fuzzy_threshold,
            fuzzy_margin=settings.fuzzy_margin,
        )

    duplicate = None
    if all_extracted and "invoice" in chosen:
        duplicate = find_duplicate_invoice(session, chosen["invoice"], transaction)

    tolerances = transaction.tolerance_settings or {}
    result: ReconcileResult = run_rules(
        docs,
        groups,
        quantity_tolerance=tolerance_decimal(tolerances, "quantity_tolerance"),
        price_tolerance=tolerance_decimal(tolerances, "price_tolerance"),
        duplicate=duplicate,
    )

    versions = sorted(
        {doc.extractor_version for doc in chosen.values() if doc.extractor_version}
    )
    extractor_version = ",".join(versions) if versions else settings.extractor_version
    if len(extractor_version) > 32:
        extractor_version = extractor_version[:32]

    total_amount = sum(
        (
            Decimal(finding.potentially_affected_amount)
            for finding in result.findings
            if finding.potentially_affected_amount is not None
        ),
        Decimal("0"),
    )
    summary = {
        "total_findings": len(result.findings),
        "open_findings": len(result.findings),
        "by_category": dict(
            sorted(Counter(finding.category for finding in result.findings).items())
        ),
        "total_potentially_affected_amount": money_str(total_amount),
    }
    now = utcnow()
    run = ReconciliationRun(
        transaction_id=transaction.id,
        ruleset_version=settings.ruleset_version,
        extractor_version=extractor_version,
        status="completed",
        result_status=result.status,
        summary=summary,
        created_at=now,
        finished_at=now,
    )
    session.add(run)
    session.flush()

    for item in result.findings:
        session.add(
            Finding(
                run_id=run.id,
                category=item.category,
                rule_id=item.rule_id,
                wording_key=item.wording_key,
                severity=item.severity,
                line_refs=item.line_refs,
                compared_values=item.compared_values,
                potentially_affected_amount=item.potentially_affected_amount,
                evidence=item.evidence,
                review_status="open",
            )
        )
    for group in groups:
        session.add(
            ItemMatch(
                run_id=run.id,
                po_line_id=group.po.line_id if group.po is not None else None,
                grn_line_id=group.grn.line_id if group.grn is not None else None,
                invoice_line_id=group.invoice.line_id if group.invoice is not None else None,
                method=group.method if group.invoice is not None else None,
                score=group.score if group.invoice is not None else None,
                status=group.group_status,
            )
        )

    transaction.status = result.status
    if not transaction.supplier_name and docs["invoice"].present:
        supplier = docs["invoice"].value("supplier_name")
        if supplier:
            transaction.supplier_name = supplier
    transaction.updated_at = utcnow()
    record_audit(
        session,
        "transaction",
        str(transaction.id),
        "reconciliation_completed",
        after={
            "run_id": run.id,
            "result_status": result.status,
            "ruleset_version": settings.ruleset_version,
            "extractor_version": extractor_version,
            "findings": len(result.findings),
            "total_potentially_affected_amount": summary["total_potentially_affected_amount"],
        },
        actor=settings.actor,
    )
    session.commit()
    session.refresh(run)
    return run


def finding_to_rule_finding(finding: Finding) -> RuleFinding:
    """Small helper used by tests that want the pure finding shape."""
    return RuleFinding(
        category=finding.category,
        rule_id=finding.rule_id,
        wording_key=finding.wording_key,
        severity=finding.severity or "medium",
        status_effect="Needs review",
        line_refs=finding.line_refs or {},
        compared_values=finding.compared_values or {},
        potentially_affected_amount=finding.potentially_affected_amount,
        evidence=finding.evidence or [],
    )
