"""Tests for confirmed document deletion, cleanup and deletion audit events."""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    Document,
    ExtractedField,
    ItemMatch,
    Job,
    LineItem,
    ReconciliationRun,
    Transaction,
)
from conftest import upload_pdf


def _process(client, txn_no: int = 1, doc_key: str = "invoice") -> int:
    doc_id = upload_pdf(client, txn_no, doc_key).json()["id"]
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    return doc_id


def test_delete_requires_explicit_confirmation(client, settings, app):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    with app.state.session_factory() as session:
        storage_key = session.get(Document, doc_id).storage_key

    response = client.delete(f"/api/documents/{doc_id}")
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "confirmation_required"
    assert client.get(f"/api/documents/{doc_id}").status_code == 200
    assert (settings.uploads_dir / storage_key).is_file()

    wrong = client.delete(f"/api/documents/{doc_id}?confirm=false")
    assert wrong.status_code == 400
    assert (settings.uploads_dir / storage_key).is_file()


def test_delete_cleans_files_rows_jobs_and_references_with_safe_audit(client, settings, app):
    doc_id = _process(client, 1, "invoice")
    with app.state.session_factory() as session:
        doc = session.get(Document, doc_id)
        storage_key = doc.storage_key
        file_hash = doc.file_hash
        field_ids = [item.id for item in doc.extracted_fields]
        line_ids = [item.id for item in doc.line_items]
        invoice_line_id = line_ids[0]

    # Corrections create audit rows that contain extracted values before deletion.
    correction = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Corrected Supplier Secret"}],
            "line_items": [{"id": invoice_line_id, "description": "Corrected Removed Row"}],
            "reason": "Pre-delete correction",
        },
    )
    assert correction.status_code == 200

    # Derived page image folder for this document.
    pages_dir = settings.pages_dir / Path(storage_key).stem
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / "page_0001.png").write_bytes(b"fake derived page image")

    # A reconciliation run and item match that reference this document's line item.
    with app.state.session_factory() as session:
        transaction = Transaction(status="Incomplete")
        session.add(transaction)
        session.flush()
        run = ReconciliationRun(transaction_id=transaction.id, ruleset_version="v1", status="completed")
        session.add(run)
        session.flush()
        match = ItemMatch(run_id=run.id, invoice_line_id=invoice_line_id, method="sku", status="auto")
        session.add(match)
        session.commit()
        run_id, match_id, transaction_id = run.id, match.id, transaction.id

    response = client.delete(f"/api/documents/{doc_id}?confirm=true&reason=Wrong upload")
    assert response.status_code == 204
    assert response.content == b""

    # API no longer returns the document or its extraction.
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert client.get(f"/api/documents/{doc_id}/extraction").status_code == 404
    assert client.delete(f"/api/documents/{doc_id}?confirm=true").status_code == 404

    # Original file and derived page images are removed.
    assert not (settings.uploads_dir / storage_key).exists()
    assert not pages_dir.exists()

    with app.state.session_factory() as session:
        assert session.get(Document, doc_id) is None
        assert session.scalar(select(func.count()).select_from(ExtractedField)) == 0
        assert session.scalar(select(func.count()).select_from(LineItem)) == 0
        assert session.scalar(select(func.count()).select_from(Job)) == 0

        # Referential integrity: the run and match survive, but the line reference is cleared.
        assert session.get(ReconciliationRun, run_id) is not None
        match = session.get(ItemMatch, match_id)
        assert match is not None
        assert match.invoice_line_id is None
        assert session.get(Transaction, transaction_id) is not None

        # Earlier document/field/line audit rows that could hold extracted content are gone.
        assert session.scalars(
            select(AuditLog).where(AuditLog.action == "extracted_field_corrected")
        ).all() == []
        assert session.scalars(
            select(AuditLog).where(AuditLog.action == "line_item_corrected")
        ).all() == []
        assert session.scalars(
            select(AuditLog).where(AuditLog.action == "document_uploaded")
        ).all() == []
        assert session.scalars(
            select(AuditLog).where(AuditLog.action == "extraction_completed")
        ).all() == []

        deletion_events = session.scalars(
            select(AuditLog).where(AuditLog.action == "document_deleted")
        ).all()
        assert len(deletion_events) == 1
        event = deletion_events[0]
        assert event.entity == "document"
        assert event.entity_id == str(doc_id)
        assert event.actor == "Local user"
        assert event.reason == "Wrong upload"
        assert event.after_value is None
        assert event.before_value == {
            "document_type": "supplier_tax_invoice",
            "media_type": "application/pdf",
            "size_bytes": event.before_value["size_bytes"],
            "page_count": 1,
            "extracted_fields_removed": 14,
            "line_items_removed": 4,
        }
        assert event.before_value["size_bytes"] > 0

        # The deletion audit event never contains extracted invoice content.
        audit_text = json.dumps(event.before_value) + json.dumps(event.after_value) + (event.reason or "")
        for secret in (
            "CDH/2026-27/001",
            "Cauvery Demo Hardware Distributors",
            "Kaveri Synthetic Fabricators",
            "Lubricant Grease Cartridge",
            "Corrected Supplier Secret",
            "Corrected Removed Row",
            "43,317.80",
            "33AAHFC3456P1Z5",
            file_hash,
            storage_key,
        ):
            assert secret not in audit_text
        assert "raw_text" not in audit_text
        # No absolute path is stored in the deletion event either.
        assert str(settings.data_dir) not in audit_text


def test_delete_handles_missing_file_gracefully_and_leaves_other_documents(client, settings, app):
    keep_id = upload_pdf(client, 1, "po").json()["id"]
    gone_id = upload_pdf(client, 2, "po").json()["id"]
    with app.state.session_factory() as session:
        keep_key = session.get(Document, keep_id).storage_key
        gone_key = session.get(Document, gone_id).storage_key
    (settings.uploads_dir / gone_key).unlink()

    response = client.delete(f"/api/documents/{gone_id}?confirm=true")
    assert response.status_code == 204
    assert client.get(f"/api/documents/{gone_id}").status_code == 404
    assert client.get(f"/api/documents/{keep_id}").status_code == 200
    assert (settings.uploads_dir / keep_key).is_file()
    with app.state.session_factory() as session:
        assert session.get(Document, keep_id) is not None
        events = session.scalars(
            select(AuditLog).where(AuditLog.action == "document_deleted")
        ).all()
        assert len(events) == 1
        assert events[0].entity_id == str(gone_id)


def test_delete_unknown_document_returns_404(client):
    response = client.delete("/api/documents/999999?confirm=true")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "document_not_found"
