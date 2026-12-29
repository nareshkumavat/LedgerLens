"""Tests for evidence file and page-image routes added in Phase 3."""
from __future__ import annotations

from conftest import make_multipage_pdf, pdf_bytes, upload_and_process, upload_pdf


def test_original_file_served_through_api_without_path_leak(client, settings):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    original = pdf_bytes(1, "po")
    response = client.get(f"/api/documents/{doc_id}/file")
    assert response.status_code == 200
    assert response.content == original
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"] == 'inline; filename="txn_0001_po.pdf"'
    assert response.headers["x-content-type-options"] == "nosniff"
    text = str(response.headers)
    assert str(settings.data_dir) not in text
    assert "uploads" not in text


def test_page_render_png_and_coordinate_headers_for_pdf(client, settings, app):
    doc_id = upload_and_process(client, 1, "po")
    response = client.get(f"/api/documents/{doc_id}/pages/1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")

    page_width = float(response.headers["x-page-width-points"])
    page_height = float(response.headers["x-page-height-points"])
    image_width = int(response.headers["x-image-width-px"])
    image_height = int(response.headers["x-image-height-px"])
    assert response.headers["x-page-number"] == "1"
    assert response.headers["x-page-count"] == "1"
    assert response.headers["x-page-render-scale"] == "2.0"
    assert response.headers["x-content-type-options"] == "nosniff"
    # A4 page in PDF points, rendered at 2x. This is the transform the UI uses.
    assert 590 < page_width < 600
    assert 835 < page_height < 850
    assert abs(image_width - round(page_width * 2)) <= 1
    assert abs(image_height - round(page_height * 2)) <= 1
    assert len(response.content) > 1000

    with app.state.session_factory() as session:
        from app.models import Document

        doc = session.get(Document, doc_id)
        cache = settings.pages_dir / doc.storage_key[: -len(".pdf")] / "page_0001.png"
        assert cache.is_file()
    cached = client.get(f"/api/documents/{doc_id}/pages/1")
    assert cached.status_code == 200
    assert cached.headers["x-content-type-options"] == "nosniff"
    assert cached.headers["x-page-render-scale"] == "2.0"
    # No local path, storage key or server folder appears in headers or body.
    headers_text = str(response.headers)
    assert str(settings.data_dir) not in headers_text
    assert "uploads" not in headers_text


def test_page_boundaries_and_invalid_ids(client):
    doc_id = upload_and_process(client, 1, "invoice")
    assert client.get(f"/api/documents/{doc_id}/pages/0").status_code == 404
    assert client.get(f"/api/documents/{doc_id}/pages/0").json()["error"]["code"] == "page_not_found"
    assert client.get(f"/api/documents/{doc_id}/pages/2").status_code == 404
    assert client.get(f"/api/documents/{doc_id}/pages/2").json()["error"]["code"] == "page_not_found"
    assert client.get("/api/documents/999999/pages/1").status_code == 404
    assert client.get("/api/documents/999999/pages/1").json()["error"]["code"] == "document_not_found"
    assert client.get("/api/documents/999999/file").status_code == 404
    assert client.get("/api/documents/999999/file").json()["error"]["code"] == "document_not_found"


def test_multipage_pdf_pages_use_one_based_numbering(client):
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("two_pages.pdf", make_multipage_pdf(2), "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    doc_id = upload.json()["id"]
    first = client.get(f"/api/documents/{doc_id}/pages/1")
    second = client.get(f"/api/documents/{doc_id}/pages/2")
    assert first.status_code == 200 and second.status_code == 200
    assert first.headers["x-page-number"] == "1"
    assert second.headers["x-page-number"] == "2"
    assert second.headers["x-page-count"] == "2"
    assert client.get(f"/api/documents/{doc_id}/pages/3").status_code == 404


def test_image_document_page_serves_original_image(client, png_bytes, jpeg_bytes):
    png = client.post(
        "/api/documents/upload",
        files={"file": ("scan.png", png_bytes, "image/png")},
    ).json()
    response = client.get(f"/api/documents/{png['id']}/pages/1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == png_bytes
    width = float(response.headers["x-page-width-points"])
    height = float(response.headers["x-page-height-points"])
    assert width == int(response.headers["x-image-width-px"])
    assert height == int(response.headers["x-image-height-px"])
    assert client.get(f"/api/documents/{png['id']}/pages/2").status_code == 404
    assert client.get(f"/api/documents/{png['id']}/file").content == png_bytes

    jpeg = client.post(
        "/api/documents/upload",
        files={"file": ("scan.jpg", jpeg_bytes, "image/jpeg")},
    ).json()
    jresponse = client.get(f"/api/documents/{jpeg['id']}/pages/1")
    assert jresponse.status_code == 200
    assert jresponse.headers["content-type"] == "image/jpeg"
    assert jresponse.content == jpeg_bytes


def test_deleted_document_pages_and_file_are_gone(client, settings, app):
    doc_id = upload_and_process(client, 1, "po")
    assert client.get(f"/api/documents/{doc_id}/pages/1").status_code == 200
    with app.state.session_factory() as session:
        from app.models import Document

        key = session.get(Document, doc_id).storage_key
    assert client.delete(f"/api/documents/{doc_id}?confirm=true").status_code == 204
    assert client.get(f"/api/documents/{doc_id}/pages/1").status_code == 404
    assert client.get(f"/api/documents/{doc_id}/file").status_code == 404
    assert not (settings.pages_dir / key[: -len(".pdf")]).exists()
