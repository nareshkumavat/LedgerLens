"""Build API responses for findings and reconciliation results."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AuditLog, Document, Finding, ItemMatch, LineItem, ReconciliationRun, Transaction
from app.schemas.reconciliation import (
    FindingOut,
    ItemMatchOut,
    MatchedLineOut,
    ReconciliationResultOut,
    ResultSummaryOut,
    ReviewEventOut,
)
from app.services.rules.wording import render_explanation
from app.services.transactions import role_for_document_type, transaction_to_out
from app.utils.money import money_str


def _review_events(session: Session, finding_ids: list[int]) -> dict[int, list[ReviewEventOut]]:
    if not finding_ids:
        return {}
    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.entity == "finding",
            AuditLog.entity_id.in_([str(item) for item in finding_ids]),
        )
        .order_by(AuditLog.id)
    ).all()
    grouped: dict[int, list[ReviewEventOut]] = {}
    for row in rows:
        try:
            finding_id = int(row.entity_id)
        except (TypeError, ValueError):
            continue
        grouped.setdefault(finding_id, []).append(
            ReviewEventOut(
                action=row.action,
                before_value=row.before_value,
                after_value=row.after_value,
                reason=row.reason,
                actor=row.actor,
                timestamp=row.timestamp,
            )
        )
    return grouped


def _collect_document_ids(findings: list[Finding]) -> set[int]:
    ids: set[int] = set()
    for finding in findings:
        evidence = finding.evidence
        if isinstance(evidence, list):
            for item in evidence:
                if isinstance(item, dict) and item.get("document_id") is not None:
                    try:
                        ids.add(int(item["document_id"]))
                    except (TypeError, ValueError):
                        continue
        refs = finding.line_refs
        if isinstance(refs, dict):
            for key in ("invoice_document_id", "duplicate_of_document_id"):
                value = refs.get(key)
                if value is not None:
                    try:
                        ids.add(int(value))
                    except (TypeError, ValueError):
                        pass
            doc_ids = refs.get("document_ids")
            if isinstance(doc_ids, dict):
                for value in doc_ids.values():
                    if value is not None:
                        try:
                            ids.add(int(value))
                        except (TypeError, ValueError):
                            pass
    return ids


def source_doc_map(
    session: Session, findings: list[Finding]
) -> tuple[dict[int, Document], list[int]]:
    """Load source documents for findings and list IDs that no longer exist."""
    ids = _collect_document_ids(findings)
    if not ids:
        return {}, []
    docs = session.scalars(select(Document).where(Document.id.in_(ids))).all()
    doc_map = {doc.id: doc for doc in docs}
    missing = sorted(doc_id for doc_id in ids if doc_id not in doc_map)
    return doc_map, missing


def _evidence_out(
    evidence: list | dict | None, doc_map: dict[int, Document] | None
) -> list | dict | None:
    """Add source availability to evidence without changing stored finding data."""
    if doc_map is None or not isinstance(evidence, list):
        return evidence
    out = []
    for item in evidence:
        if not isinstance(item, dict):
            out.append(item)
            continue
        entry = dict(item)
        doc_id = item.get("document_id")
        if doc_id is not None:
            try:
                doc = doc_map.get(int(doc_id))
            except (TypeError, ValueError):
                doc = None
            entry["source_available"] = doc is not None
            entry["source_filename"] = doc.original_filename if doc is not None else None
        out.append(entry)
    return out


def finding_to_out(
    finding: Finding,
    history: list[ReviewEventOut] | None = None,
    doc_map: dict[int, Document] | None = None,
) -> FindingOut:
    return FindingOut(
        id=finding.id,
        run_id=finding.run_id,
        category=finding.category,
        rule_id=finding.rule_id,
        wording_key=finding.wording_key,
        severity=finding.severity,
        explanation=render_explanation(
            finding.wording_key,
            finding.compared_values or {},
            finding.potentially_affected_amount,
        ),
        line_refs=finding.line_refs,
        compared_values=finding.compared_values,
        potentially_affected_amount=finding.potentially_affected_amount,
        evidence=_evidence_out(finding.evidence, doc_map),
        review_status=finding.review_status,
        review_decision=finding.review_decision,
        review_reason=finding.review_reason,
        reviewed_at=finding.reviewed_at,
        reviewed_by=finding.reviewed_by,
        created_at=finding.created_at,
        review_history=history or [],
    )


def single_finding_out(session: Session, finding: Finding) -> FindingOut:
    history = _review_events(session, [finding.id]).get(finding.id, [])
    doc_map, _missing = source_doc_map(session, [finding])
    return finding_to_out(finding, history, doc_map)


def _effective_line_value(item: LineItem, key: str) -> str | None:
    corrected = getattr(item, f"{key}_corrected")
    value = corrected if corrected is not None else getattr(item, f"{key}_norm")
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip()


def matched_line_out(session: Session, line_id: int | None) -> MatchedLineOut | None:
    if line_id is None:
        return None
    item = session.get(LineItem, line_id)
    if item is None:
        return None
    doc = session.get(Document, item.document_id)
    role = role_for_document_type(doc.document_type if doc is not None else None)
    quantity_key = "accepted_qty" if role == "grn" else "quantity"
    return MatchedLineOut(
        line_id=item.id,
        document_id=item.document_id,
        role=role,
        row_index=item.row_index,
        sku=_effective_line_value(item, "sku"),
        description=_effective_line_value(item, "description"),
        unit=_effective_line_value(item, "unit"),
        quantity=_effective_line_value(item, quantity_key),
        unit_price=_effective_line_value(item, "unit_price"),
        line_amount=_effective_line_value(item, "line_amount"),
        page=item.page,
        bbox=item.bbox,
    )


def item_match_out(session: Session, match: ItemMatch) -> ItemMatchOut:
    po = matched_line_out(session, match.po_line_id)
    grn = matched_line_out(session, match.grn_line_id)
    invoice = matched_line_out(session, match.invoice_line_id)
    return ItemMatchOut(
        id=match.id,
        po_line_id=match.po_line_id,
        grn_line_id=match.grn_line_id,
        invoice_line_id=match.invoice_line_id,
        method=match.method,
        score=match.score,
        status=match.status,
        po_row=po.row_index if po is not None else None,
        grn_row=grn.row_index if grn is not None else None,
        invoice_row=invoice.row_index if invoice is not None else None,
        po=po,
        grn=grn,
        invoice=invoice,
    )


def build_result_out(
    session: Session,
    settings: Settings,
    transaction: Transaction,
    run: ReconciliationRun,
) -> ReconciliationResultOut:
    findings = session.scalars(
        select(Finding).where(Finding.run_id == run.id).order_by(Finding.id)
    ).all()
    matches = session.scalars(
        select(ItemMatch).where(ItemMatch.run_id == run.id).order_by(ItemMatch.id)
    ).all()
    history_by_id = _review_events(session, [finding.id for finding in findings])
    doc_map, missing_source_ids = source_doc_map(session, findings)
    finding_outs = [
        finding_to_out(finding, history_by_id.get(finding.id, []), doc_map)
        for finding in findings
    ]
    by_category = dict(sorted(Counter(finding.category for finding in findings).items()))
    total_amount = sum(
        (
            Decimal(finding.potentially_affected_amount)
            for finding in findings
            if finding.potentially_affected_amount is not None
        ),
        Decimal("0"),
    )
    summary = ResultSummaryOut(
        total_findings=len(findings),
        open_findings=sum(1 for finding in findings if finding.review_status == "open"),
        reviewed_findings=sum(1 for finding in findings if finding.review_status == "reviewed"),
        by_category=by_category,
        total_potentially_affected_amount=money_str(total_amount),
    )
    return ReconciliationResultOut(
        transaction=transaction_to_out(session, transaction),
        run_id=run.id,
        ruleset_version=run.ruleset_version,
        extractor_version=run.extractor_version,
        status=run.result_status or run.status,
        created_at=run.created_at,
        finished_at=run.finished_at,
        disclaimer=settings.disclaimer,
        summary=summary,
        findings=finding_outs,
        item_matches=[item_match_out(session, match) for match in matches],
        missing_source_document_ids=missing_source_ids,
    )
