"""Phase 1E security, privacy, input-validation and data-lifecycle regression tests."""
from __future__ import annotations

import struct
import zlib
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import (
    AuditLog,
    Document,
    ExtractedField,
    Finding,
    Job,
    LineItem,
    ReconciliationRun,
)
from app.services.evidence import page_cache_path, render_pdf_page
from app.services.report import report_path
from app.services.storage import Storage, atomic_write_bytes
from app.utils.money import parse_decimal
from conftest import upload_and_process


def _minimal_png_with_ihdr(width: int, height: int) -> bytes:
    """Build a syntactically valid PNG header + empty IDAT + IEND for cap testing."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


def _minimal_jpeg_with_sof0(width: int, height: int) -> bytes:
    """Build a minimal JPEG stream with an SOF0 frame header for cap testing."""
    sof0_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    return b"\xff\xd8" + sof0 + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\xff\xd9"


def _oversized_pdf_bytes(width_pt: float, height_pt: float) -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=width_pt, height=height_pt)
    data = doc.tobytes()
    doc.close()
    return data


_BAD_STORAGE_KEYS = [
    "",
    ".",
    "..",
    "../secret.pdf",
    "..\\secret.pdf",
    "/etc/passwd",
    "C:\\Windows\\System32\\cmd.exe",
    "%2e%2e%2fsecret.pdf",
    "a" * 32 + ".pdf\n",
    "a" * 32 + ".pdf\x00.png",
    "a" * 32 + ".exe",
    "not-a-hex-key.pdf",
    "a" * 31 + ".pdf",
    "A" * 32 + ".pdf",
    "a" * 32 + ".jpeg",
]


@pytest.mark.parametrize("bad_key", _BAD_STORAGE_KEYS)
def test_storage_key_rejects_traversal_and_malformed_keys(settings: Settings, bad_key: str) -> None:
    storage = Storage(settings)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.pages_dir.mkdir(parents=True, exist_ok=True)
    sentinel_upload = settings.uploads_dir / "keep.txt"
    sentinel_page = settings.pages_dir / "keep.png"
    sentinel_upload.write_text("keep", encoding="utf-8")
    sentinel_page.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError):
        storage.path_for(bad_key)
    with pytest.raises(ValueError):
        storage.pages_dir_for(bad_key)
    with pytest.raises(ValueError):
        page_cache_path(settings, bad_key, 1)

    assert storage.exists(bad_key) is False
    assert storage.delete(bad_key) is False
    storage.delete_derived_pages(bad_key)

    assert sentinel_upload.is_file()
    assert sentinel_page.is_file()
    assert settings.data_dir.is_dir()
    assert settings.pages_dir.is_dir()


def test_page_cache_path_rejects_invalid_page_numbers(settings: Settings) -> None:
    valid_key = "0" * 32 + ".pdf"
    for bad_page in (0, -1, -99):
        with pytest.raises(ValueError):
            page_cache_path(settings, valid_key, bad_page)
    valid = page_cache_path(settings, valid_key, 1)
    assert valid.is_relative_to(settings.pages_dir.resolve())


def test_host_header_validation_allows_loopback_and_blocks_rebinding(client: TestClient) -> None:
    for good_host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000", "testserver"):
        res = client.get("/api/health", headers={"Host": good_host})
        assert res.status_code == 200, good_host

    bad = client.get(
        "/api/health",
        headers={"Host": "evil.example:8000", "X-Forwarded-Host": "127.0.0.1:8000"},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_host"


def test_origin_csrf_guard_on_state_changing_requests(client: TestClient) -> None:
    blocked_origins = (
        "https://evil.example",
        "http://attacker.local:5173",
        "null",
        "javascript:alert(1)",
    )
    for origin in blocked_origins:
        res = client.post("/api/transactions", json={}, headers={"Origin": origin})
        assert res.status_code == 403, origin
        assert res.json()["error"]["code"] == "untrusted_origin"

    for allowed_origin in ("http://127.0.0.1:5173", "http://localhost:5173", "http://[::1]:5173"):
        res = client.post("/api/transactions", json={}, headers={"Origin": allowed_origin})
        assert res.status_code == 201, (allowed_origin, res.text)


def test_security_headers_and_generic_500_handler(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "sec_data", frontend_dist=tmp_path / "no_fe")
    app = create_app(settings)

    @app.get("/api/_test_boom")
    def _boom():
        raise RuntimeError(f"secret internal path {tmp_path / 'secret.db'}")

    with TestClient(app, raise_server_exceptions=False) as tc:
        ok = tc.get("/api/health")
        assert ok.status_code == 200
        assert ok.headers["x-content-type-options"] == "nosniff"
        assert ok.headers["referrer-policy"] == "no-referrer"

        boom = tc.get("/api/_test_boom")
        assert boom.status_code == 500
        assert boom.json() == {
            "error": {
                "code": "internal_error",
                "message": "An unexpected internal error occurred.",
            }
        }
        assert str(tmp_path) not in boom.text
        assert "Traceback" not in boom.text
        assert "RuntimeError" not in boom.text
    app.state.engine.dispose()


def test_security_headers_on_file_page_and_report(client: TestClient) -> None:
    po_id = upload_and_process(client, 1, "po")
    grn_id = upload_and_process(client, 1, "grn")
    inv_id = upload_and_process(client, 1, "invoice")
    tx = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    )
    assert tx.status_code == 201
    run = client.post(f"/api/transactions/{tx.json()['id']}/reconcile")
    assert run.status_code == 200
    run_id = run.json()["run_id"]

    file_res = client.get(f"/api/documents/{po_id}/file")
    page_res = client.get(f"/api/documents/{po_id}/pages/1")
    report_res = client.get(f"/api/reports/{run_id}")

    for res in (file_res, page_res, report_res):
        assert res.status_code == 200
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["referrer-policy"] == "no-referrer"
        assert res.headers["cache-control"] == "private, no-store"


def test_upload_and_render_resource_caps(client: TestClient, settings: Settings) -> None:
    png_bomb = _minimal_png_with_ihdr(10_000, 10_000)  # 100 MP > 40 MP default cap
    res_png = client.post("/api/documents/upload", files={"file": ("bomb.png", png_bomb, "image/png")})
    assert res_png.status_code == 400
    assert res_png.json()["error"]["code"] == "image_too_large"

    jpg_bomb = _minimal_jpeg_with_sof0(10_000, 10_000)  # 100 MP > 40 MP default cap
    res_jpg = client.post("/api/documents/upload", files={"file": ("bomb.jpg", jpg_bomb, "image/jpeg")})
    assert res_jpg.status_code == 400
    assert res_jpg.json()["error"]["code"] == "image_too_large"

    big_pdf = _oversized_pdf_bytes(settings.max_pdf_page_points + 100, 800)
    res_pdf = client.post("/api/documents/upload", files={"file": ("huge.pdf", big_pdf, "application/pdf")})
    assert res_pdf.status_code == 400
    assert res_pdf.json()["error"]["code"] == "pdf_page_too_large"

    # Direct renderer enforcement as defence in depth.
    with pytest.raises(Exception) as exc_info:
        render_pdf_page(
            big_pdf,
            1,
            max_pixels=settings.max_image_pixels,
            max_page_points=settings.max_pdf_page_points,
        )
    assert getattr(exc_info.value, "code", None) == "pdf_page_too_large"

    # Pixel cap triggered even if side lengths are below max_page_points (2400 * 2 = 4800 -> 23M px < 40M; use tight cap).
    medium_pdf = _oversized_pdf_bytes(1000, 1000)
    with pytest.raises(Exception) as px_exc:
        render_pdf_page(medium_pdf, 1, max_pixels=100_000, max_page_points=2500.0)
    assert getattr(px_exc.value, "code", None) == "image_too_large"


@pytest.mark.parametrize("bad_value", ["NaN", "Infinity", "-Infinity", "sNaN", "1e999", "1e-999"])
def test_parse_decimal_and_extraction_patch_reject_non_finite_and_extremes(
    client: TestClient, bad_value: str
) -> None:
    with pytest.raises(ValueError):
        parse_decimal(bad_value, "amount")
    assert parse_decimal("1250.50", "amount") == Decimal("1250.50")

    po_id = upload_and_process(client, 1, "po")
    ext = client.get(f"/api/documents/{po_id}/extraction").json()
    line_id = ext["line_items"][0]["id"]
    res = client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"line_items": [{"id": line_id, "unit_price": bad_value}]},
    )
    assert res.status_code == 422, (bad_value, res.text)


def test_request_schemas_forbid_extra_fields_and_bound_line_strings(client: TestClient) -> None:
    po_id = upload_and_process(client, 1, "po")
    ext = client.get(f"/api/documents/{po_id}/extraction").json()
    line_id = ext["line_items"][0]["id"]

    # DocumentTypePatch
    assert client.patch(
        f"/api/documents/{po_id}",
        json={"document_type": "purchase_order", "unexpected": True},
    ).status_code == 422

    # ExtractionPatch / FieldCorrection / LineItemPatch / ConflictResolution
    assert client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"unexpected": 1},
    ).status_code == 422
    assert client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"fields": [{"field_name": "document_number", "corrected_value": "X", "extra": 1}]},
    ).status_code == 422
    assert client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"line_items": [{"id": line_id, "unit": "PCS", "extra": 1}]},
    ).status_code == 422
    assert client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"line_items": [{"id": line_id, "sku": "A" * 65}]},
    ).status_code == 422
    assert client.post(
        f"/api/documents/{po_id}/conflicts/resolve",
        json={
            "target": "field",
            "field_name": "document_number",
            "decision": "keep_correction",
            "extra": "nope",
        },
    ).status_code == 422

    # TransactionCreate / TransactionPatch
    assert client.post("/api/transactions", json={"extra": "nope"}).status_code == 422
    tx = client.post("/api/transactions", json={"po_document_id": po_id})
    assert tx.status_code == 201
    tx_id = tx.json()["id"]
    assert client.patch(f"/api/transactions/{tx_id}", json={"extra": "nope"}).status_code == 422

    # FindingReviewPatch
    grn_id = upload_and_process(client, 1, "grn")
    inv_id = upload_and_process(client, 1, "invoice")
    assert client.patch(
        f"/api/transactions/{tx_id}",
        json={"grn_document_id": grn_id, "invoice_document_id": inv_id},
    ).status_code == 200
    # Use a discrepancy scenario (TXN-0007) to get a real finding ID.
    po7 = upload_and_process(client, 7, "po")
    grn7 = upload_and_process(client, 7, "grn")
    inv7 = upload_and_process(client, 7, "invoice")
    tx7 = client.post(
        "/api/transactions",
        json={"po_document_id": po7, "grn_document_id": grn7, "invoice_document_id": inv7},
    )
    run7 = client.post(f"/api/transactions/{tx7.json()['id']}/reconcile")
    finding_id = run7.json()["findings"][0]["id"]
    assert client.patch(
        f"/api/findings/{finding_id}",
        json={"reviewed": True, "decision": "false_positive", "extra": "nope"},
    ).status_code == 422


def test_atomic_write_bytes_cleans_temp_file_on_failure(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "out" / "file.bin"
    atomic_write_bytes(target, b"first")
    assert target.read_bytes() == b"first"
    assert list(target.parent.glob(".tmp-*.part")) == []

    def fail_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("app.services.storage.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        atomic_write_bytes(target, b"second")

    assert target.read_bytes() == b"first"
    assert list(target.parent.glob(".tmp-*.part")) == []


def test_delete_document_cleans_files_pages_rows_and_cached_reports(
    client: TestClient, settings: Settings, app
) -> None:
    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")

    # Populate page cache for the PO.
    page_res = client.get(f"/api/documents/{po_id}/pages/1")
    assert page_res.status_code == 200

    # Record storage key and linked child row IDs before deletion.
    with app.state.session_factory() as session:
        doc = session.get(Document, po_id)
        assert doc is not None
        storage_key = doc.storage_key
        field_ids = [r.id for r in session.query(ExtractedField).filter_by(document_id=po_id).all()]
        line_ids = [r.id for r in session.query(LineItem).filter_by(document_id=po_id).all()]

    storage = Storage(settings)
    orig_path = storage.path_for(storage_key)
    pages_dir = storage.pages_dir_for(storage_key)
    assert orig_path.is_file()
    assert (pages_dir / "page_0001.png").is_file()

    # Reconcile and generate a cached PDF report.
    tx = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    )
    assert tx.status_code == 201
    run = client.post(f"/api/transactions/{tx.json()['id']}/reconcile")
    assert run.status_code == 200
    run_id = run.json()["run_id"]
    rep = client.get(f"/api/reports/{run_id}")
    assert rep.status_code == 200
    cached_report = report_path(settings, run_id)
    assert cached_report.is_file()

    # Delete the PO with confirmation.
    deleted = client.delete(f"/api/documents/{po_id}?confirm=true")
    assert deleted.status_code == 204

    # Disk artifacts removed, including stale cached PDF report.
    assert not orig_path.exists()
    assert not pages_dir.exists()
    assert not cached_report.exists()

    # File and page endpoints return 404.
    assert client.get(f"/api/documents/{po_id}/file").status_code == 404
    assert client.get(f"/api/documents/{po_id}/pages/1").status_code == 404

    # DB rows for document/fields/lines/jobs and their content audit logs are removed,
    # while ReconciliationRun and Finding history remain intact.
    with app.state.session_factory() as session:
        assert session.get(Document, po_id) is None
        assert session.query(ExtractedField).filter_by(document_id=po_id).count() == 0
        assert session.query(LineItem).filter_by(document_id=po_id).count() == 0
        assert session.query(Job).filter_by(target_type="document", target_id=po_id).count() == 0
        if field_ids:
            assert (
                session.query(AuditLog)
                .filter(AuditLog.entity == "extracted_field", AuditLog.entity_id.in_(field_ids))
                .count()
                == 0
            )
        if line_ids:
            assert (
                session.query(AuditLog)
                .filter(AuditLog.entity == "line_item", AuditLog.entity_id.in_(line_ids))
                .count()
                == 0
            )
        assert session.get(ReconciliationRun, run_id) is not None
        assert session.query(Finding).filter_by(run_id=run_id).count() >= 1

    # Regenerating the report succeeds and marks the deleted document clearly.
    regen = client.get(f"/api/reports/{run_id}")
    assert regen.status_code == 200
    assert cached_report.is_file()
    doc_pdf = pymupdf.open(stream=regen.content, filetype="pdf")
    full_text = "\n".join(page.get_text("text") for page in doc_pdf)
    doc_pdf.close()
    normalized_text = " ".join(full_text.split())
    assert "Deleted after this run" in normalized_text
    assert "Deleted - evidence unavailable" in normalized_text
