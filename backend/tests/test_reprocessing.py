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
