"""API tests for transaction creation, linking, suggestions and updates."""
from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog, Document, Transaction
from conftest import upload_and_process


def test_create_and_get_transaction_with_three_processed_documents(client, app):
    po = upload_and_process(client, 1, "po")
    grn = upload_and_process(client, 1, "grn")
    invoice = upload_and_process(client, 1, "invoice")

    response = client.post(
        "/api/transactions",
        json={
            "po_document_id": po,
            "grn_document_id": grn,
            "invoice_document_id": invoice,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "Incomplete"
    assert body["po_document_id"] == po
    assert body["grn_document_id"] == grn
    assert body["invoice_document_id"] == invoice
    assert body["missing_document_types"] == []
    assert body["supplier_name"] == "Cauvery Demo Hardware Distributors"
    assert body["tolerance_settings"] == {
        "quantity_tolerance": "0",
        "price_tolerance": "0.00",
    }
    assert body["latest_run"] is None
    assert {doc["transaction_role"] for doc in body["documents"]} == {
        "po",
        "grn",
        "invoice",
    }
    txn_id = body["id"]

    fetched = client.get(f"/api/transactions/{txn_id}")
    assert fetched.status_code == 200
    assert fetched.json() == body

    listing = client.get("/api/transactions")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == txn_id

    with app.state.session_factory() as session:
        audits = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "transaction",
                AuditLog.entity_id == str(txn_id),
            )
        ).all()
        assert [row.action for row in audits] == ["transaction_created"]
        assert audits[0].actor == "Local user"
        transaction = session.get(Transaction, txn_id)
        assert transaction.status == "Incomplete"
        for doc_id in (po, grn, invoice):
            assert session.get(Document, doc_id).transaction_id == txn_id


def test_create_transaction_with_missing_documents_is_incomplete(client):
    po = upload_and_process(client, 27, "po")
    invoice = upload_and_process(client, 27, "invoice")

    response = client.post(
        "/api/transactions",
        json={"po_document_id": po, "invoice_document_id": invoice},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "Incomplete"
    assert body["missing_document_types"] == ["grn"]
    assert body["grn_document_id"] is None
    assert body["supplier_name"] == "Ganga Synthetic Bearings Ltd."


def test_suggestions_match_po_reference_and_skip_linked_documents(client):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    upload_and_process(client, 2, "po")
    upload_and_process(client, 2, "grn")
    upload_and_process(client, 2, "invoice")

    suggest = client.get(f"/api/transactions/suggestions?po_document_id={po1}")
    assert suggest.status_code == 200, suggest.text
    body = suggest.json()
    assert body["po_document_id"] == po1
    assert body["po_number"] == "PO-2026-1001"
    assert [item["document_id"] for item in body["grn"]] == [grn1]
    assert [item["document_id"] for item in body["invoice"]] == [inv1]
    for item in body["grn"] + body["invoice"]:
        assert item["basis"]
        assert item["extracted_reference"] == "PO-2026-1001"

    linked = client.post(
        "/api/transactions",
        json={
            "po_document_id": po1,
            "grn_document_id": grn1,
            "invoice_document_id": inv1,
        },
    )
    assert linked.status_code == 201
    again = client.get(f"/api/transactions/suggestions?po_document_id={po1}")
    assert again.status_code == 200
    assert again.json()["grn"] == []
    assert again.json()["invoice"] == []

    wrong_type = client.get(f"/api/transactions/suggestions?po_document_id={grn1}")
    assert wrong_type.status_code == 422
    assert wrong_type.json()["error"]["code"] == "document_type_mismatch"
    unknown = client.get("/api/transactions/suggestions?po_document_id=999999")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "document_not_found"


def test_link_validation_rules(client):
    po1 = upload_and_process(client, 1, "po")
    inv1 = upload_and_process(client, 1, "invoice")
    po2 = upload_and_process(client, 2, "po")
    grn2 = upload_and_process(client, 2, "grn")
    inv2 = upload_and_process(client, 2, "invoice")

    first = client.post(
        "/api/transactions",
        json={"po_document_id": po1, "invoice_document_id": inv1},
    )
    assert first.status_code == 201

    conflict = client.post(
        "/api/transactions",
        json={"po_document_id": po2, "invoice_document_id": inv1},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "document_already_linked"

    wrong_type = client.post("/api/transactions", json={"po_document_id": grn2})
    assert wrong_type.status_code == 422
    assert wrong_type.json()["error"]["code"] == "document_type_mismatch"

    duplicate_selection = client.post(
        "/api/transactions",
        json={"grn_document_id": grn2, "invoice_document_id": grn2},
    )
    assert duplicate_selection.status_code == 422
    assert duplicate_selection.json()["error"]["code"] == "duplicate_document_selection"

    second = client.post("/api/transactions", json={"po_document_id": po2})
    assert second.status_code == 201
    tid2 = second.json()["id"]

    conflict_patch = client.patch(
        f"/api/transactions/{tid2}", json={"invoice_document_id": inv1}
    )
    assert conflict_patch.status_code == 409
    assert conflict_patch.json()["error"]["code"] == "document_already_linked"

    wrong_patch = client.patch(
        f"/api/transactions/{tid2}", json={"grn_document_id": inv2}
    )
    assert wrong_patch.status_code == 422
    assert wrong_patch.json()["error"]["code"] == "document_type_mismatch"

    dup_patch = client.patch(
        f"/api/transactions/{tid2}",
        json={"grn_document_id": grn2, "invoice_document_id": grn2},
    )
    assert dup_patch.status_code == 422
    assert dup_patch.json()["error"]["code"] == "duplicate_document_selection"

    missing_doc = client.patch(
        f"/api/transactions/{tid2}", json={"grn_document_id": 999999}
    )
    assert missing_doc.status_code == 404
    assert missing_doc.json()["error"]["code"] == "document_not_found"

    unknown_txn = client.get("/api/transactions/999999")
    assert unknown_txn.status_code == 404
    assert unknown_txn.json()["error"]["code"] == "transaction_not_found"


def test_patch_links_settings_reference_and_audit(client, app):
    po = upload_and_process(client, 1, "po")
    grn = upload_and_process(client, 1, "grn")
    invoice = upload_and_process(client, 1, "invoice")

    created = client.post(
        "/api/transactions",
        json={"po_document_id": po, "invoice_document_id": invoice},
    ).json()
    txn_id = created["id"]
    assert created["missing_document_types"] == ["grn"]

    updated = client.patch(
        f"/api/transactions/{txn_id}",
        json={
            "grn_document_id": grn,
            "reference": "TXN-9001",
            "supplier_name": "Manual Supplier Name",
            "tolerance_settings": {
                "quantity_tolerance": "0.5",
                "price_tolerance": "0.25",
            },
            "reason": "Link the GRN and set tolerances.",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["grn_document_id"] == grn
    assert body["missing_document_types"] == []
    assert body["status"] == "Incomplete"
    assert body["reference"] == "TXN-9001"
    assert body["supplier_name"] == "Manual Supplier Name"
    assert body["tolerance_settings"] == {
        "quantity_tolerance": "0.5",
        "price_tolerance": "0.25",
    }

    # Omitted fields keep their value; null removes a linked document.
    removed = client.patch(
        f"/api/transactions/{txn_id}", json={"grn_document_id": None}
    )
    assert removed.status_code == 200
    rbody = removed.json()
    assert rbody["grn_document_id"] is None
    assert rbody["missing_document_types"] == ["grn"]
    assert rbody["status"] == "Incomplete"
    assert rbody["reference"] == "TXN-9001"
    assert rbody["supplier_name"] == "Manual Supplier Name"

    empty_patch = client.patch(f"/api/transactions/{txn_id}", json={})
    assert empty_patch.status_code == 200
    assert empty_patch.json()["reference"] == "TXN-9001"

    with app.state.session_factory() as session:
        assert session.get(Document, grn).transaction_id is None
        assert session.get(Document, po).transaction_id == txn_id
        audits = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity == "transaction",
                AuditLog.entity_id == str(txn_id),
            )
            .order_by(AuditLog.id)
        ).all()
        assert [row.action for row in audits] == [
            "transaction_created",
            "transaction_updated",
            "transaction_updated",
            "transaction_updated",
        ]
        assert audits[1].reason == "Link the GRN and set tolerances."
        assert audits[1].actor == "Local user"
        assert audits[1].before_value["document_ids"]["grn"] is None
        assert audits[1].after_value["document_ids"]["grn"] == grn
        assert audits[2].before_value["document_ids"]["grn"] == grn
        assert audits[2].after_value["document_ids"]["grn"] is None

    bad_tolerance = client.patch(
        f"/api/transactions/{txn_id}",
        json={"tolerance_settings": {"price_tolerance": "abc"}},
    )
    assert bad_tolerance.status_code == 422
    assert bad_tolerance.json()["error"]["code"] == "invalid_tolerance"

    negative = client.patch(
        f"/api/transactions/{txn_id}",
        json={"tolerance_settings": {"quantity_tolerance": "-1"}},
    )
    assert negative.status_code == 422
    assert negative.json()["error"]["code"] == "invalid_tolerance"

    missing = client.patch("/api/transactions/999999", json={"reference": "X"})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "transaction_not_found"
