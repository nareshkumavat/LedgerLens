"""ReportLab PDF report generation from a saved reconciliation run.

The report only reads saved run data, findings, review decisions and source
references. It never runs the reconciliation rules again and never recalculates
amounts. Every finding keeps the wording and values that were saved with the run.
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import AppError
from app.models import ReconciliationRun, Transaction
from app.services.audit import record_audit
from app.services.results import build_result_out, source_doc_map
from app.services.transactions import (
    ROLE_DOCUMENT_TYPE,
    ROLE_ORDER,
    effective_field_value,
    role_for_document_type,
)

ROLE_LABELS = {
    "po": "Purchase Order",
    "grn": "Goods Receipt Note",
    "invoice": "Supplier Tax Invoice",
    "invoice_history": "Earlier invoice (history)",
    "duplicate_of": "Duplicate match (history)",
}

DOCUMENT_TYPE_LABELS = {
    "purchase_order": "Purchase Order",
    "goods_received_note": "Goods Receipt Note",
    "supplier_tax_invoice": "Supplier Tax Invoice",
    "unknown": "Unknown",
}

COMPARED_LABELS = {
    "ordered_qty": "Ordered quantity (PO)",
    "accepted_qty": "Accepted quantity (GRN)",
    "invoiced_qty": "Invoiced quantity",
    "unbilled_accepted_qty": "Accepted quantity not billed",
    "difference": "Calculated difference",
    "difference_per_unit": "Difference per unit (INR)",
    "po_unit_price": "PO unit price (INR)",
    "invoice_unit_price": "Invoice unit price (INR)",
    "unit_price": "Unit price (INR)",
    "line_amount": "Printed line amount (INR)",
    "expected_line_amount": "Expected line amount (INR)",
    "stated_total": "Stated total (INR)",
    "correct_total": "Recomputed total (INR)",
    "taxable_subtotal": "Taxable subtotal (INR)",
    "total_tax": "Total tax (INR)",
    "other_charges": "Other charges (INR)",
    "discounts": "Discounts (INR)",
    "po_unit": "PO unit",
    "grn_unit": "GRN unit",
    "invoice_unit": "Invoice unit",
    "po_row": "PO row",
    "grn_row": "GRN row",
    "invoice_row": "Invoice row",
    "product_key": "Product key",
    "po_sku": "PO SKU",
    "invoice_sku": "Invoice SKU",
    "po_description": "PO description",
    "invoice_description": "Invoice description",
    "supplier_name": "Supplier name",
    "supplier_gstin": "Supplier identifier (GSTIN)",
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "duplicate_of_transaction": "Earlier transaction",
    "supporting_indicators": "Supporting indicators",
    "missing_document_type": "Missing document",
    "present_document_types": "Present documents",
    "field_name": "Field name",
    "document_role": "Document",
    "document_type": "Document type",
    "reason": "Reason",
    "detail": "Missing value",
    "missing_fields": "Missing fields",
    "currencies": "Currencies",
    "quantity": "Quantity",
    "difference_per_unit": "Difference per unit (INR)",
    "amount_reported_under": "Amount reported under rule",
    "amount_not_repeated": "Amount not repeated",
    "sku": "SKU",
    "description": "Description",
}

SEVERITY_LABELS = {"high": "Discrepancy", "medium": "Requires review"}

CATEGORY_LABELS = {
    "quantity_mismatch": "Quantity mismatch",
    "price_mismatch": "Price mismatch",
    "unmatched_item": "Unmatched item",
    "arithmetic": "Arithmetic check",
    "potential_duplicate": "Potential duplicate invoice",
    "missing_document": "Missing document",
    "missing_information": "Missing information",
    "unit_mismatch": "Unit mismatch",
}

REVIEW_STATUS_LABELS = {"open": "Open", "reviewed": "Reviewed"}
DECISION_LABELS = {
    None: "No decision recorded",
    "false_positive": "False positive",
    "accepted_exception": "Accepted exception",
}


def _text(value) -> str:
    return escape(str(value))


def _display_value(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) if value else "-"
    if isinstance(value, dict):
        return "; ".join(f"{key}: {item}" for key, item in value.items()) or "-"
    text = str(value).strip()
    return text if text else "-"


def _compared_label(key: str) -> str:
    return COMPARED_LABELS.get(key, key.replace("_", " ").capitalize())


def _finding_line_ids(finding) -> set[int]:
    ids: set[int] = set()
    refs = finding.line_refs if isinstance(finding.line_refs, dict) else {}
    for key in ("po_line_id", "grn_line_id", "invoice_line_id"):
        value = refs.get(key)
        if value is not None:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                pass
    return ids


def _match_line_ids(match) -> set[int]:
    ids: set[int] = set()
    for value in (match.po_line_id, match.grn_line_id, match.invoice_line_id):
        if value is not None:
            ids.add(int(value))
    return ids


def group_result_label(match, findings: list) -> str:
    ids = _match_line_ids(match)
    linked = [f for f in findings if _finding_line_ids(f) & ids]
    if any(f.severity == "high" for f in linked):
        return "Discrepancy"
    if linked:
        return "Review"
    if match.status == "needs_review":
        return "Review"
    if match.status == "unmatched" or match.po is None or match.invoice is None:
        return "Unmatched"
    return "Matched"


def _money_text(value: str | None) -> str:
    if value is None:
        return "-"
    return f"INR {value}"


def _date_text(value: datetime | None) -> str:
    if value is None:
        return "-"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


def _styles():
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "LLTitle",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            textColor=colors.HexColor("#0f172a"),
            spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "LLSubtitle",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=13,
            textColor=colors.HexColor("#475569"),
        ),
        "h1": ParagraphStyle(
            "LLH1",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=10,
            spaceAfter=5,
        ),
        "h2": ParagraphStyle(
            "LLH2",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=8,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "LLBody",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9.2,
            leading=13,
            textColor=colors.HexColor("#1e293b"),
        ),
        "small": ParagraphStyle(
            "LLSmall",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#475569"),
        ),
        "cell": ParagraphStyle(
            "LLCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=colors.HexColor("#1e293b"),
        ),
        "cellBold": ParagraphStyle(
            "LLCellBold",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=colors.HexColor("#0f172a"),
        ),
        "callout": ParagraphStyle(
            "LLCallout",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#0f172a"),
            backColor=colors.HexColor("#f1f5f9"),
            borderPadding=6,
        ),
    }


def _table(data, col_widths, styles, *, header=True, zebra=True):
    table = Table(
        [
            [
                Paragraph(_text(cell) if not isinstance(cell, Paragraph) else cell, styles["cellBold" if (header and r == 0) else "cell"])
                for cell in row
            ]
            for r, row in enumerate(data)
        ],
        colWidths=col_widths,
        repeatRows=1 if header else 0,
    )
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")))
    if zebra:
        for row_index in range(1 if header else 0, len(data)):
            if row_index % 2 == 0:
                commands.append(
                    ("BACKGROUND", (0, row_index), (-1, row_index), colors.HexColor("#f8fafc"))
                )
    table.setStyle(TableStyle(commands))
    return table


def _finding_paragraph_items(text: str, styles) -> Paragraph:
    return Paragraph(_text(text), styles["body"])


def _value_cell(value) -> Paragraph:
    return Paragraph(_text(_display_value(value)), styles["cell"])


styles = _styles()


def _build_pdf(result, run: ReconciliationRun, transaction: Transaction, doc_map: dict, settings: Settings) -> bytes:
    buffer = BytesIO()
    generated_at = datetime.now(timezone.utc)
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"{settings.app_name} Reconciliation Report - Run {run.id}",
        author=settings.app_name,
        subject="Three-way document reconciliation report",
    )
    story: list = []

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#475569"))
        canvas.drawString(16 * mm, 10 * mm, f"{settings.app_name} - {settings.privacy_claim}")
        canvas.drawRightString(A4[0] - 16 * mm, 10 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    story.append(Paragraph(_text(settings.app_name), styles["title"]))
    story.append(Paragraph("Three-way reconciliation report", styles["subtitle"]))
    story.append(
        Paragraph(
            "Evidence-linked comparison of Purchase Order, Goods Receipt Note and Supplier Tax Invoice.",
            styles["small"],
        )
    )
    story.append(Spacer(1, 6))

    reference = transaction.reference or f"Transaction {transaction.id}"
    meta_rows = [
        ["Field", "Value"],
        ["Application", settings.app_name],
        ["Report generated", generated_at.strftime("%d %b %Y, %H:%M UTC")],
        ["Transaction reference", reference],
        ["Transaction ID", transaction.id],
        ["Supplier", transaction.supplier_name or "-"],
        ["Overall reconciliation status", result.status],
        ["Reconciliation run ID", result.run_id],
        ["Run date", _date_text(result.finished_at or result.created_at)],
        ["Ruleset version", result.ruleset_version],
        ["Extractor version", result.extractor_version or "-"],
    ]
    story.append(_table(meta_rows, [58 * mm, 118 * mm], styles))

    # 4. PO, GRN and invoice identifiers.
    story.append(Paragraph("Documents in this transaction", styles["h1"]))
    doc_rows = [["Role", "Document", "Document number", "Document ID", "Pages", "State"]]
    current_docs = {}
    for linked in sorted(transaction.documents, key=lambda item: item.id):
        role = role_for_document_type(linked.document_type)
        if role:
            current_docs.setdefault(role, linked)
    for role in ROLE_ORDER:
        linked = current_docs.get(role)
        if linked is None:
            doc_rows.append([ROLE_LABELS[role], "Missing from transaction", "-", "-", "-", "Missing"])
            continue
        number = effective_field_value(linked, "document_number") or linked.document_number or "-"
        doc_rows.append(
            [
                ROLE_LABELS[role],
                linked.original_filename,
                number,
                linked.id,
                linked.page_count if linked.page_count is not None else "-",
                "Available",
            ]
        )
    for missing_id in result.missing_source_document_ids:
        doc_rows.append(
            [
                "Source document",
                "Deleted after this run",
                "Not available",
                missing_id,
                "-",
                "Deleted - evidence unavailable",
            ]
        )
    story.append(_table(doc_rows, [36 * mm, 48 * mm, 32 * mm, 20 * mm, 13 * mm, 27 * mm], styles))

    # 6-10. Summary and comparison of lines.
    findings = result.findings
    matches = result.item_matches
    labels = [group_result_label(match, findings) for match in matches]
    matched_lines = sum(1 for label in labels if label == "Matched")
    unmatched_lines = sum(1 for label in labels if label == "Unmatched")
    review_lines = sum(1 for label in labels if label == "Review")
    discrepancy_lines = sum(1 for label in labels if label == "Discrepancy")

    story.append(Paragraph("Summary", styles["h1"]))
    summary_rows = [
        ["Measure", "Value"],
        ["Total findings", result.summary.total_findings],
        ["Open findings", result.summary.open_findings],
        ["Reviewed findings", result.summary.reviewed_findings],
        ["Matched line items", matched_lines],
        ["Unmatched line items", unmatched_lines],
        ["Line items needing review", review_lines],
        ["Line items with a discrepancy", discrepancy_lines],
        ["Potentially affected amount (total)", _money_text(result.summary.total_potentially_affected_amount)],
    ]
    story.append(_table(summary_rows, [88 * mm, 88 * mm], styles))
    story.append(Spacer(1, 3))
    story.append(
        Paragraph(
            "Potentially affected amount is the transaction-level total saved with this run. "
            "Each line group is counted at most once. Other findings on the same line point to "
            "the finding that reports the amount. This amount is not a confirmed loss.",
            styles["small"],
        )
    )

    story.append(Paragraph("Line comparison", styles["h1"]))
    if not matches:
        story.append(
            Paragraph(
                "No line comparison was made for this run. Check the findings for missing or unextracted documents.",
                styles["body"],
            )
        )
    else:
        compare_rows = [["Product", "PO", "GRN accepted", "Invoice", "PO price", "Invoice price", "Result"]]
        for match, label in zip(matches, labels):
            source = match.invoice or match.po or match.grn
            product_bits = []
            if match.po and match.po.description:
                product_bits.append(match.po.description)
            elif source and source.description:
                product_bits.append(source.description)
            sku = (match.po.sku if match.po and match.po.sku else None) or (
                source.sku if source and source.sku else None
            )
            product = " / ".join(product_bits) or "-"
            if sku:
                product = f"{product} ({sku})"
            po_qty = (match.po.quantity if match.po else None) or "-"
            grn_qty = (match.grn.quantity if match.grn else None) or "-"
            inv_qty = (match.invoice.quantity if match.invoice else None) or "-"
            po_price = (match.po.unit_price if match.po else None) or "-"
            inv_price = (match.invoice.unit_price if match.invoice else None) or "-"
            compare_rows.append([product, po_qty, grn_qty, inv_qty, po_price, inv_price, label])
        story.append(
            _table(
                compare_rows,
                [53 * mm, 16 * mm, 22 * mm, 18 * mm, 20 * mm, 22 * mm, 25 * mm],
                styles,
            )
        )

    # 7-11. Finding details.
    story.append(Paragraph("Finding details", styles["h1"]))
    if not findings:
        story.append(
            Paragraph(
                "No findings were recorded for this reconciliation run. All compared line items were consistent under ruleset "
                + _text(result.ruleset_version)
                + ".",
                styles["body"],
            )
        )
    for index, finding in enumerate(findings, start=1):
        block: list = []
        block.append(
            Paragraph(
                f"Finding {index} - {_text(CATEGORY_LABELS.get(finding.category, finding.category))}",
                styles["h2"],
            )
        )
        severity_text = SEVERITY_LABELS.get(finding.severity or "", finding.severity or "-")
        block.append(
            Paragraph(
                f"<b>Rule ID:</b> {_text(finding.rule_id)} &nbsp; | &nbsp; "
                f"<b>Category:</b> {_text(CATEGORY_LABELS.get(finding.category, finding.category))} &nbsp; | &nbsp; "
                f"<b>Type:</b> {_text(severity_text)}",
                styles["small"],
            )
        )
        block.append(Spacer(1, 2))
        block.append(_finding_paragraph_items(finding.explanation, styles))
        block.append(Spacer(1, 3))

        if isinstance(finding.compared_values, dict) and finding.compared_values:
            compared_rows = [["Compared value", "Value"]]
            for key, value in finding.compared_values.items():
                compared_rows.append([_compared_label(str(key)), _display_value(value)])
            block.append(_table(compared_rows, [68 * mm, 108 * mm], styles))
            block.append(Spacer(1, 3))

        if finding.potentially_affected_amount is not None:
            amount_text = (
                "Potentially affected amount: "
                + _money_text(finding.potentially_affected_amount)
                + ". This is an estimate for human verification, not a confirmed loss."
            )
        elif isinstance(finding.compared_values, dict) and finding.compared_values.get("amount_not_repeated"):
            amount_text = (
                "Potentially affected amount: not reported on this finding. The amount for this line is reported once under rule "
                + str(finding.compared_values.get("amount_reported_under") or "-")
                + "."
            )
        else:
            amount_text = "Potentially affected amount: not calculated for this finding."
        block.append(Paragraph(_text(amount_text), styles["small"]))
        block.append(Spacer(1, 2))

        # Source documents and page references.
        source_lines: list[str] = []
        evidence = finding.evidence if isinstance(finding.evidence, list) else []
        for item in evidence:
            if not isinstance(item, dict):
                continue
            role = ROLE_LABELS.get(str(item.get("role") or ""), str(item.get("role") or "source"))
            doc_id = item.get("document_id")
            page = item.get("page")
            available = item.get("source_available", True)
            filename = item.get("source_filename")
            if available and filename:
                reference_text = f"{filename} (document {doc_id})"
            elif available:
                reference_text = f"Document {doc_id}"
            else:
                reference_text = f"Source document deleted (document {doc_id})"
            page_text = f"page {page}" if page is not None else "page not recorded"
            if available:
                source_lines.append(f"{role}: {reference_text}, {page_text}")
            else:
                source_lines.append(
                    f"{role}: {reference_text}, {page_text} - evidence image is no longer available"
                )
        if not source_lines and result.missing_source_document_ids:
            source_lines.append(
                "Source documents were deleted after this run. Evidence images are no longer available."
            )
        if source_lines:
            block.append(
                Paragraph(
                    "<b>Sources:</b> " + _text("; ".join(source_lines)),
                    styles["small"],
                )
            )

        # Human review decision and history.
        block.append(Spacer(1, 2))
        review_status = REVIEW_STATUS_LABELS.get(finding.review_status, finding.review_status)
        decision = DECISION_LABELS.get(finding.review_decision, finding.review_decision or "-")
        review_bits = [f"Review status: {review_status}", f"Decision: {decision}"]
        if finding.review_reason:
            review_bits.append(f"Reason: {finding.review_reason}")
        if finding.reviewed_by:
            review_bits.append(f"Recorded by: {finding.reviewed_by}")
        if finding.reviewed_at:
            review_bits.append(f"Recorded at: {_date_text(finding.reviewed_at)}")
        block.append(Paragraph(_text(". ".join(review_bits) + "."), styles["small"]))
        if finding.review_history:
            history_rows = [["Time (UTC)", "Actor", "Action", "Decision after", "Reason"]]
            for event in finding.review_history:
                after = event.after_value if isinstance(event.after_value, dict) else {}
                decision_after = DECISION_LABELS.get(
                    after.get("review_decision"), after.get("review_decision") or "-"
                )
                history_rows.append(
                    [
                        _date_text(event.timestamp),
                        event.actor,
                        event.action.replace("_", " "),
                        decision_after,
                        event.reason or "-",
                    ]
                )
            block.append(Spacer(1, 2))
            block.append(
                _table(history_rows, [32 * mm, 20 * mm, 32 * mm, 30 * mm, 62 * mm], styles)
            )
        block.append(Spacer(1, 8))
        story.append(KeepTogether(block[:2]))
        story.extend(block[2:])

    # 15. Required disclaimer.
    story.append(PageBreak())
    story.append(Paragraph("Important notice", styles["h1"]))
    story.append(Paragraph(_text(settings.disclaimer), styles["callout"]))
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "Human review decisions record a local user's judgement. An accepted exception does not approve an invoice and does not trigger payment. "
            "The report does not determine fraud and does not claim GST compliance.",
            styles["small"],
        )
    )
    story.append(Spacer(1, 6))
    story.append(Paragraph("Privacy: " + _text(settings.privacy_claim), styles["small"]))
    story.append(
        Paragraph(
            "This report was generated on this computer from saved local data. Ruleset "
            + _text(result.ruleset_version)
            + "; extractor "
            + _text(result.extractor_version or "-")
            + ".",
            styles["small"],
        )
    )

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


_RUN_LOCKS_GUARD = None
_RUN_LOCKS: dict[int, object] = {}


def _get_run_lock(run_id: int):
    import threading

    global _RUN_LOCKS_GUARD
    if _RUN_LOCKS_GUARD is None:
        _RUN_LOCKS_GUARD = threading.Lock()
    with _RUN_LOCKS_GUARD:
        lock = _RUN_LOCKS.get(run_id)
        if lock is None:
            lock = threading.Lock()
            _RUN_LOCKS[run_id] = lock
        return lock


def acquire_run_locks(run_ids: list[int] | set[int] | tuple[int, ...]):
    """Acquire locks for one or more runs in ascending ID order to avoid deadlocks."""
    from contextlib import ExitStack, contextmanager

    @contextmanager
    def _ctx():
        with ExitStack() as stack:
            for rid in sorted({int(r) for r in run_ids}):
                stack.enter_context(_get_run_lock(rid))
            yield

    return _ctx()


def report_filename(settings: Settings, run_id: int) -> str:
    raw = f"{settings.app_name.lower()}-report-run-{int(run_id)}.pdf"
    return "".join(ch for ch in raw if ch.isalnum() or ch in "-_.")


def report_path(settings: Settings, run_id: int) -> Path:
    from app.services.storage import ensure_contained

    filename = report_filename(settings, run_id)
    return ensure_contained(settings.reports_dir, settings.reports_dir / filename)


def remove_cached_report_for_run(settings: Settings, run_id: int) -> bool:
    """Remove a cached PDF report file if present without altering DB run history."""
    try:
        path = report_path(settings, run_id)
    except ValueError:
        return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def generate_report_pdf(
    session: Session,
    settings: Settings,
    run_id: int,
) -> tuple[bytes, str]:
    """Generate the PDF for a saved run, store it locally and write an audit event."""
    from app.services.storage import atomic_write_bytes

    with _get_run_lock(int(run_id)):
        run = session.get(ReconciliationRun, run_id)
        if run is None:
            raise AppError(404, "reconciliation_run_not_found", "Reconciliation run not found.")
        transaction = session.get(Transaction, run.transaction_id)
        if transaction is None:
            raise AppError(404, "transaction_not_found", "Transaction not found.")

        result = build_result_out(session, settings, transaction, run)
        doc_map, _missing = source_doc_map(session, list(run.findings))
        for linked in transaction.documents:
            doc_map[linked.id] = linked

        pdf = _build_pdf(result, run, transaction, doc_map, settings)
        filename = report_filename(settings, run.id)
        path = report_path(settings, run.id)
        atomic_write_bytes(path, pdf)

        record_audit(
            session,
            "reconciliation_run",
            str(run.id),
            "report_generated",
            after={
                "transaction_id": transaction.id,
                "run_id": run.id,
                "findings": len(result.findings),
                "ruleset_version": result.ruleset_version,
                "extractor_version": result.extractor_version,
            },
            actor=settings.actor,
        )
        session.commit()
        return pdf, filename
