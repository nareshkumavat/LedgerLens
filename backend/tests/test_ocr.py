"""Tests for isolated offline RapidOCR integration (Phase 3.2)."""
from __future__ import annotations

import io
import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from PIL import Image

from app.config import Settings
from app.services.extract import ocr as ocr_service
from app.services.extract.native_pdf import PageText, Word
from app.services.extract.ocr import (
    OcrError,
    OcrItem,
    OcrPageResult,
    OcrRunResult,
    OcrUnavailableError,
    is_ocr_available,
    run_ocr_on_images,
)
from conftest import load_gt, pdf_path, upload_pdf

OCR_INSTALLED = is_ocr_available(Settings())


def _render_pdf_page_image(src_pdf: Path, *, page_index: int = 0, dpi: int = 150, rotate: float = 0.0, fmt: str = "JPEG") -> bytes:
    src = pymupdf.open(str(src_pdf))
    try:
        pix = src[page_index].get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if rotate:
            img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
        buf = io.BytesIO()
        save_kwargs = {"quality": 80} if fmt == "JPEG" else {}
        img.save(buf, format=fmt, **save_kwargs)
        return buf.getvalue()
    finally:
        src.close()


def _pdf_to_scanned_pdf(src_pdf: Path, *, dpi: int = 150, rotate: float = 0.0, pages: list[int] | None = None) -> bytes:
    src = pymupdf.open(str(src_pdf))
    out = pymupdf.open()
    try:
        indices = pages if pages is not None else list(range(src.page_count))
        for i in indices:
            page = src[i]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            if rotate:
                img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            new_page = out.new_page(width=page.rect.width, height=page.rect.height)
            new_page.insert_image(new_page.rect, stream=buf.getvalue())
        return out.tobytes()
    finally:
        src.close()
        out.close()


def _make_mixed_pdf(native_pdf: Path, scanned_pdf: Path) -> bytes:
    """Page 1 has selectable native text; page 2 is a scanned image only."""
    src_native = pymupdf.open(str(native_pdf))
    src_scan = pymupdf.open(str(scanned_pdf))
    out = pymupdf.open()
    try:
        out.insert_pdf(src_native, from_page=0, to_page=0)
        page = src_scan[0]
        pix = page.get_pixmap(dpi=150, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        p2 = out.new_page(width=page.rect.width, height=page.rect.height)
        p2.insert_image(p2.rect, stream=buf.getvalue())
        return out.tobytes()
    finally:
        src_native.close()
        src_scan.close()
        out.close()


def _ocr_temp_dirs() -> set[str]:
    root = Path(tempfile.gettempdir())
    return {p.name for p in root.glob("ledgerlens_ocr_*")}


# --- 1. Native PDF never invokes OCR -----------------------------------------


def test_selectable_pdf_uses_native_path_without_calling_ocr(client):
    with patch("app.services.ingest.run_ocr_for_pdf_pages") as mock_ocr:
        doc_id = upload_pdf(client, 1, "invoice").json()["id"]
        resp = client.post(f"/api/documents/{doc_id}/process")
        assert resp.status_code == 202
        job = client.get(f"/api/jobs/{resp.json()['id']}").json()
        assert job["state"] == "completed"
        mock_ocr.assert_not_called()

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert ext["extraction_method"] == "native"
    assert ext["extractor_version"] == "native-pdf-v1"
    assert ext["needs_ocr"] is False
    assert all(f["method"] == "native" and f["confidence"] is None for f in ext["fields"])
    assert all(row["method"] == "native" and row["confidence"] is None for row in ext["line_items"])


# --- 2. Config validation & engine availability ------------------------------


def test_ocr_config_env_validation(monkeypatch):
    monkeypatch.setenv("LEDGERLENS_OCR_ENABLED", "false")
    monkeypatch.setenv("LEDGERLENS_OCR_DPI", "200")
    monkeypatch.setenv("LEDGERLENS_OCR_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("LEDGERLENS_OCR_LOW_CONFIDENCE_THRESHOLD", "0.8")
    cfg = Settings.from_env()
    assert cfg.ocr_enabled is False
    assert cfg.ocr_dpi == 200
    assert cfg.ocr_timeout_seconds == 60
    assert cfg.ocr_low_confidence_threshold == 0.8

    monkeypatch.setenv("LEDGERLENS_OCR_DPI", "9999")
    with pytest.raises(ValueError, match="LEDGERLENS_OCR_DPI"):
        Settings.from_env()


def test_missing_ocr_environment_returns_requires_ocr_cleanly(client_factory, blank_pdf_bytes, tmp_path):
    missing_py = tmp_path / "does_not_exist" / "python.exe"
    client, _settings, _app = client_factory(ocr_enabled=True, ocr_python=missing_py)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("scan.pdf", blank_pdf_bytes, "application/pdf")},
    ).json()["id"]
    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 202
    job = client.get(f"/api/jobs/{proc.json()['id']}").json()
    assert job["state"] == "failed"
    assert "does_not_exist" not in job["last_error"]
    assert "Traceback" not in job["last_error"]

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "failed"
    assert doc["extraction_status"] == "requires_ocr"
    assert doc["needs_ocr"] is True
    assert "does_not_exist" not in (doc["error_message"] or "")


# --- 3. Failure, timeout, empty OCR, low-confidence, unmapped, and cleanup ---


def test_ocr_timeout_fails_honestly_and_cleans_temp_dir(client_factory, blank_pdf_bytes):
    before_dirs = _ocr_temp_dirs()
    client, _settings, _app = client_factory(ocr_enabled=True)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("scan.pdf", blank_pdf_bytes, "application/pdf")},
    ).json()["id"]

    with patch("app.services.extract.ocr.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["ocr"], timeout=5)):
        proc = client.post(f"/api/documents/{doc_id}/process")
        assert proc.status_code == 202
        job = client.get(f"/api/jobs/{proc.json()['id']}").json()
        assert job["state"] == "failed"
        assert "timed out" in job["last_error"].lower()

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "failed"
    assert doc["extraction_status"] == "failed"
    assert doc["needs_ocr"] is True
    assert _ocr_temp_dirs() == before_dirs


def test_ocr_worker_crash_and_bad_json_fail_without_leaking_paths(client_factory, blank_pdf_bytes, settings):
    client, app_settings, _app = client_factory(ocr_enabled=True)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("scan.pdf", blank_pdf_bytes, "application/pdf")},
    ).json()["id"]

    with patch(
        "app.services.ingest.run_ocr_for_pdf_pages",
        side_effect=OcrError("Offline OCR stopped unexpectedly before producing results.", code="ocr_crashed"),
    ):
        proc = client.post(f"/api/documents/{doc_id}/process")
        assert proc.status_code == 202
        job = client.get(f"/api/jobs/{proc.json()['id']}").json()
        assert job["state"] == "failed"
        assert "stopped unexpectedly" in job["last_error"]
        assert str(app_settings.data_dir) not in job["last_error"]

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["extraction_status"] == "failed"
    assert doc["processing_status"] == "failed"
    assert doc["needs_ocr"] is True


def test_ocr_empty_result_fails_instead_of_empty_success(client_factory, blank_pdf_bytes):
    client, _settings, _app = client_factory(ocr_enabled=True)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("blank_scan.pdf", blank_pdf_bytes, "application/pdf")},
    ).json()["id"]
    empty_page = PageText(number=1, width=595.0, height=842.0, text="", words=[], method="ocr")
    empty_res = OcrRunResult(engine="rapidocr", version="1.4.4", pages=[])
    with patch("app.services.ingest.run_ocr_for_pdf_pages", return_value=({1: empty_page}, empty_res)):
        proc = client.post(f"/api/documents/{doc_id}/process")
        assert proc.status_code == 202
        job = client.get(f"/api/jobs/{proc.json()['id']}").json()
        assert job["state"] == "failed"
        assert "No readable text" in job["last_error"]

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["extraction_status"] == "failed"
    assert doc["needs_ocr"] is True


def test_ocr_low_confidence_and_unmapped_flags_and_retry(client_factory, png_bytes):
    client, _settings, _app = client_factory(ocr_enabled=True, ocr_low_confidence_threshold=0.85)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("low_conf.png", png_bytes, "image/png")},
    ).json()["id"]

    # First attempt fails transiently; retry must succeed cleanly.
    with patch(
        "app.services.ingest.run_ocr_for_image",
        side_effect=OcrError("Offline OCR failed while reading a page.", code="ocr_processing_failed"),
    ):
        p1 = client.post(f"/api/documents/{doc_id}/process")
        assert p1.status_code == 202
        assert client.get(f"/api/jobs/{p1.json()['id']}").json()["state"] == "failed"

    low_page = PageText(
        number=1,
        width=595.0,
        height=842.0,
        text="TAX INVOICE\nInvoice No.: INV-LOW-1\nInvoice Date: 12-11-2026\nTotal (INR) 100.00",
        words=[
            Word(40, 40, 140, 60, "TAX INVOICE", 0, 0, 0, confidence=0.95),
            Word(40, 80, 220, 95, "Invoice No.: INV-LOW-1", 1, 0, 0, confidence=0.62),
            Word(40, 100, 220, 115, "Invoice Date: 12-11-2026", 2, 0, 0, confidence=0.96),
            Word(40, 200, 140, 215, "Total (INR)", 3, 0, 0, confidence=0.94),
            Word(200, 200, 260, 215, "100.00", 3, 1, 0, confidence=0.71),
        ],
        method="ocr",
        coord_scale_x=2.0,
        coord_scale_y=2.0,
        has_unmapped_ocr=True,
    )
    ok_res = OcrRunResult(engine="rapidocr", version="1.4.4", pages=[])
    with patch("app.services.ingest.run_ocr_for_image", return_value=(low_page, ok_res)):
        p2 = client.post(f"/api/documents/{doc_id}/process")
        assert p2.status_code == 202
        assert client.get(f"/api/jobs/{p2.json()['id']}").json()["state"] == "completed"

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert ext["extraction_status"] == "extracted"
    assert ext["extraction_method"] == "ocr"
    assert ext["needs_ocr"] is False
    assert "ocr_low_confidence" in (ext["extraction_warnings"] or [])
    assert "ocr_evidence_unmapped" in (ext["extraction_warnings"] or [])

    by_name = {f["field_name"]: f for f in ext["fields"]}
    inv_no = by_name["document_number"]
    assert inv_no["method"] == "ocr"
    assert inv_no["confidence"] == 0.62
    assert "low_ocr_confidence" in (inv_no["validation_flags"] or [])
    assert inv_no["needs_review"] is True
    # Bbox scaled by coord_scale (2.0) back to image pixels.
    assert inv_no["bbox"] == [80.0, 160.0, 440.0, 190.0]

    inv_date = by_name["document_date"]
    assert inv_date["confidence"] == 0.96
    assert "low_ocr_confidence" not in (inv_date["validation_flags"] or [])


def test_mixed_pdf_preserves_native_page_and_ocrs_only_scanned_page(client_factory):
    client, _settings, _app = client_factory(ocr_enabled=True)
    mixed_bytes = _make_mixed_pdf(pdf_path(1, "invoice"), pdf_path(1, "invoice"))
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("mixed.pdf", mixed_bytes, "application/pdf")},
    ).json()["id"]

    page2_ocr = PageText(
        number=2,
        width=595.0,
        height=842.0,
        text="Additional scanned continuation notes with readable text.",
        words=[Word(40, 40, 300, 60, "Additional scanned notes", 0, 0, 0, confidence=0.91)],
        method="ocr",
    )
    ocr_res = OcrRunResult(engine="rapidocr", version="1.4.4", pages=[])

    with patch("app.services.ingest.run_ocr_for_pdf_pages", return_value=({2: page2_ocr}, ocr_res)) as mock_ocr:
        proc = client.post(f"/api/documents/{doc_id}/process")
        assert proc.status_code == 202
        job = client.get(f"/api/jobs/{proc.json()['id']}").json()
        assert job["state"] == "completed"
        # Only page 2 needed OCR; page 1 stayed native.
        mock_ocr.assert_called_once()
        assert list(mock_ocr.call_args.args[1]) == [2]

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["extraction_method"] == "mixed"
    assert doc["extractor_version"] == "native-pdf-v1+rapidocr-1.4.4"
    assert doc["page_count"] == 2

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert ext["extraction_method"] == "mixed"
    assert all(f["page"] == 1 and f["method"] == "native" and f["confidence"] is None for f in ext["fields"])


def test_reprocessing_ocr_doc_preserves_user_corrections(client_factory, png_bytes):
    client, _settings, _app = client_factory(ocr_enabled=True)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("corr.png", png_bytes, "image/png")},
    ).json()["id"]

    page_v1 = PageText(
        number=1,
        width=595.0,
        height=842.0,
        text="TAX INVOICE\nInvoice No.: INV-100\nInvoice Date: 12-11-2026",
        words=[
            Word(40, 40, 140, 60, "TAX INVOICE", 0, 0, 0, confidence=0.95),
            Word(40, 80, 200, 95, "Invoice No.: INV-100", 1, 0, 0, confidence=0.88),
            Word(40, 100, 220, 115, "Invoice Date: 12-11-2026", 2, 0, 0, confidence=0.97),
        ],
        method="ocr",
    )
    page_v2 = PageText(
        number=1,
        width=595.0,
        height=842.0,
        text="TAX INVOICE\nInvoice No.: INV-101\nInvoice Date: 12-11-2026",
        words=[
            Word(40, 40, 140, 60, "TAX INVOICE", 0, 0, 0, confidence=0.95),
            Word(40, 80, 200, 95, "Invoice No.: INV-101", 1, 0, 0, confidence=0.93),
            Word(40, 100, 220, 115, "Invoice Date: 12-11-2026", 2, 0, 0, confidence=0.97),
        ],
        method="ocr",
    )
    ok_res = OcrRunResult(engine="rapidocr", version="1.4.4", pages=[])

    with patch("app.services.ingest.run_ocr_for_image", return_value=(page_v1, ok_res)):
        p1 = client.post(f"/api/documents/{doc_id}/process")
        assert client.get(f"/api/jobs/{p1.json()['id']}").json()["state"] == "completed"

    patch_resp = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"fields": [{"field_name": "document_number", "corrected_value": "INV-999"}], "reason": "Manual fix"},
    )
    assert patch_resp.status_code == 200

    with patch("app.services.ingest.run_ocr_for_image", return_value=(page_v2, ok_res)):
        p2 = client.post(f"/api/documents/{doc_id}/process")
        assert client.get(f"/api/jobs/{p2.json()['id']}").json()["state"] == "completed"

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    doc_no = next(f for f in ext["fields"] if f["field_name"] == "document_number")
    assert doc_no["corrected_value"] == "INV-999"
    assert doc_no["raw_value"] == "INV-101"
    assert "correction_conflict" in (doc_no["validation_flags"] or [])
    assert doc_no["needs_review"] is True


def test_max_pdf_page_limit_rejected_before_ocr(client_factory):
    client, _settings, _app = client_factory(ocr_enabled=True, max_pdf_pages=2)
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    data = doc.tobytes()
    doc.close()

    with patch("app.services.ingest.run_ocr_for_pdf_pages") as mock_ocr:
        resp = client.post(
            "/api/documents/upload",
            files={"file": ("too_many.pdf", data, "application/pdf")},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "too_many_pages"
        mock_ocr.assert_not_called()


def test_run_ocr_on_images_cleans_up_temp_dir_on_invalid_output(tmp_path):
    before_dirs = _ocr_temp_dirs()
    img = tmp_path / "dummy.png"
    img.write_bytes(b"not-used")
    settings = Settings(ocr_enabled=True)
    with patch("app.services.extract.ocr.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom")
        with pytest.raises(OcrError):
            run_ocr_on_images([(1, img)], settings)
    assert _ocr_temp_dirs() == before_dirs


# --- 4. Real RapidOCR end-to-end integration tests ---------------------------


@pytest.mark.skipif(not OCR_INSTALLED, reason="Optional .venv-ocr environment is not installed.")
def test_real_ocr_scanned_skewed_invoice_pdf_extracts_exact_fields_and_lines(client):
    before_dirs = _ocr_temp_dirs()
    scanned = _pdf_to_scanned_pdf(pdf_path(1, "invoice"), dpi=150, rotate=0.6)
    gt = load_gt(1)
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("scanned_inv.pdf", scanned, "application/pdf")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 202
    job = client.get(f"/api/jobs/{proc.json()['id']}").json()
    assert job["state"] == "completed", job

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["extraction_method"] == "ocr"
    assert doc["extractor_version"].startswith("rapidocr-")
    assert doc["needs_ocr"] is False
    assert doc["document_type"] == "supplier_tax_invoice"

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    fields = {f["field_name"]: f for f in ext["fields"]}
    assert fields["document_number"]["normalised_value"] == gt["expected_header_fields"]["invoice"]["document_number"]
    assert fields["supplier_gstin"]["normalised_value"] == gt["expected_header_fields"]["invoice"]["supplier_gstin"]
    assert fields["stated_total"]["normalised_value"] == gt["expected_documents"]["invoice"]["stated_total"]
    assert all(f["method"] == "ocr" and f["confidence"] is not None for f in ext["fields"])

    # No fake header row 0 leaked in despite 0.6 degree scan skew.
    assert len(ext["line_items"]) == len(gt["expected_line_items"]["invoice"])
    expected_skus = {item["sku"] for item in gt["expected_line_items"]["invoice"]}
    actual_skus = {row["sku_norm"] for row in ext["line_items"]}
    assert actual_skus == expected_skus
    assert all(row["page"] == 1 and row["method"] == "ocr" and row["confidence"] is not None for row in ext["line_items"])

    # Verify PDF-point bbox fits inside EvidenceViewer page metadata.
    page_resp = client.get(f"/api/documents/{doc_id}/pages/1")
    assert page_resp.status_code == 200
    page_w = float(page_resp.headers["X-Page-Width-Points"])
    page_h = float(page_resp.headers["X-Page-Height-Points"])
    x0, y0, x1, y1 = fields["document_number"]["bbox"]
    assert 0 <= x0 < x1 <= page_w
    assert 0 <= y0 < y1 <= page_h
    assert _ocr_temp_dirs() == before_dirs


@pytest.mark.skipif(not OCR_INSTALLED, reason="Optional .venv-ocr environment is not installed.")
def test_real_ocr_jpeg_po_maps_bboxes_to_image_pixels(client):
    jpeg_bytes = _render_pdf_page_image(pdf_path(2, "po"), dpi=150, rotate=0.6, fmt="JPEG")
    gt = load_gt(2)
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("po_photo.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 202
    job = client.get(f"/api/jobs/{proc.json()['id']}").json()
    assert job["state"] == "completed", job

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert ext["document_type"] == "purchase_order"
    assert ext["extraction_method"] == "ocr"
    fields = {f["field_name"]: f for f in ext["fields"]}
    assert fields["document_number"]["normalised_value"] == gt["expected_header_fields"]["po"]["document_number"]
    assert len(ext["line_items"]) == len(gt["expected_line_items"]["po"])

    # EvidenceViewer returns pixel dimensions for images; OCR bboxes must be in image pixels.
    page_resp = client.get(f"/api/documents/{doc_id}/pages/1")
    assert page_resp.status_code == 200
    page_w = float(page_resp.headers["X-Page-Width-Points"])
    page_h = float(page_resp.headers["X-Page-Height-Points"])
    assert page_w > 1000
    x0, y0, x1, y1 = fields["document_number"]["bbox"]
    assert 0 <= x0 < x1 <= page_w
    assert 0 <= y0 < y1 <= page_h


@pytest.mark.skipif(not OCR_INSTALLED, reason="Optional .venv-ocr environment is not installed.")
def test_real_ocr_multipage_scanned_pdf_preserves_page_numbers(client):
    src = pymupdf.open(str(pdf_path(1, "invoice")))
    out = pymupdf.open()
    try:
        for page_idx in (0, 0):
            page = src[page_idx]
            pix = page.get_pixmap(dpi=150, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            np = out.new_page(width=page.rect.width, height=page.rect.height)
            np.insert_image(np.rect, stream=buf.getvalue())
        multipage_bytes = out.tobytes()
    finally:
        src.close()
        out.close()

    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("two_page_scan.pdf", multipage_bytes, "application/pdf")},
    ).json()["id"]
    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 202
    assert client.get(f"/api/jobs/{proc.json()['id']}").json()["state"] == "completed"

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert ext["extraction_method"] == "ocr"
    pages_seen = {row["page"] for row in ext["line_items"]}
    assert pages_seen == {1, 2}
    assert [row["row_index"] for row in ext["line_items"]] == list(range(8))
