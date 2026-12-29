"""API tests for reconciliation runs, results and stored run history."""
from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog, Finding, ItemMatch, ReconciliationRun
from conftest import upload_and_process


def _transaction(client, txn_no, reference=None, docs=("po", "grn", "invoice")):
    ids = {key: upload_and_process(client, txn_no, key) for key in docs}
    payload = {
        f"{key}_document_id": ids[key]
        for key in ("po", "grn", "invoice")
        if key in ids
    }
    if reference:
        payload["reference"] = reference
    response = client.post("/api/transactions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"], ids


def test_clean_transaction_matches_and_returns_result(client, settings):
    tid, ids = _transaction(client, 1, "TXN-0001")
    response = client.post(f"/api/transactions/{tid}/reconcile")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "Matched"
    assert body["transaction"]["status"] == "Matched"
    assert body["ruleset_version"] == "v1"
    assert body["extractor_version"] == "native-pdf-v1"
    assert body["disclaimer"] == settings.disclaimer
    assert isinstance(body["run_id"], int)
    assert body["created_at"] and body["finished_at"]
    assert body["summary"] == {
        "total_findings": 0,
        "open_findings": 0,
        "reviewed_findings": 0,
        "by_category": {},
        "total_potentially_affected_amount": "0.00",
    }
    assert body["findings"] == []
    assert len(body["item_matches"]) == 4
    for match in body["item_matches"]:
        assert match["method"] == "sku"
        assert match["score"] == "100.00"
        assert match["status"] == "auto"
        assert match["po_row"] is not None
        assert match["grn_row"] is not None
        assert match["invoice_row"] is not None
        assert match["po"]["role"] == "po"
        assert match["grn"]["role"] == "grn"
        assert match["invoice"]["role"] == "invoice"
        assert match["po"]["document_id"] == ids["po"]
        assert match["grn"]["document_id"] == ids["grn"]
        assert match["invoice"]["document_id"] == ids["invoice"]

    fetched = client.get(f"/api/transactions/{tid}/results")
    assert fetched.status_code == 200
    assert fetched.json() == body
    assert client.get(f"/api/transactions/{tid}").json()["status"] == "Matched"


def _reconciled_discrepancy(client, app):
    tid, ids = _transaction(client, 7, "TXN-0007")
    first = client.post(f"/api/transactions/{tid}/reconcile")
    assert first.status_code == 200, first.text
    return tid, ids, first.json()


def test_discrepancy_transaction_finding_and_evidence(client):
    tid, ids, body = _reconciled_discrepancy(client, None)
    assert body["status"] == "Discrepancy"
    assert body["transaction"]["status"] == "Discrepancy"
    assert body["summary"]["total_findings"] == 1
    assert body["summary"]["open_findings"] == 1
    assert body["summary"]["reviewed_findings"] == 0
    assert body["summary"]["by_category"] == {"quantity_mismatch": 1}
    assert body["summary"]["total_potentially_affected_amount"] == "2460.00"
    assert len(body["item_matches"]) == 4
    assert len(body["findings"]) == 1

    finding = body["findings"][0]
    assert finding["rule_id"] == "quantity_exceeds_received"
    assert finding["category"] == "quantity_mismatch"
    assert finding["severity"] == "high"
    assert finding["potentially_affected_amount"] == "2460.00"
    assert finding["review_status"] == "open"
    assert finding["review_decision"] is None
    assert finding["review_history"] == []
    assert finding["line_refs"]["product_key"] == "CB-10MM"
    assert finding["line_refs"]["po_row"] == 0
    assert finding["line_refs"]["grn_row"] == 1
    assert finding["line_refs"]["invoice_row"] == 2
    assert finding["compared_values"] == {
        "ordered_qty": "72",
        "accepted_qty": "69",
        "invoiced_qty": "72",
        "difference": "3",
    }
    assert "2460.00" in finding["explanation"]
    assert "72" in finding["explanation"] and "69" in finding["explanation"]

    evidence = finding["evidence"]
    assert {item["role"] for item in evidence} == {"po", "grn", "invoice"}
    assert {item["document_id"] for item in evidence} == {
        ids["po"],
        ids["grn"],
        ids["invoice"],
    }
    for item in evidence:
        assert item["page"] >= 1
        assert len(item["bbox"]) == 4
        assert item["row_index"] is not None
        assert item["line_id"] is not None


def test_repeat_run_keeps_old_findings_and_history(client, app):
    tid, ids, first_body = _reconciled_discrepancy(client, app)
    first_run_id = first_body["run_id"]
    first_finding_id = first_body["findings"][0]["id"]

    second = client.post(f"/api/transactions/{tid}/reconcile")
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["run_id"] != first_run_id
    assert second_body["status"] == "Discrepancy"
    second_finding = second_body["findings"][0]
    assert second_finding["id"] != first_finding_id
    assert second_finding["run_id"] == second_body["run_id"]

    old = client.get(f"/api/transactions/{tid}/results?run_id={first_run_id}")
    assert old.status_code == 200
    assert old.json()["run_id"] == first_run_id
    assert old.json()["findings"][0]["id"] == first_finding_id

    latest = client.get(f"/api/transactions/{tid}/results")
    assert latest.status_code == 200
    assert latest.json()["run_id"] == second_body["run_id"]

    with app.state.session_factory() as session:
        assert len(session.scalars(select(ReconciliationRun)).all()) == 2
        assert len(session.scalars(select(Finding)).all()) == 2
        assert len(session.scalars(select(ItemMatch)).all()) == 8
        audits = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "transaction",
                AuditLog.entity_id == str(tid),
                AuditLog.action == "reconciliation_completed",
            )
        ).all()
        assert len(audits) == 2
        assert all(row.actor == "Local user" for row in audits)

    bad_run = client.get(f"/api/transactions/{tid}/results?run_id=999999")
    assert bad_run.status_code == 404
    assert bad_run.json()["error"]["code"] == "reconciliation_run_not_found"


def test_missing_document_result_is_incomplete(client):
    tid, ids = _transaction(client, 27, "TXN-0027", docs=("po", "invoice"))

    no_run = client.get(f"/api/transactions/{tid}/results")
    assert no_run.status_code == 404
    assert no_run.json()["error"]["code"] == "reconciliation_run_not_found"

    response = client.post(f"/api/transactions/{tid}/reconcile")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "Incomplete"
    assert body["transaction"]["status"] == "Incomplete"
    assert body["item_matches"] == []
    assert len(body["findings"]) == 1
    finding = body["findings"][0]
    assert finding["rule_id"] == "missing_document"
    assert finding["category"] == "missing_document"
    assert finding["severity"] == "medium"
    assert finding["compared_values"] == {
        "missing_document_type": "grn",
        "present_document_types": ["po", "invoice"],
    }
    assert finding["potentially_affected_amount"] is None
    assert body["summary"]["total_findings"] == 1
    assert body["summary"]["total_potentially_affected_amount"] == "0.00"
    assert finding["evidence"]
    for item in finding["evidence"]:
        assert item["role"] in ("po", "grn", "invoice")
        assert item["document_id"] in ids.values()

    unknown = client.post("/api/transactions/999999/reconcile")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "transaction_not_found"
    unknown_results = client.get("/api/transactions/999999/results")
    assert unknown_results.status_code == 404
    assert unknown_results.json()["error"]["code"] == "transaction_not_found"
