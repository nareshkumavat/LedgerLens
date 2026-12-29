"""Tests for the saved-run PDF report route and its contents."""
from __future__ import annotations

import pymupdf
from sqlalchemy import select

from app.config import DISCLAIMER
from app.models import AuditLog
from conftest import upload_and_process


def _pdf_text(data: bytes) -> str:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return " ".join(" ".join(page.get_text().split()) for page in doc)
    finally:
        doc.close()


def _create_txn(client, txn_no: int, reference: str, docs=("po", "grn", "invoice")):
    ids = {key: upload_and_process(client, txn_no, key) for key in docs}
    payload = {
        f"{key}_document_id": ids[key]
        for key in ("po", "grn", "invoice")
        if key in ids
    }
    payload["reference"] = reference
    response = client.post("/api/transactions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"], ids


def test_clean_run_report_pdf_content_and_audit(client, settings, app):
    tid, ids = _create_txn(client, 1, "TXN-0001")
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    run_id = result["run_id"]

    response = client.get(f"/api/reports/{run_id}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].endswith(f'ledgerlens-report-run-{run_id}.pdf"')
    assert response.content.startswith(b"%PDF-")
    assert (settings.reports_dir / f"ledgerlens-report-run-{run_id}.pdf").is_file()

    text = _pdf_text(response.content)
    assert "LedgerLens" in text
    assert "TXN-0001" in text
    assert "Matched" in text
    assert "v1" in text
    assert "native-pdf-v1" in text
    assert "No findings were recorded" in text
    assert "txn_0001_po.pdf" in text and "txn_0001_grn.pdf" in text and "txn_0001_invoice.pdf" in text
    assert "INR 0.00" in text
    assert "Report generated" in text
    assert DISCLAIMER.replace("  ", " ") in text
    assert "not a confirmed loss" in text
    assert "does not determine fraud" in text
    assert str(settings.data_dir) not in text

    with app.state.session_factory() as session:
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "report_generated")
        ).all()
        assert len(audit) == 1
        assert audit[0].actor == "Local user"
        assert audit[0].entity == "reconciliation_run"
        assert audit[0].entity_id == str(run_id)
        assert audit[0].after_value["transaction_id"] == tid


def test_report_shows_comparison_values_sources_and_review_decision(client):
    tid, ids = _create_txn(client, 7, "TXN-0007")
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    finding = result["findings"][0]
    run_id = result["run_id"]

    review = client.patch(
        f"/api/findings/{finding['id']}",
        json={
            "reviewed": True,
            "decision": "accepted_exception",
            "reason": "Short delivery agreed with supplier.",
        },
    )
    assert review.status_code == 200

    response = client.get(f"/api/reports/{run_id}")
    assert response.status_code == 200
    text = _pdf_text(response.content)
    assert "Discrepancy" in text
    assert "quantity_exceeds_received" in text
    assert "INR 2460.00" in text
    assert "Accepted quantity (GRN)" in text and "Invoiced quantity" in text
    assert "Calculated difference" in text
    assert "txn_0007_invoice.pdf" in text
    assert "page 1" in text
    assert "Accepted exception" in text
    assert "Short delivery agreed with supplier." in text
    assert "Recorded by: Local user" in text
    assert "finding reviewed" in text
    assert DISCLAIMER in text


def test_report_does_not_double_count_overlapping_line_findings(client):
    tid, ids = _create_txn(client, 7, "TXN-0007-OVERLAP")
    extraction = client.get(f"/api/documents/{ids['invoice']}/extraction").json()
    target = None
    for row in extraction["line_items"]:
        if (row.get("sku_corrected") or row.get("sku_norm")) == "CB-10MM":
            target = row
            break
    assert target is not None
    qty = target["quantity_corrected"] or target["quantity_norm"]
    price = float(target["unit_price_corrected"] or target["unit_price_norm"])
    new_price = f"{price + 10:.2f}"
    from decimal import Decimal

    new_amount = f"{(Decimal(qty) * Decimal(new_price)).quantize(Decimal('0.01')):.2f}"
    patch = client.patch(
        f"/api/documents/{ids['invoice']}/extraction",
        json={
            "line_items": [
                {"id": target["id"], "unit_price": new_price, "line_amount": new_amount}
            ],
            "reason": "Overlap test setup",
        },
    )
    assert patch.status_code == 200, patch.text
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    rules = {finding["rule_id"]: finding for finding in result["findings"]}
    assert "quantity_exceeds_received" in rules and "unit_price_mismatch" in rules
    quantity_finding = rules["quantity_exceeds_received"]
    price_finding = rules["unit_price_mismatch"]
    assert quantity_finding["potentially_affected_amount"] is not None
    assert price_finding["potentially_affected_amount"] is None
    assert price_finding["compared_values"]["amount_not_repeated"] is True
    assert (
        price_finding["compared_values"]["amount_reported_under"]
        == "quantity_exceeds_received"
    )
    total = result["summary"]["total_potentially_affected_amount"]

    text = _pdf_text(client.get(f"/api/reports/{result['run_id']}").content)
    assert f"INR {total}" in text
    assert "not reported on this finding" in text
    assert "quantity_exceeds_received" in text


def test_missing_document_and_unknown_run_report(client):
    tid, ids = _create_txn(client, 27, "TXN-0027", docs=("po", "invoice"))
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    assert result["status"] == "Incomplete"
    text = _pdf_text(client.get(f"/api/reports/{result['run_id']}").content)
    assert "Incomplete" in text
    assert "missing_document" in text
    assert "Goods Receipt Note" in text and "Missing from transaction" in text
    assert "No line comparison was made" in text

    missing = client.get("/api/reports/999999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "reconciliation_run_not_found"


def test_deleted_source_document_is_marked_in_report(client, settings):
    tid, ids = _create_txn(client, 7, "TXN-0007-DELETE")
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    run_id = result["run_id"]
    delete = client.delete(f"/api/documents/{ids['invoice']}?confirm=true")
    assert delete.status_code == 204

    after = client.get(f"/api/transactions/{tid}/results").json()
    assert ids["invoice"] in after["missing_source_document_ids"]
    evidence = after["findings"][0]["evidence"]
    deleted_evidence = [item for item in evidence if item["document_id"] == ids["invoice"]]
    assert deleted_evidence and all(item["source_available"] is False for item in deleted_evidence)
    remaining = [item for item in evidence if item["document_id"] != ids["invoice"]]
    assert remaining and all(item["source_available"] is True for item in remaining)

    text = _pdf_text(client.get(f"/api/reports/{run_id}").content)
    assert "Deleted after this run" in text
    assert "evidence unavailable" in text
    assert "Source document deleted" in text
    assert "evidence image is no longer available" in text
    assert str(settings.data_dir) not in text
