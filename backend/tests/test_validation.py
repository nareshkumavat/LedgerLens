"""Tests for upload validation: extension, signature, corruption and limits."""
from __future__ import annotations

from conftest import make_multipage_pdf, pdf_bytes

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _upload_raw(client, filename, data, content_type="application/octet-stream"):
    return client.post(
        "/api/documents/upload",
        files={"file": (filename, data, content_type)},
    )


def _assert_safe_error(response, status_code, code, tmp_path):
    assert response.status_code == status_code
    body = response.json()
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    text = response.text
    assert "Traceback" not in text
    assert "File \"" not in text
    if tmp_path is not None:
        assert str(tmp_path) not in text
        assert "uploads" not in text.replace("uploaded", "")


def test_invalid_extension_rejected(client, tmp_path):
    response = _upload_raw(client, "notes.txt", b"plain text file", "text/plain")
    _assert_safe_error(response, 400, "unsupported_file_type", tmp_path)
    assert client.get("/api/documents").json()["total"] == 0


def test_spoofed_extension_rejected(client, png_bytes, tmp_path):
    spoofed_pdf = _upload_raw(client, "invoice.pdf", png_bytes, "application/pdf")
    _assert_safe_error(spoofed_pdf, 400, "extension_mismatch", tmp_path)
    spoofed_png = _upload_raw(client, "scan.png", pdf_bytes(1, "po"), "image/png")
    _assert_safe_error(spoofed_png, 400, "extension_mismatch", tmp_path)
    jpg_as_jpeg = _upload_raw(client, "scan.jpeg", png_bytes, "image/jpeg")
    _assert_safe_error(jpg_as_jpeg, 400, "extension_mismatch", tmp_path)


def test_invalid_signature_rejected(client, tmp_path):
    response = _upload_raw(client, "fake.pdf", b"this is not a pdf at all", "application/pdf")
    _assert_safe_error(response, 400, "invalid_file_signature", tmp_path)


def test_corrupted_pdf_rejected(client, tmp_path):
    response = _upload_raw(client, "broken.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\n", "application/pdf")
    _assert_safe_error(response, 400, "corrupted_pdf", tmp_path)


def test_empty_file_rejected(client, tmp_path):
    response = _upload_raw(client, "empty.pdf", b"", "application/pdf")
    _assert_safe_error(response, 400, "empty_file", tmp_path)


def test_corrupted_png_and_jpeg_rejected(client, tmp_path):
    bad_png = PNG_SIGNATURE + b"not really a png"
    _assert_safe_error(_upload_raw(client, "bad.png", bad_png, "image/png"), 400, "corrupted_image", tmp_path)
    # PNG signature and IHDR but no IEND chunk.
    truncated = PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x10\x00\x00\x00\x10" + b"\x08\x02\x00\x00\x00"
    _assert_safe_error(_upload_raw(client, "cut.png", truncated, "image/png"), 400, "corrupted_image", tmp_path)
    bad_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"garbage"
    _assert_safe_error(_upload_raw(client, "bad.jpg", bad_jpeg, "image/jpeg"), 400, "corrupted_image", tmp_path)


def test_oversized_file_rejected(client_factory, tmp_path):
    client, settings, _ = client_factory(max_upload_bytes=512)
    data = pdf_bytes(1, "po")
    assert len(data) > 512
    response = _upload_raw(client, "po.pdf", data, "application/pdf")
    _assert_safe_error(response, 413, "file_too_large", tmp_path)
    assert client.get("/api/documents").json()["total"] == 0


def test_excessive_pdf_page_count_rejected(client_factory, tmp_path):
    client, settings, _ = client_factory(max_pdf_pages=2)
    data = make_multipage_pdf(3)
    response = _upload_raw(client, "long.pdf", data, "application/pdf")
    _assert_safe_error(response, 400, "too_many_pages", tmp_path)
    assert "3" in response.json()["error"]["message"]
    # A PDF at the limit is accepted.
    ok = _upload_raw(client, "two.pdf", make_multipage_pdf(2), "application/pdf")
    assert ok.status_code == 201
    assert ok.json()["page_count"] == 2


def test_filename_only_extension_is_not_trusted(client, tmp_path):
    # A file called .jpg that is actually a PDF must be rejected.
    response = _upload_raw(client, "po.jpg", pdf_bytes(1, "po"), "image/jpeg")
    _assert_safe_error(response, 400, "extension_mismatch", tmp_path)


def test_missing_filename_rejected(client, tmp_path):
    response = _upload_raw(client, "", b"hello", "application/pdf")
    # The multipart layer rejects an empty filename before the route runs.
    assert response.status_code in (400, 422)
    assert "Traceback" not in response.text
    assert "File \"" not in response.text
    assert str(tmp_path) not in response.text
