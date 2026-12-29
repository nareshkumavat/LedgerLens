"""Tests for preserving user corrections, audit history and conflicts on reprocessing."""
from __future__ import annotations

from sqlalchemy import func, select

import app.services.ingest as ingest_service
from app.models import AuditLog, ExtractedField, LineItem
from conftest import upload_pdf


def _process(client, doc_id: int) -> dict:
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    job = client.get(f"/api/jobs/{response.json()['id']}").json()
    assert job["state"] == "completed"
    return client.get(f"/api/documents/{doc_id}/extraction").json()


def test_reprocessing_preserves_field_and_line_corrections_and_audit(client, app):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    field_before = {item["field_name"]: item for item in original["fields"]}["supplier_name"]
    item_before = original["line_items"][0]

    patch = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Corrected Demo Supplier"}],
            "line_items": [{"id": item_before["id"], "quantity": "40", "unit_price": "500.50"}],
            "reason": "Manual check before reprocess",
        },
    )
    assert patch.status_code == 200

    with app.state.session_factory() as session:
        field_id = field_before["id"]
        line_id = item_before["id"]
        audit_before = {
            (row.entity, row.entity_id, row.action)
            for row in session.scalars(select(AuditLog)).all()
        }

    # Reprocess the same stored file.
    reprocessed = _process(client, doc_id)
    fields = {item["field_name"]: item for item in reprocessed["fields"]}
    field = fields["supplier_name"]
    assert field["id"] == field_id
    assert field["raw_value"] == field_before["raw_value"] == "Cauvery Demo Hardware Distributors"
    assert field["normalised_value"] == field_before["normalised_value"]
    assert field["corrected_value"] == "Corrected Demo Supplier"
    assert field["corrected_by"] == "Local user"
    assert field["corrected_at"] is not None
    assert field["needs_review"] is False
    assert "correction_conflict" not in (field["validation_flags"] or [])

    items = {item["id"]: item for item in reprocessed["line_items"]}
    item = items[line_id]
    assert item["quantity_raw"] == item_before["quantity_raw"] == "6"
    assert item["quantity_norm"] == item_before["quantity_norm"] == "6"
    assert item["quantity_corrected"] == "40"
    assert item["unit_price_corrected"] == "500.50"
    assert item["corrected_by"] == "Local user"
    assert item["description_raw"] == item_before["description_raw"]
    assert item["needs_review"] is False

    with app.state.session_factory() as session:
        actions = {
            (row.entity, row.entity_id, row.action)
            for row in session.scalars(select(AuditLog)).all()
        }
        # Earlier correction audit rows are still present.
        assert ("extracted_field", str(field_id), "extracted_field_corrected") in actions
        assert ("line_item", str(line_id), "line_item_corrected") in actions
        assert actions >= audit_before
        assert session.get(ExtractedField, field_id).corrected_value == "Corrected Demo Supplier"
        assert session.get(LineItem, line_id).quantity_corrected == "40"
        assert session.scalar(select(func.count()).select_from(ExtractedField)) == 14
        assert session.scalar(select(func.count()).select_from(LineItem)) == 4


def test_reprocessing_conflict_flags_correction_for_review_without_deleting_it(
    client, app, monkeypatch
):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    field_before = {item["field_name"]: item for item in original["fields"]}["supplier_name"]
    item_before = original["line_items"][0]
    client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Corrected Demo Supplier"}],
            "line_items": [{"id": item_before["id"], "quantity": "40"}],
        },
    )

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
    assert field["raw_value"] == "Changed Demo Supplier"
    assert field["normalised_value"] == "Changed Demo Supplier"
    assert field["corrected_value"] == "Corrected Demo Supplier"
    assert field["corrected_by"] == "Local user"
    assert field["needs_review"] is True
    assert "correction_conflict" in field["validation_flags"]

    item = {row["id"]: row for row in reprocessed["line_items"]}[item_before["id"]]
    assert item["quantity_raw"] == "99"
    assert item["quantity_norm"] == "99"
    assert item["quantity_corrected"] == "40"
    assert item["needs_review"] is True
    assert "correction_conflict" in item["validation_flags"]

    with app.state.session_factory() as session:
        actions = [
            (row.entity, row.entity_id, row.action)
            for row in session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        ]
        assert ("extracted_field", str(field["id"]), "extracted_field_corrected") in actions
        assert ("extracted_field", str(field["id"]), "extraction_correction_conflict") in actions
        assert ("line_item", str(item_before["id"]), "line_item_corrected") in actions
        assert (
            "line_item",
            str(item_before["id"]),
            "extraction_line_correction_conflict",
        ) in actions

    # If new extraction equals the user correction, the conflict is resolved and cleared.
    def matching_extract(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field_item in result.fields:
            if field_item.field_name == "supplier_name":
                field_item.raw_value = "Corrected Demo Supplier"
                field_item.normalised_value = "Corrected Demo Supplier"
        for row in result.line_items:
            if row.row_index == 0:
                row.raw["quantity"] = "40"
                row.norm["quantity"] = "40"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", matching_extract)
    resolved = _process(client, doc_id)
    field = {entry["field_name"]: entry for entry in resolved["fields"]}["supplier_name"]
    assert field["corrected_value"] == "Corrected Demo Supplier"
    assert field["needs_review"] is False
    assert "correction_conflict" not in (field["validation_flags"] or [])
    item = {row["id"]: row for row in resolved["line_items"]}[item_before["id"]]
    assert item["quantity_corrected"] == "40"
    assert item["needs_review"] is False
    assert "correction_conflict" not in (item["validation_flags"] or [])
    with app.state.session_factory() as session:
        actions = [
            (row.entity, row.entity_id, row.action)
            for row in session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        ]
        assert ("extracted_field", str(field["id"]), "extraction_correction_conflict_resolved") in actions
        assert (
            "line_item",
            str(item_before["id"]),
            "extraction_line_correction_conflict_resolved",
        ) in actions


def test_reprocessing_keeps_correction_when_item_disappears(client, app, monkeypatch):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    item_before = original["line_items"][0]
    client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"line_items": [{"id": item_before["id"], "quantity": "40"}]},
    )

    real_extract = ingest_service.extract_structured

    def drop_row_extract(pages, doc_type):
        result = real_extract(pages, doc_type)
        result.line_items = [row for row in result.line_items if row.row_index != 0]
        for index, row in enumerate(result.line_items):
            row.row_index = index
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", drop_row_extract)
    reprocessed = _process(client, doc_id)
    items = {row["id"]: row for row in reprocessed["line_items"]}
    assert item_before["id"] in items
    kept = items[item_before["id"]]
    assert kept["quantity_corrected"] == "40"
    assert kept["needs_review"] is True
    assert "correction_source_missing" in kept["validation_flags"]
    assert len(items) == 4
    with app.state.session_factory() as session:
        assert session.get(LineItem, item_before["id"]).quantity_corrected == "40"
        actions = [
            row.action for row in session.scalars(select(AuditLog)).all()
        ]
        assert "extraction_line_correction_source_missing" in actions


def test_reprocessing_twice_preserves_unresolved_header_conflict_and_respects_resolution(
    client, app, monkeypatch
):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    field_id = {item["field_name"]: item for item in original["fields"]}["supplier_name"]["id"]
    client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"fields": [{"field_name": "supplier_name", "corrected_value": "User Verified Supplier"}]},
    )

    real_extract = ingest_service.extract_structured

    def changed_extract(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field in result.fields:
            if field.field_name == "supplier_name":
                field.raw_value = "Changed Supplier B"
                field.normalised_value = "Changed Supplier B"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", changed_extract)

    # First reprocess introduces the conflict.
    first = _process(client, doc_id)
    f1 = {item["field_name"]: item for item in first["fields"]}["supplier_name"]
    assert f1["corrected_value"] == "User Verified Supplier"
    assert f1["needs_review"] is True
    assert "correction_conflict" in (f1["validation_flags"] or [])

    # Second identical reprocess must preserve the unresolved conflict without false resolution audit.
    second = _process(client, doc_id)
    f2 = {item["field_name"]: item for item in second["fields"]}["supplier_name"]
    assert f2["corrected_value"] == "User Verified Supplier"
    assert f2["normalised_value"] == "Changed Supplier B"
    assert f2["needs_review"] is True
    assert "correction_conflict" in (f2["validation_flags"] or [])
    with app.state.session_factory() as session:
        actions = [
            row.action
            for row in session.scalars(
                select(AuditLog)
                .where(AuditLog.entity == "extracted_field", AuditLog.entity_id == str(field_id))
                .order_by(AuditLog.id)
            ).all()
        ]
        assert actions.count("extraction_correction_conflict") == 1
        assert "extraction_correction_conflict_resolved" not in actions

    # Explicit keep_correction remains respected on subsequent identical reprocess.
    kept = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "field",
            "field_name": "supplier_name",
            "decision": "keep_correction",
            "reason": "Verified manually",
        },
    )
    assert kept.status_code == 200
    after_keep = _process(client, doc_id)
    fk = {item["field_name"]: item for item in after_keep["fields"]}["supplier_name"]
    assert fk["corrected_value"] == "User Verified Supplier"
    assert fk["needs_review"] is False
    assert "correction_conflict" not in (fk["validation_flags"] or [])

    # A new different extraction raises a conflict again; explicit accept_extraction clears correction and stays clean.
    def changed_extract_c(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field in result.fields:
            if field.field_name == "supplier_name":
                field.raw_value = "Changed Supplier C"
                field.normalised_value = "Changed Supplier C"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", changed_extract_c)
    third = _process(client, doc_id)
    f3 = {item["field_name"]: item for item in third["fields"]}["supplier_name"]
    assert "correction_conflict" in (f3["validation_flags"] or [])
    accepted = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={"target": "field", "field_name": "supplier_name", "decision": "accept_extraction"},
    )
    assert accepted.status_code == 200
    after_accept = _process(client, doc_id)
    fa = {item["field_name"]: item for item in after_accept["fields"]}["supplier_name"]
    assert fa["corrected_value"] is None
    assert fa["normalised_value"] == "Changed Supplier C"
    assert fa["needs_review"] is False
    assert "correction_conflict" not in (fa["validation_flags"] or [])


def test_reprocessing_preserves_exact_line_item_conflicts_and_kept_corrections(
    client, app, monkeypatch
):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    original = _process(client, doc_id)
    line_id = original["line_items"][0]["id"]
    original_qty = original["line_items"][0]["quantity_norm"]
    original_price = original["line_items"][0]["unit_price_norm"]

    # Correct both quantity and unit_price on the same line item.
    patch = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"line_items": [{"id": line_id, "quantity": "40", "unit_price": "500.00"}]},
    )
    assert patch.status_code == 200

    real_extract = ingest_service.extract_structured

    # Step 1: extraction changes quantity only -> conflict on quantity ONLY.
    def change_qty(pages, doc_type):
        result = real_extract(pages, doc_type)
        for row in result.line_items:
            if row.row_index == 0:
                row.raw["quantity"] = "99"
                row.norm["quantity"] = "99"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", change_qty)
    r1 = _process(client, doc_id)
    item1 = {r["id"]: r for r in r1["line_items"]}[line_id]
    assert "correction_conflict" in (item1["validation_flags"] or [])
    assert item1["conflicting_field_keys"] == ["quantity"]
    assert item1["needs_review"] is True
    assert item1["quantity_corrected"] == "40"
    assert item1["unit_price_corrected"] == "500.00"
    # Unrelated rows report an empty conflict list and no audit-log fields leak.
    other_rows = [r for r in r1["line_items"] if r["id"] != line_id]
    assert all(r["conflicting_field_keys"] == [] for r in other_rows)
    assert "audit_logs" not in r1 and "history" not in r1

    # Step 2: identical reprocess keeps the quantity conflict active with no false resolution event.
    r2 = _process(client, doc_id)
    item2 = {r["id"]: r for r in r2["line_items"]}[line_id]
    assert "correction_conflict" in (item2["validation_flags"] or [])
    assert item2["conflicting_field_keys"] == ["quantity"]
    assert item2["needs_review"] is True
    assert item2["quantity_corrected"] == "40"
    with app.state.session_factory() as session:
        actions = [
            row.action
            for row in session.scalars(
                select(AuditLog)
                .where(AuditLog.entity == "line_item", AuditLog.entity_id == str(line_id))
                .order_by(AuditLog.id)
            ).all()
        ]
        assert actions.count("extraction_line_correction_conflict") == 1
        assert "extraction_line_correction_conflict_resolved" not in actions

    # Step 3: explicitly keep_correction on quantity -> conflict clears and stays clean on reprocess.
    kept = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "line_item",
            "line_item_id": line_id,
            "key": "quantity",
            "decision": "keep_correction",
            "reason": "Confirmed quantity 40",
        },
    )
    assert kept.status_code == 200
    item_kept = {r["id"]: r for r in kept.json()["line_items"]}[line_id]
    assert item_kept["quantity_corrected"] == "40"
    assert "correction_conflict" not in (item_kept["validation_flags"] or [])
    assert item_kept["conflicting_field_keys"] == []
    assert item_kept["needs_review"] is False

    r3 = _process(client, doc_id)
    item3 = {r["id"]: r for r in r3["line_items"]}[line_id]
    assert "correction_conflict" not in (item3["validation_flags"] or [])
    assert item3["conflicting_field_keys"] == []
    assert item3["needs_review"] is False

    # Step 4: extraction now changes unit_price ONLY (while quantity stays at 99 with kept correction 40).
    def change_qty_and_price(pages, doc_type):
        result = real_extract(pages, doc_type)
        for row in result.line_items:
            if row.row_index == 0:
                row.raw["quantity"] = "99"
                row.norm["quantity"] = "99"
                row.raw["unit_price"] = "750.00"
                row.norm["unit_price"] = "750.00"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", change_qty_and_price)
    r4 = _process(client, doc_id)
    item4 = {r["id"]: r for r in r4["line_items"]}[line_id]
    assert "correction_conflict" in (item4["validation_flags"] or [])
    assert item4["conflicting_field_keys"] == ["unit_price"]
    assert item4["needs_review"] is True
    # Reprocess the exact same changed extraction again: ONLY unit_price must remain conflicted, NOT quantity.
    r5 = _process(client, doc_id)
    item5 = {r["id"]: r for r in r5["line_items"]}[line_id]
    assert "correction_conflict" in (item5["validation_flags"] or [])
    assert item5["conflicting_field_keys"] == ["unit_price"]
    assert item5["needs_review"] is True
    assert item5["quantity_corrected"] == "40"
    assert item5["unit_price_corrected"] == "500.00"

    with app.state.session_factory() as session:
        assert ingest_service.open_line_conflict_keys(session, line_id) == {"unit_price"}
        actions = [
            row.action
            for row in session.scalars(
                select(AuditLog)
                .where(AuditLog.entity == "line_item", AuditLog.entity_id == str(line_id))
                .order_by(AuditLog.id)
            ).all()
        ]
        assert "extraction_line_correction_conflict_resolved" not in actions

    # Step 5: trying to resolve the non-conflicting kept quantity key must be rejected.
    bad_resolve = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "line_item",
            "line_item_id": line_id,
            "key": "quantity",
            "decision": "accept_extraction",
        },
    )
    assert bad_resolve.status_code == 422
    assert bad_resolve.json()["error"]["code"] == "conflict_not_found"

    # Step 6: later extraction matching unit_price_corrected resolves unit_price automatically.
    def match_price(pages, doc_type):
        result = real_extract(pages, doc_type)
        for row in result.line_items:
            if row.row_index == 0:
                row.raw["quantity"] = "99"
                row.norm["quantity"] = "99"
                row.raw["unit_price"] = "500.00"
                row.norm["unit_price"] = "500.00"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", match_price)
    r6 = _process(client, doc_id)
    item6 = {r["id"]: r for r in r6["line_items"]}[line_id]
    assert "correction_conflict" not in (item6["validation_flags"] or [])
    assert item6["conflicting_field_keys"] == []
    assert item6["needs_review"] is False
    assert item6["quantity_corrected"] == "40"
    assert item6["unit_price_corrected"] == "500.00"
    with app.state.session_factory() as session:
        assert ingest_service.open_line_conflict_keys(session, line_id) == set()
        actions = [
            row.action
            for row in session.scalars(
                select(AuditLog)
                .where(AuditLog.entity == "line_item", AuditLog.entity_id == str(line_id))
                .order_by(AuditLog.id)
            ).all()
        ]
        assert "extraction_line_correction_conflict_resolved" in actions
    assert original_qty != "99" and original_price != "750.00"

