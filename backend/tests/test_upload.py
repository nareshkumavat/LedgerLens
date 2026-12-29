"""Tests for upload API, validation metadata, hashing, random storage and listing."""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import select

from app.config import DISCLAIMER, PRIVACY_CLAIM
from app.models import AuditLog, Document, ExtractedField, LineItem
from conftest import pdf_bytes, pdf_path, upload_pdf


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app_name"] == "LedgerLens"
    assert body["database"] == "ok"
    assert body["disclaimer"] == DISCLAIMER
    assert body["privacy_claim"] == PRIVACY_CLAIM


def test_upload_valid_pdf_creates_record_file_and_hash(client, settings, app):
    data = pdf_bytes(1, "po")
    response = upload_pdf(client, 1, "po")
    assert response.status_code == 201
    body = response.json()
    assert body["id"] >= 1
    assert body["document_type"] == "purchase_order"
    assert body["predicted_document_type"] == "purchase_order"
    assert body["doc_type_source"] == "predicted"
    assert body["processing_status"] == "uploaded"
    assert body["extraction_status"] == "not_started"
    assert body["reconciliation_status"] is None
    assert body["media_type"] == "application/pdf"
    assert body["page_count"] == 1
    assert body["size_bytes"] == len(data)
    assert body["file_hash"] == hashlib.sha256(data).hexdigest()
    assert body["original_filename"] == "txn_0001_po.pdf"
    assert body["classification_method"] == "keyword"
    assert "purchase order" in body["classification_evidence"]
    # No storage key, absolute path or temp folder path is exposed.
    assert "storage_key" not in body
    assert "uploads" not in response.text
    assert str(settings.data_dir) not in response.text

    with app.state.session_factory() as session:
        doc = session.get(Document, body["id"])
        assert doc is not None
        assert doc.storage_key != "txn_0001_po.pdf"
        assert re.fullmatch(r"[0-9a-f]{32}\.pdf", doc.storage_key)
        stored = settings.uploads_dir / doc.storage_key
        assert stored.is_file()
        assert stored.read_bytes() == data
        assert stored.parent == settings.uploads_dir
        audit = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "document",
                AuditLog.entity_id == str(doc.id),
                AuditLog.action == "document_uploaded",
            )
        ).one()
        assert audit.actor == "Local user"
        assert audit.after_value["document_type"] == "purchase_order"

    # GET by id and list endpoint return the same document.
    fetched = client.get(f"/api/documents/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]
    listing = client.get("/api/documents")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["total"] == 1
    assert payload["items"][0]["id"] == body["id"]
    assert payload["limit"] == 50
    assert payload["offset"] == 0


def test_upload_valid_png_and_jpeg(client, png_bytes, jpeg_bytes):
    png = client.post(
        "/api/documents/upload",
        files={"file": ("scan.png", png_bytes, "image/png")},
    )
    assert png.status_code == 201
    png_body = png.json()
    assert png_body["media_type"] == "image/png"
    assert png_body["page_count"] is None
    assert png_body["document_type"] == "unknown"
    assert png_body["processing_status"] == "uploaded"
    assert png_body["needs_ocr"] is False

    jpeg = client.post(
        "/api/documents/upload",
        files={"file": ("scan.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert jpeg.status_code == 201
    jpeg_body = jpeg.json()
    assert jpeg_body["media_type"] == "image/jpeg"
    assert jpeg_body["document_type"] == "unknown"

    jpeg_ext = client.post(
        "/api/documents/upload",
        files={"file": ("scan.jpeg", jpeg_bytes, "image/jpeg")},
    )
    assert jpeg_ext.status_code == 201
    assert jpeg_ext.json()["media_type"] == "image/jpeg"


def test_random_internal_filenames_and_sha256(client, settings, app):
    data = pdf_bytes(1, "invoice")
    first = upload_pdf(client, 1, "invoice")
    second = upload_pdf(client, 1, "invoice", filename="another_name.pdf")
    assert first.status_code == 201 and second.status_code == 201
    a, b = first.json(), second.json()
    assert a["id"] != b["id"]
    assert a["file_hash"] == b["file_hash"] == hashlib.sha256(data).hexdigest()
    with app.state.session_factory() as session:
        keys = [session.get(Document, a["id"]).storage_key, session.get(Document, b["id"]).storage_key]
    assert keys[0] != keys[1]
    for key in keys:
        assert re.fullmatch(r"[0-9a-f]{32}\.pdf", key)
        assert (settings.uploads_dir / key).is_file()
        assert key not in data.decode("latin-1")


def test_original_filename_is_not_trusted_for_storage(client, settings, app):
    data = pdf_bytes(1, "grn")
    response = client.post(
        "/api/documents/upload",
        files={"file": ("../../evil name.pdf", data, "application/pdf")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["original_filename"] == "evil name.pdf"
    with app.state.session_factory() as session:
        doc = session.get(Document, body["id"])
        assert re.fullmatch(r"[0-9a-f]{32}\.pdf", doc.storage_key)
        assert (settings.uploads_dir / doc.storage_key).is_file()
    # No file was written outside the upload folder using the supplied name.
    assert not (settings.data_dir.parent / "evil name.pdf").exists()


def test_browser_mime_type_is_ignored(client):
    response = client.post(
        "/api/documents/upload",
        files={"file": ("po.pdf", pdf_bytes(1, "po"), "text/plain")},
    )
    assert response.status_code == 201
    assert response.json()["document_type"] == "purchase_order"


def test_list_pagination_and_missing_document(client):
    for _ in range(3):
        assert upload_pdf(client, 1, "po").status_code == 201
    page = client.get("/api/documents?limit=2&offset=0").json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["limit"] == 2
    page2 = client.get("/api/documents?limit=2&offset=2").json()
    assert len(page2["items"]) == 1
    assert client.get("/api/documents/9999").status_code == 404
    assert client.get("/api/documents/9999").json()["error"]["code"] == "document_not_found"
    assert client.get("/api/documents?limit=0").status_code == 422
    assert client.get("/api/documents?limit=500").status_code == 422


def test_uploaded_document_has_empty_extraction_before_processing(client, app):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    response = client.get(f"/api/documents/{doc_id}/extraction")
    assert response.status_code == 200
    body = response.json()
    assert body["processing_status"] == "uploaded"
    assert body["extraction_status"] == "not_started"
    assert body["fields"] == []
    assert body["line_items"] == []
    with app.state.session_factory() as session:
        assert session.scalars(select(ExtractedField)).all() == []
        assert session.scalars(select(LineItem)).all() == []
