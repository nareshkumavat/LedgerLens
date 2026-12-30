"""Tests for Phase 3 backend additions: overview, history, conflicts, deletion integrity and static serving."""
from __future__ import annotations

from sqlalchemy import select

import app.services.ingest as ingest_service
from app.models import AuditLog, Document, Transaction
from conftest import upload_and_process, upload_pdf


def _process(client, doc_id: int) -> dict:
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    job = client.get(f"/api/jobs/{response.json()['id']}").json()
    assert job["state"] == "completed"
    return client.get(f"/api/documents/{doc_id}/extraction").json()


def _create_transaction(client, txn_no: int, reference: str, docs=("po", "grn", "invoice")):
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


def test_overview_counts_are_real_and_empty_state_is_zero(client):
    empty = client.get("/api/overview")
    assert empty.status_code == 200
    body = empty.json()
    assert body["app_name"] == "LedgerLens"
    assert body["total_transactions"] == 0
    assert body["awaiting_review"] == 0
    assert body["discrepancies"] == 0
    assert body["matched"] == 0
    assert body["incomplete"] == 0
    assert body["total_documents"] == 0
    assert body["recent_transactions"] == []

    matched_tid, _ = _create_transaction(client, 1, "TXN-0001")
    assert client.post(f"/api/transactions/{matched_tid}/reconcile").status_code == 200
    discrepancy_tid, _ = _create_transaction(client, 7, "TXN-0007")
    assert client.post(f"/api/transactions/{discrepancy_tid}/reconcile").status_code == 200
    incomplete_tid, _ = _create_transaction(
        client, 27, "TXN-0027", docs=("po", "invoice")
    )
    review_tid, _ = _create_transaction(client, 29, "TXN-0029")
    review_result = client.post(f"/api/transactions/{review_tid}/reconcile").json()
    assert review_result["status"] == "Needs review"

    body = client.get("/api/overview").json()
    assert body["total_transactions"] == 4
    assert body["matched"] == 1
    assert body["discrepancies"] == 1
    assert body["incomplete"] == 1
    assert body["awaiting_review"] == 1
    assert body["total_documents"] == 11
    assert len(body["recent_transactions"]) == 4
    assert body["recent_transactions"][0]["id"] == review_tid


def test_document_history_lists_corrections_and_conflicts(client, app, monkeypatch):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    field_before = {item["field_name"]: item for item in original["fields"]}["supplier_name"]
    item_before = original["line_items"][0]
    patch = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Corrected Demo Supplier"}],
            "line_items": [{"id": item_before["id"], "quantity": "40"}],
        },
    )
    assert patch.status_code == 200

    real_extract = ingest_service.extract_structured

    def changed_extract(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field in result.fields:
            if field.field_name == "supplier_name":
                field.raw_value = "Changed Demo Supplier"
                field.normalised_value = "Changed Demo Supplier"
        for row in result.line_items:
            if row.row_index == 0:
                row.raw["quantity"] = "99"
                row.norm["quantity"] = "99"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", changed_extract)
    reprocessed = _process(client, doc_id)
    field = {item["field_name"]: item for item in reprocessed["fields"]}["supplier_name"]
    assert "correction_conflict" in field["validation_flags"]
    assert field["needs_review"] is True

    history = client.get(f"/api/documents/{doc_id}/history")
    assert history.status_code == 200
    events = history.json()["events"]
    assert history.json()["document_id"] == doc_id
    # The conflict event stores the previous extracted value in before_value.
    conflict_events = [event for event in events if event["action"] == "extraction_correction_conflict"]
    assert conflict_events
    assert conflict_events[0]["before_value"]["normalised_value"] == field_before["normalised_value"]
    assert conflict_events[0]["after_value"]["normalised_value"] == "Changed Demo Supplier"
    assert conflict_events[0]["after_value"]["corrected_value"] == "Corrected Demo Supplier"
    assert any(event["action"] == "extracted_field_corrected" for event in events)
    assert any(event["action"] == "line_item_corrected" for event in events)
    assert all(event["actor"] == "Local user" for event in events)

    # Keep the user correction on the field.
    keep = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "field",
            "field_name": "supplier_name",
            "decision": "keep_correction",
            "reason": "Checked against the signed copy.",
        },
    )
    assert keep.status_code == 200, keep.text
    kept_field = {item["field_name"]: item for item in keep.json()["fields"]}["supplier_name"]
    assert kept_field["corrected_value"] == "Corrected Demo Supplier"
    assert kept_field["normalised_value"] == "Changed Demo Supplier"
    assert "correction_conflict" not in (kept_field["validation_flags"] or [])
    assert kept_field["needs_review"] is False

    with app.state.session_factory() as session:
        field_id = kept_field["id"]
        rows = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "extracted_field",
                AuditLog.entity_id == str(field_id),
                AuditLog.action == "extraction_correction_kept",
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].reason == "Checked against the signed copy."
        assert rows[0].after_value["decision"] == "keep_correction"
        assert rows[0].before_value["corrected_value"] == "Corrected Demo Supplier"

    repeat = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={"target": "field", "field_name": "supplier_name", "decision": "keep_correction"},
    )
    assert repeat.status_code == 422
    assert repeat.json()["error"]["code"] == "conflict_not_found"

    # Accept the new extraction value on the line item.
    accept = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "line_item",
            "line_item_id": item_before["id"],
            "key": "quantity",
            "decision": "accept_extraction",
            "reason": "The new reading is clearer.",
        },
    )
    assert accept.status_code == 200, accept.text
    item = {row["id"]: row for row in accept.json()["line_items"]}[item_before["id"]]
    assert item["quantity_norm"] == "99"
    assert item["quantity_corrected"] is None
    assert "correction_conflict" not in (item["validation_flags"] or [])
    assert item["needs_review"] is False
    assert item["corrected_by"] is None
    with app.state.session_factory() as session:
        rows = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "line_item",
                AuditLog.entity_id == str(item_before["id"]),
                AuditLog.action == "extraction_correction_replaced",
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].after_value["decision"] == "accept_extraction"
        assert rows[0].after_value["corrected_value"] is None

    bad_target = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={"target": "line_item", "decision": "keep_correction"},
    )
    assert bad_target.status_code == 422
    assert bad_target.json()["error"]["code"] == "invalid_conflict_resolution"
    bad_line = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "line_item",
            "line_item_id": 999999,
            "key": "quantity",
            "decision": "keep_correction",
        },
    )
    assert bad_line.status_code == 404
    assert bad_line.json()["error"]["code"] == "line_item_not_found"
    unknown_doc = client.post(
        "/api/documents/999999/conflicts/resolve",
        json={"target": "field", "field_name": "supplier_name", "decision": "keep_correction"},
    )
    assert unknown_doc.status_code == 404
    assert client.get("/api/documents/999999/history").status_code == 404


def test_deleting_linked_document_keeps_history_but_marks_source_unavailable(client, app):
    tid, ids = _create_transaction(client, 7, "TXN-0007-DEL")
    result = client.post(f"/api/transactions/{tid}/reconcile").json()
    assert result["status"] == "Discrepancy"

    delete = client.delete(f"/api/documents/{ids['invoice']}?confirm=true&reason=Wrong upload")
    assert delete.status_code == 204

    txn = client.get(f"/api/transactions/{tid}").json()
    assert txn["status"] == "Incomplete"
    assert txn["invoice_document_id"] is None
    assert txn["missing_document_types"] == ["invoice"]

    results = client.get(f"/api/transactions/{tid}/results")
    assert results.status_code == 200
    body = results.json()
    assert ids["invoice"] in body["missing_source_document_ids"]
    evidence = body["findings"][0]["evidence"]
    deleted = [item for item in evidence if item["document_id"] == ids["invoice"]]
    assert deleted and all(item["source_available"] is False for item in deleted)
    assert all(item["source_filename"] is None for item in deleted)
    # Earlier finding and run history are kept, not erased.
    assert len(body["findings"]) == 1
    assert body["findings"][0]["rule_id"] == "quantity_exceeds_received"
    assert body["run_id"] == result["run_id"]

    with app.state.session_factory() as session:
        tx = session.get(Transaction, tid)
        assert tx is not None and tx.status == "Incomplete"
        audit = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "transaction",
                AuditLog.entity_id == str(tid),
                AuditLog.action == "transaction_document_deleted",
            )
        ).all()
        assert len(audit) == 1
        assert audit[0].before_value == {"status": "Discrepancy"}
        assert audit[0].after_value["deleted_document_id"] == ids["invoice"]
        assert audit[0].actor == "Local user"


def test_frontend_dist_is_served_with_spa_fallback_and_api_404_kept(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=\"root\">LedgerLens UI</div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('local');", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "data",
        frontend_dist=dist,
        app_name="InvoiceCheck Demo",
        allow_test_client=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "LedgerLens UI" in root.text
        deep = client.get("/transactions/42")
        assert deep.status_code == 200
        assert "LedgerLens UI" in deep.text
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "local" in asset.text
        missing_asset = client.get("/assets/missing.js")
        assert missing_asset.status_code == 404
        api_missing = client.get("/api/does-not-exist")
        assert api_missing.status_code == 404
        assert "LedgerLens UI" not in api_missing.text
        health = client.get("/api/health").json()
        assert health["app_name"] == "InvoiceCheck Demo"
        overview = client.get("/api/overview").json()
        assert overview["app_name"] == "InvoiceCheck Demo"
    app.state.engine.dispose()
