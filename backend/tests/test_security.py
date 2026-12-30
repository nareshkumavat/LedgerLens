"""Phase 1E / 1E.2 security, privacy, input-validation, and data-lifecycle tests."""
from __future__ import annotations

import asyncio
import struct
import subprocess
import sys
import threading
import zlib
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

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
from app.services.evidence import _image_dimensions, page_cache_path, render_pdf_page
from app.services.report import report_path
from app.services.storage import Storage, atomic_write_bytes, ensure_contained
from app.services.validate import _validate_pdf, validate_upload
from app.utils.money import parse_decimal
from conftest import upload_and_process


def _minimal_png_with_ihdr(width: int, height: int) -> bytes:
    """Build a syntactically valid PNG header + empty IDAT + IEND for cap testing."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


def _sof_segment(marker: int, width: int, height: int) -> bytes:
    payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def _minimal_jpeg_with_sof(width: int, height: int, marker: int = 0xC0) -> bytes:
    return b"\xff\xd8" + _sof_segment(marker, width, height) + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\xff\xd9"


def _oversized_pdf_bytes(width_pt: float, height_pt: float) -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=width_pt, height=height_pt)
    data = doc.tobytes()
    doc.close()
    return data


async def _raw_asgi_request(
    app,
    method: str,
    path: str,
    *,
    headers: list[tuple[bytes, bytes]],
    client: tuple[str, int] | None = ("127.0.0.1", 50000),
    scheme: str = "http",
    http_version: str = "1.1",
) -> tuple[int, dict[str, str], bytes]:
    sent: list[dict] = []
    consumed = False

    async def receive():
        nonlocal consumed
        consumed = True
        return {"type": "http.request", "body": b"{}" if method in ("POST", "PUT", "PATCH") else b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": http_version,
        "method": method,
        "scheme": scheme,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "server": ("127.0.0.1", 8000),
        "client": client,
    }
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    resp_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start.get("headers", [])}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], resp_headers, body


def _assert_security_headers(headers: dict[str, str]) -> None:
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("referrer-policy") == "no-referrer"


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
    "a" * 32 + ".pdf:stream",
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
    assert storage.delete_derived_pages(bad_key) is False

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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS junction test")
def test_ensure_contained_blocks_windows_junction_escape(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    junc = root / ("b" * 32)
    created = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(outside)], capture_output=True, text=True)
    if created.returncode != 0:
        pytest.skip(f"Junction not permitted in environment: {created.stderr.strip()}")
    try:
        with pytest.raises(ValueError):
            ensure_contained(root, junc / "page_0001.png")
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junc)], check=False)
    assert secret.is_file()


def test_production_defaults_enforce_loopback_client_ip(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "ip_data", frontend_dist=tmp_path / "no_fe")
    app = create_app(settings)
    try:
        # Non-loopback clients blocked even when sending Host: localhost and spoofed X-Forwarded-For.
        for remote in (("192.168.1.50", 44444), ("2001:db8::1", 44444), None, ("testclient", 1)):
            status, headers, body = asyncio.run(
                _raw_asgi_request(
                    app,
                    "GET",
                    "/api/health",
                    headers=[
                        (b"host", b"localhost:8000"),
                        (b"x-forwarded-for", b"127.0.0.1"),
                        (b"x-forwarded-host", b"127.0.0.1:8000"),
                    ],
                    client=remote,
                )
            )
            assert status == 403, (remote, status, body)
            assert b"non_local_client" in body
            _assert_security_headers(headers)

        # IPv4, IPv6, and IPv4-mapped loopback clients allowed.
        for good_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            status, headers, _body = asyncio.run(
                _raw_asgi_request(
                    app,
                    "GET",
                    "/api/health",
                    headers=[(b"host", b"127.0.0.1:8000")],
                    client=(good_ip, 50000),
                )
            )
            assert status == 200, good_ip
            _assert_security_headers(headers)
    finally:
        app.state.engine.dispose()


def test_strict_host_validation_production_defaults(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "host_data", frontend_dist=tmp_path / "no_fe")
    app = create_app(settings)
    try:
        for good_host in (b"127.0.0.1", b"127.0.0.1:8000", b"localhost:8000", b"LOCALHOST:8000", b"[::1]", b"[::1]:8000"):
            status, headers, _ = asyncio.run(
                _raw_asgi_request(app, "GET", "/api/health", headers=[(b"host", good_host)])
            )
            assert status == 200, good_host
            _assert_security_headers(headers)

        bad_header_lists = [
            [],  # missing Host (HTTP/1.0)
            [(b"host", b"127.0.0.1:8000"), (b"host", b"evil.example")],  # duplicate
            [(b"host", b"evil.example"), (b"host", b"127.0.0.1:8000")],  # duplicate reversed
            [(b"host", b"127.0.0.1:8000,evil.example")],  # comma-joined
            [(b"host", b"evil.example:8000"), (b"x-forwarded-host", b"127.0.0.1:8000")],
            [(b"host", b"testserver")],  # removed from prod defaults
            [(b"host", b"localhost.")],  # trailing dot
            [(b"host", b"localhost:abc")],  # malformed port
            [(b"host", b"localhost:99999")],  # port out of range
            [(b"host", b"localhost:0")],  # port 0
            [(b"host", b"evil@localhost:8000")],  # userinfo
            [(b"host", b"[::1]:abc")],  # malformed IPv6 port
            [(b"host", b"[::1")],  # unclosed bracket
            [(b"host", b"localhost%2eattacker.example")],  # encoded chars
        ]
        for hdrs in bad_header_lists:
            status, headers, body = asyncio.run(
                _raw_asgi_request(app, "GET", "/api/health", headers=hdrs, http_version="1.0")
            )
            assert status == 400, (hdrs, status, body)
            assert b"invalid_host" in body
            _assert_security_headers(headers)
    finally:
        app.state.engine.dispose()


def test_strict_origin_and_csrf_validation_production_defaults(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "orig_data", frontend_dist=tmp_path / "no_fe")
    app = create_app(settings)
    try:
        # Missing Origin fails closed on state-changing requests.
        status, headers, body = asyncio.run(
            _raw_asgi_request(app, "POST", "/api/transactions", headers=[(b"host", b"127.0.0.1:8000")])
        )
        assert status == 403
        assert b"missing_origin" in body
        _assert_security_headers(headers)

        bad_origin_header_lists = [
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"https://evil.example")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"null")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://127.0.0.1:9999")],  # alternate localhost port
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"https://localhost:8000")],  # wrong scheme
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://localhost.attacker.example")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://user:pass@localhost:8000")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://localhost:8000/path")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://localhost:8000?x=1")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://localhost:8000#frag")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://127.0.0.1:8000, https://evil.example")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://127.0.0.1:5173"), (b"origin", b"https://evil.example")],
            [(b"host", b"127.0.0.1:8000"), (b"origin", b"http://127.0.0.1:8000"), (b"sec-fetch-site", b"cross-site")],
        ]
        for hdrs in bad_origin_header_lists:
            status, headers, body = asyncio.run(
                _raw_asgi_request(
                    app,
                    "POST",
                    "/api/transactions",
                    headers=[(b"content-type", b"application/json"), *hdrs],
                )
            )
            assert status == 403, (hdrs, status, body)
            assert b"untrusted_origin" in body
            _assert_security_headers(headers)

        # Allowed exact origins and exact same-origin on custom port.
        allowed_cases = [
            (b"127.0.0.1:8000", b"http://127.0.0.1:8000"),
            (b"127.0.0.1:8000", b"http://127.0.0.1:5173"),
            (b"localhost:8000", b"http://localhost:5173"),
            (b"127.0.0.1:9123", b"http://127.0.0.1:9123"),  # exact same-origin on custom port
        ]
        for host_val, orig_val in allowed_cases:
            status, headers, body = asyncio.run(
                _raw_asgi_request(
                    app,
                    "POST",
                    "/api/transactions",
                    headers=[
                        (b"content-type", b"application/json"),
                        (b"host", host_val),
                        (b"origin", orig_val),
                    ],
                )
            )
            assert status == 201, (host_val, orig_val, status, body)
            _assert_security_headers(headers)
    finally:
        app.state.engine.dispose()


def test_security_headers_guaranteed_on_all_error_categories_including_500(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "sec_data",
        frontend_dist=tmp_path / "no_fe",
        allow_test_client=True,
        require_origin_for_mutations=False,
    )
    app = create_app(settings)

    @app.get("/api/_test_boom")
    def _boom():
        raise RuntimeError(f"secret internal path {tmp_path / 'secret.db'}")

    try:
        with TestClient(app, raise_server_exceptions=False) as tc:
            for res, expected in (
                (tc.get("/api/health"), 200),
                (tc.get("/api/health", headers={"Host": "evil.example"}), 400),
                (tc.post("/api/transactions", json={}, headers={"Origin": "https://evil.example"}), 403),
                (tc.get("/api/documents/999999"), 404),
                (tc.post("/api/transactions", json={"bogus": 1}), 422),
                (tc.get("/api/_test_boom"), 500),
            ):
                assert res.status_code == expected, (expected, res.status_code, res.text)
                assert res.headers.get("x-content-type-options") == "nosniff"
                assert res.headers.get("referrer-policy") == "no-referrer"
                if expected == 500:
                    assert res.json() == {
                        "error": {
                            "code": "internal_error",
                            "message": "An unexpected internal error occurred.",
                        }
                    }
                    assert str(tmp_path) not in res.text
                    assert "Traceback" not in res.text
                    assert "RuntimeError" not in res.text
    finally:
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


def test_upload_and_render_resource_caps_and_multi_sof_jpeg(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    png_bomb = _minimal_png_with_ihdr(10_000, 10_000)  # 100 MP > 40 MP default cap
    res_png = client.post("/api/documents/upload", files={"file": ("bomb.png", png_bomb, "image/png")})
    assert res_png.status_code == 400
    assert res_png.json()["error"]["code"] == "image_too_large"

    jpg_bomb = _minimal_jpeg_with_sof(10_000, 10_000, marker=0xC0)
    res_jpg = client.post("/api/documents/upload", files={"file": ("bomb.jpg", jpg_bomb, "image/jpeg")})
    assert res_jpg.status_code == 400
    assert res_jpg.json()["error"]["code"] == "image_too_large"

    # Crafted multi-SOF JPEG [10000x10000, 10x10] must be rejected (no overwrite bypass).
    multi_sof_bomb = (
        b"\xff\xd8"
        + _sof_segment(0xC0, 10_000, 10_000)
        + _sof_segment(0xC0, 10, 10)
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\xff\xd9"
    )
    res_multi = client.post("/api/documents/upload", files={"file": ("multi.jpg", multi_sof_bomb, "image/jpeg")})
    assert res_multi.status_code == 400
    assert res_multi.json()["error"]["code"] == "image_too_large"

    # Multiple small SOF frames are also rejected as unsupported.
    multi_sof_small = (
        b"\xff\xd8"
        + _sof_segment(0xC0, 10, 10)
        + _sof_segment(0xC0, 12, 12)
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\xff\xd9"
    )
    res_multi_s = client.post("/api/documents/upload", files={"file": ("multi2.jpg", multi_sof_small, "image/jpeg")})
    assert res_multi_s.status_code == 400
    assert res_multi_s.json()["error"]["code"] == "corrupted_image"

    # Valid single-frame progressive JPEG (SOF2) stays accepted.
    progressive = _minimal_jpeg_with_sof(64, 64, marker=0xC2)
    meta = validate_upload("scan.jpg", progressive, settings)
    assert meta.media_type == "image/jpeg"

    # Header-first guard: _image_dimensions() must reject oversized image BEFORE calling pymupdf.Pixmap.
    def _fail_if_called(*_args, **_kwargs):
        raise AssertionError("pymupdf.Pixmap must not be called before header pixel-cap check!")

    monkeypatch.setattr("app.services.evidence.pymupdf.Pixmap", _fail_if_called)
    with pytest.raises(Exception) as pix_exc:
        _image_dimensions(png_bomb, "image/png", max_pixels=settings.max_image_pixels)
    assert getattr(pix_exc.value, "code", None) == "image_too_large"

    # Oversized PDF page cap.
    big_pdf = _oversized_pdf_bytes(settings.max_pdf_page_points + 100, 800)
    res_pdf = client.post("/api/documents/upload", files={"file": ("huge.pdf", big_pdf, "application/pdf")})
    assert res_pdf.status_code == 400
    assert res_pdf.json()["error"]["code"] == "pdf_page_too_large"

    with pytest.raises(Exception) as exc_info:
        render_pdf_page(
            big_pdf,
            1,
            max_pixels=settings.max_image_pixels,
            max_page_points=settings.max_pdf_page_points,
        )
    assert getattr(exc_info.value, "code", None) == "pdf_page_too_large"


@pytest.mark.parametrize("bad_dim", [float("nan"), float("inf"), float("-inf"), 0.0, -5.0])
def test_non_finite_and_non_positive_pdf_dimensions_rejected(
    settings: Settings, monkeypatch, bad_dim: float
) -> None:
    valid_pdf = _oversized_pdf_bytes(400, 400)

    class _FakePage:
        rect = SimpleNamespace(width=bad_dim, height=400.0)

        def get_text(self, *_args):
            return ""

    class _FakeDoc:
        needs_pass = False
        page_count = 1

        def __getitem__(self, _idx):
            return _FakePage()

        def close(self):
            pass

    monkeypatch.setattr("app.services.validate.pymupdf.open", lambda **_kwargs: _FakeDoc())
    with pytest.raises(Exception) as val_exc:
        _validate_pdf(valid_pdf, settings)
    assert getattr(val_exc.value, "code", None) == "corrupted_pdf"

    monkeypatch.setattr("app.services.evidence.pymupdf.open", lambda **_kwargs: _FakeDoc())
    with pytest.raises(Exception) as ren_exc:
        render_pdf_page(valid_pdf, 1, max_pixels=settings.max_image_pixels, max_page_points=settings.max_pdf_page_points)
    assert getattr(ren_exc.value, "code", None) == "corrupted_pdf"


@pytest.mark.parametrize(
    "bad_value",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        "sNaN",
        "1e9999",
        "1e-9999",
        "0e1000000000",
        "1,2,3",
        "10%%%",
        "1_000.50",
        "\u0661\u0662\u0663",
        "abc",
    ],
)
def test_parse_decimal_and_header_corrections_reject_invalid_values(
    client: TestClient, bad_value: str
) -> None:
    with pytest.raises(ValueError):
        parse_decimal(bad_value, "amount")
    assert parse_decimal("1,25,000.50", "amount") == Decimal("125000.50")
    assert parse_decimal("12,345.00", "amount") == Decimal("12345.00")

    po_id = upload_and_process(client, 1, "po")
    # Header correction must reject invalid values with 422.
    hdr_res = client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"fields": [{"field_name": "stated_total", "corrected_value": bad_value}]},
    )
    assert hdr_res.status_code == 422, (bad_value, hdr_res.text)

    # Line-item correction must also reject invalid values with 422.
    ext = client.get(f"/api/documents/{po_id}/extraction").json()
    line_id = ext["line_items"][0]["id"]
    line_res = client.patch(
        f"/api/documents/{po_id}/extraction",
        json={"line_items": [{"id": line_id, "unit_price": bad_value}]},
    )
    assert line_res.status_code == 422, (bad_value, line_res.text)


def test_valid_header_correction_persists_and_invalid_cannot_suppress_total_error(
    client: TestClient,
) -> None:
    # TXN-0023 has an intentional invoice_total_arithmetic_error.
    po_id = upload_and_process(client, 23, "po")
    grn_id = upload_and_process(client, 23, "grn")
    inv_id = upload_and_process(client, 23, "invoice")

    # Attempting to overwrite stated_total with NaN fails and leaves reconciliation error intact.
    bad = client.patch(
        f"/api/documents/{inv_id}/extraction",
        json={"fields": [{"field_name": "stated_total", "corrected_value": "NaN"}]},
    )
    assert bad.status_code == 422

    tx = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    )
    assert tx.status_code == 201
    run1 = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()
    assert any(f["rule_id"] == "invoice_total_arithmetic_error" for f in run1["findings"])

    # Valid Indian-formatted correction persists and is used by reconciliation.
    good = client.patch(
        f"/api/documents/{inv_id}/extraction",
        json={"fields": [{"field_name": "stated_total", "corrected_value": "59,813.02"}]},
    )
    assert good.status_code == 200
    reloaded = client.get(f"/api/documents/{inv_id}/extraction").json()
    stated_field = next(f for f in reloaded["fields"] if f["field_name"] == "stated_total")
    assert stated_field["corrected_value"] == "59813.02"

    run2 = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()
    assert not any(f["rule_id"] == "invoice_total_arithmetic_error" for f in run2["findings"])


def test_request_schemas_forbid_extra_fields_and_strict_tolerance_keys(client: TestClient) -> None:
    po_id = upload_and_process(client, 1, "po")
    ext = client.get(f"/api/documents/{po_id}/extraction").json()
    line_id = ext["line_items"][0]["id"]

    assert client.patch(
        f"/api/documents/{po_id}",
        json={"document_type": "purchase_order", "unexpected": True},
    ).status_code == 422
    assert client.patch(f"/api/documents/{po_id}/extraction", json={"unexpected": 1}).status_code == 422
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

    # Unknown tolerance_settings keys must be rejected, not silently dropped.
    assert client.post(
        "/api/transactions",
        json={"tolerance_settings": {"evil_key": "999", "quantity_tolerance": "0"}},
    ).status_code == 422
    assert client.post(
        "/api/transactions",
        json={"tolerance_settings": {"quantity_tolerance": "1" * 33}},
    ).status_code == 422

    assert client.post("/api/transactions", json={"extra": "nope"}).status_code == 422
    tx = client.post("/api/transactions", json={"po_document_id": po_id})
    assert tx.status_code == 201
    tx_id = tx.json()["id"]
    assert client.patch(f"/api/transactions/{tx_id}", json={"extra": "nope"}).status_code == 422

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

    def fail_replace(_src, _dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("app.services.storage.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        atomic_write_bytes(target, b"second")

    assert target.read_bytes() == b"first"
    assert list(target.parent.glob(".tmp-*.part")) == []


def test_delete_document_cleans_files_pages_rows_audits_and_cached_reports(
    client: TestClient, settings: Settings, app
) -> None:
    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")

    # Create REAL extracted_field and line_item audit rows before deletion (non-vacuous!).
    ext = client.get(f"/api/documents/{po_id}/extraction").json()
    line_id = ext["line_items"][0]["id"]
    patch_res = client.patch(
        f"/api/documents/{po_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Audit Test Supplier"}],
            "line_items": [{"id": line_id, "unit": "KG"}],
        },
    )
    assert patch_res.status_code == 200

    # Populate page cache for the PO.
    assert client.get(f"/api/documents/{po_id}/pages/1").status_code == 200

    # Record storage key and string entity IDs; confirm content audit rows EXIST before delete.
    with app.state.session_factory() as session:
        doc = session.get(Document, po_id)
        assert doc is not None
        storage_key = doc.storage_key
        field_ids = [str(r.id) for r in session.query(ExtractedField).filter_by(document_id=po_id).all()]
        line_ids = [str(r.id) for r in session.query(LineItem).filter_by(document_id=po_id).all()]
        assert (
            session.query(AuditLog)
            .filter(AuditLog.entity == "extracted_field", AuditLog.entity_id.in_(field_ids))
            .count()
            >= 1
        )
        assert (
            session.query(AuditLog)
            .filter(AuditLog.entity == "line_item", AuditLog.entity_id.in_(line_ids))
            .count()
            >= 1
        )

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
    run_id = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_id}").status_code == 200
    cached_report = report_path(settings, run_id)
    assert cached_report.is_file()

    # Delete the PO with confirmation.
    deleted = client.delete(f"/api/documents/{po_id}?confirm=true")
    assert deleted.status_code == 204
    assert not orig_path.exists()
    assert not pages_dir.exists()
    assert not cached_report.exists()

    assert client.get(f"/api/documents/{po_id}/file").status_code == 404
    assert client.get(f"/api/documents/{po_id}/pages/1").status_code == 404

    with app.state.session_factory() as session:
        assert session.get(Document, po_id) is None
        assert session.query(ExtractedField).filter_by(document_id=po_id).count() == 0
        assert session.query(LineItem).filter_by(document_id=po_id).count() == 0
        assert session.query(Job).filter_by(target_type="document", target_id=po_id).count() == 0
        assert (
            session.query(AuditLog)
            .filter(AuditLog.entity == "extracted_field", AuditLog.entity_id.in_(field_ids))
            .count()
            == 0
        )
        assert (
            session.query(AuditLog)
            .filter(AuditLog.entity == "line_item", AuditLog.entity_id.in_(line_ids))
            .count()
            == 0
        )
        assert (
            session.query(AuditLog)
            .filter(AuditLog.entity == "document", AuditLog.entity_id == str(po_id), AuditLog.action == "document_deleted")
            .count()
            == 1
        )
        assert session.get(ReconciliationRun, run_id) is not None
        assert session.query(Finding).filter_by(run_id=run_id).count() >= 1

    regen = client.get(f"/api/reports/{run_id}")
    assert regen.status_code == 200
    assert cached_report.is_file()
    doc_pdf = pymupdf.open(stream=regen.content, filetype="pdf")
    normalized_text = " ".join(" ".join(page.get_text("text") for page in doc_pdf).split())
    doc_pdf.close()
    assert "Deleted after this run" in normalized_text
    assert "Deleted - evidence unavailable" in normalized_text


def test_delete_document_isolates_cleanup_failure_and_audits_incomplete(
    client: TestClient, settings: Settings, app, monkeypatch
) -> None:
    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")
    assert client.get(f"/api/documents/{po_id}/pages/1").status_code == 200

    with app.state.session_factory() as session:
        storage_key = session.get(Document, po_id).storage_key

    tx = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    )
    run_id = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_id}").status_code == 200
    cached_report = report_path(settings, run_id)
    pages_dir = Storage(settings).pages_dir_for(storage_key)

    def locked_delete(_key):
        raise PermissionError("simulated Windows file lock")

    monkeypatch.setattr(app.state.storage, "delete", locked_delete)
    res = client.delete(f"/api/documents/{po_id}?confirm=true")
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "cleanup_incomplete"
    assert str(settings.data_dir) not in res.text
    # Independent cleanup steps still ran!
    assert not pages_dir.exists()
    assert not cached_report.exists()

    with app.state.session_factory() as session:
        audit = (
            session.query(AuditLog)
            .filter(
                AuditLog.entity == "document",
                AuditLog.entity_id == str(po_id),
                AuditLog.action == "document_cleanup_incomplete",
            )
            .one()
        )
        assert audit.after_value == {
            "document_id": po_id,
            "storage_key": storage_key,
            "affected_run_ids": [run_id],
            "failed_artifacts": ["original_file"],
        }


def test_concurrent_report_generation_and_delete_leaves_no_stale_cached_pdf(
    client: TestClient, settings: Settings, app, monkeypatch
) -> None:
    from contextlib import contextmanager
    from app.services import ingest, locks, report

    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")
    tx = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    )
    run_id = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()["run_id"]

    report_entered = threading.Event()
    delete_waiting = threading.Event()
    release_report = threading.Event()
    orig_build = report._build_pdf
    orig_acquire = locks.acquire_run_locks

    def slow_build(*args, **kwargs):
        report_entered.set()
        assert release_report.wait(timeout=10)
        return orig_build(*args, **kwargs)

    @contextmanager
    def instrumented_acquire(run_ids):
        delete_waiting.set()
        with orig_acquire(run_ids):
            yield

    monkeypatch.setattr(report, "_build_pdf", slow_build)
    monkeypatch.setattr(locks, "acquire_run_locks", instrumented_acquire)

    errors: list[BaseException] = []

    def run_report():
        try:
            with app.state.session_factory() as sess:
                report.generate_report_pdf(sess, settings, run_id)
        except BaseException as exc:
            errors.append(exc)

    def run_delete():
        try:
            with app.state.session_factory() as sess:
                ingest.delete_document(sess, settings, app.state.storage, po_id)
        except BaseException as exc:
            errors.append(exc)

    t_report = threading.Thread(target=run_report)
    t_delete = threading.Thread(target=run_delete)
    t_report.start()
    assert report_entered.wait(timeout=10)
    t_delete.start()
    # Deterministically prove delete reached lock acquisition while report holds the lock.
    assert delete_waiting.wait(timeout=10)
    assert t_delete.is_alive()
    release_report.set()
    t_report.join(timeout=10)
    t_delete.join(timeout=10)
    assert not t_report.is_alive()
    assert not t_delete.is_alive()
    assert not errors, errors

    assert not report_path(settings, run_id).exists()
    with app.state.session_factory() as sess:
        assert sess.get(ReconciliationRun, run_id) is not None
        assert sess.query(Finding).filter_by(run_id=run_id).count() >= 1


def test_eager_run_lock_returns_same_instance_under_concurrent_first_access() -> None:
    from app.services import locks

    target_run_id = 987654321
    barrier = threading.Barrier(8)
    results: list[object] = []
    results_guard = threading.Lock()
    errors: list[BaseException] = []

    def worker():
        try:
            barrier.wait(timeout=10)
            obj = locks.run_lock(target_run_id)
            with results_guard:
                results.append(obj)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors, errors
    assert len(results) == 8
    assert len({id(obj) for obj in results}) == 1


def test_reconcile_and_delete_serialized_by_transaction_lock(
    client: TestClient, settings: Settings, app, monkeypatch
) -> None:
    from app.services import ingest, reconcile

    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")
    tx_id = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    ).json()["id"]

    # Case 1: reconcile holds transaction_lock, creates a new run; delete waits and cleans it.
    rec_entered = threading.Event()
    release_rec = threading.Event()
    orig_run_rules = reconcile.run_rules

    def slow_rules(*args, **kwargs):
        rec_entered.set()
        assert release_rec.wait(timeout=10)
        return orig_run_rules(*args, **kwargs)

    monkeypatch.setattr(reconcile, "run_rules", slow_rules)
    created_run_ids: list[int] = []
    errors: list[BaseException] = []

    def run_rec():
        try:
            with app.state.session_factory() as sess:
                run = reconcile.reconcile_transaction(sess, settings, tx_id)
                created_run_ids.append(run.id)
        except BaseException as exc:
            errors.append(exc)

    def run_del():
        try:
            with app.state.session_factory() as sess:
                ingest.delete_document(sess, settings, app.state.storage, po_id)
        except BaseException as exc:
            errors.append(exc)

    t_rec = threading.Thread(target=run_rec)
    t_del = threading.Thread(target=run_del)
    t_rec.start()
    assert rec_entered.wait(timeout=10)
    t_del.start()
    release_rec.set()
    t_rec.join(timeout=10)
    t_del.join(timeout=10)
    assert not errors, errors
    assert len(created_run_ids) == 1
    assert not report_path(settings, created_run_ids[0]).exists()
    with app.state.session_factory() as sess:
        assert sess.get(Document, po_id) is None
        assert sess.get(ReconciliationRun, created_run_ids[0]) is not None


def test_process_document_and_delete_serialized_by_document_lock(
    client: TestClient, settings: Settings, app
) -> None:
    from app.services import ingest

    po_id = upload_and_process(client, 1, "po")
    errors: list[BaseException] = []

    def run_proc():
        try:
            with app.state.session_factory() as sess:
                ingest.process_document(sess, settings, app.state.storage, po_id)
        except BaseException as exc:
            errors.append(exc)

    def run_del():
        try:
            with app.state.session_factory() as sess:
                ingest.delete_document(sess, settings, app.state.storage, po_id)
        except BaseException as exc:
            errors.append(exc)

    t_proc = threading.Thread(target=run_proc)
    t_del = threading.Thread(target=run_del)
    t_proc.start()
    t_del.start()
    t_proc.join(timeout=10)
    t_del.join(timeout=10)
    assert not errors, errors
    with app.state.session_factory() as sess:
        assert sess.get(Document, po_id) is None


@pytest.mark.parametrize(
    "doc_key,field_name,bad_value",
    [
        ("invoice", "stated_total", "NaN"),
        ("invoice", "stated_total", "Infinity"),
        ("po", "taxable_subtotal", "1e9999"),
        ("grn", "stated_total", "abc"),
        ("invoice", "other_charges", "NaN"),
    ],
)
def test_legacy_invalid_db_numeric_field_emits_review_finding_never_matched(
    client: TestClient, app, doc_key: str, field_name: str, bad_value: str
) -> None:
    # TXN-0001 is normally Matched with zero findings.
    ids = {
        "po": upload_and_process(client, 1, "po"),
        "grn": upload_and_process(client, 1, "grn"),
        "invoice": upload_and_process(client, 1, "invoice"),
    }
    target_doc_id = ids[doc_key]
    with app.state.session_factory() as sess:
        row = (
            sess.query(ExtractedField)
            .filter_by(document_id=target_doc_id, field_name=field_name)
            .first()
        )
        if row is None:
            row = ExtractedField(
                document_id=target_doc_id,
                field_name=field_name,
                raw_value=bad_value,
                normalised_value=bad_value,
                method="native",
            )
            sess.add(row)
        else:
            row.corrected_value = bad_value
        sess.commit()

    tx = client.post(
        "/api/transactions",
        json={
            "po_document_id": ids["po"],
            "grn_document_id": ids["grn"],
            "invoice_document_id": ids["invoice"],
        },
    )
    res = client.post(f"/api/transactions/{tx.json()['id']}/reconcile").json()
    assert res["status"] != "Matched", res
    invalid_findings = [f for f in res["findings"] if f["rule_id"] == "invalid_numeric_field"]
    assert len(invalid_findings) >= 1, res["findings"]
    match = next(f for f in invalid_findings if f["compared_values"]["field_name"] == field_name)
    assert match["compared_values"]["invalid_value"] == bad_value
    assert match["potentially_affected_amount"] is None


def test_cleanup_pending_retries_partial_and_multi_failures_safely(
    client: TestClient, settings: Settings, app, monkeypatch, tmp_path: Path
) -> None:
    from app.services import cleanup, report

    # Create an unrelated document + report that MUST NEVER be touched.
    keep_po = upload_and_process(client, 1, "po")
    keep_grn = upload_and_process(client, 1, "grn")
    keep_inv = upload_and_process(client, 1, "invoice")
    keep_tx = client.post(
        "/api/transactions",
        json={"po_document_id": keep_po, "grn_document_id": keep_grn, "invoice_document_id": keep_inv},
    ).json()["id"]
    keep_run = client.post(f"/api/transactions/{keep_tx}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{keep_run}").status_code == 200
    keep_report = report_path(settings, keep_run)
    with app.state.session_factory() as sess:
        keep_key = sess.get(Document, keep_po).storage_key
    keep_file = app.state.storage.path_for(keep_key)

    # Create target document with original file, cached page, and cached report.
    po_id = upload_and_process(client, 7, "po")
    grn_id = upload_and_process(client, 7, "grn")
    inv_id = upload_and_process(client, 7, "invoice")
    assert client.get(f"/api/documents/{po_id}/pages/1").status_code == 200
    tx_id = client.post(
        "/api/transactions",
        json={"po_document_id": po_id, "grn_document_id": grn_id, "invoice_document_id": inv_id},
    ).json()["id"]
    run_id = client.post(f"/api/transactions/{tx_id}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_id}").status_code == 200
    with app.state.session_factory() as sess:
        storage_key = sess.get(Document, po_id).storage_key
    orig_file = app.state.storage.path_for(storage_key)
    pages_dir = app.state.storage.pages_dir_for(storage_key)
    cached_rep = report_path(settings, run_id)

    # Simulate ALL THREE cleanups failing on delete.
    orig_del = app.state.storage.delete
    orig_pages_del = app.state.storage.delete_derived_pages
    orig_rep_del = report.remove_cached_report_for_run

    monkeypatch.setattr(app.state.storage, "delete", lambda _k: (_ for _ in ()).throw(PermissionError("locked")))
    monkeypatch.setattr(
        app.state.storage, "delete_derived_pages", lambda _k: (_ for _ in ()).throw(PermissionError("locked"))
    )
    monkeypatch.setattr(
        report, "remove_cached_report_for_run", lambda _s, _r: (_ for _ in ()).throw(PermissionError("locked"))
    )

    res = client.delete(f"/api/documents/{po_id}?confirm=true")
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "cleanup_incomplete"
    assert orig_file.is_file()
    assert pages_dir.is_dir()
    assert cached_rep.is_file()

    # First retry: unlock original_file & derived_pages, keep cached_report locked -> partial progress.
    monkeypatch.setattr(app.state.storage, "delete", orig_del)
    monkeypatch.setattr(app.state.storage, "delete_derived_pages", orig_pages_del)
    monkeypatch.setattr(
        cleanup, "remove_cached_report_for_run", lambda _s, _r: (_ for _ in ()).throw(PermissionError("locked"))
    )
    with app.state.session_factory() as sess:
        s1 = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
    assert s1 == {"checked": 1, "completed": 0, "still_pending": 1, "invalid_records": 0}
    assert not orig_file.exists()
    assert not pages_dir.exists()
    assert cached_rep.is_file()

    # Second retry: unlock cached report -> completed!
    monkeypatch.setattr(report, "remove_cached_report_for_run", orig_rep_del)
    monkeypatch.setattr(cleanup, "remove_cached_report_for_run", orig_rep_del)
    with app.state.session_factory() as sess:
        s2 = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
    assert s2 == {"checked": 1, "completed": 1, "still_pending": 0, "invalid_records": 0}
    assert not cached_rep.exists()

    # Third retry (idempotent no-op).
    with app.state.session_factory() as sess:
        s3 = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
    assert s3 == {"checked": 0, "completed": 0, "still_pending": 0, "invalid_records": 0}

    # Tampered cleanup record with traversal key and unrelated run ID must be rejected safely.
    outside_secret = tmp_path / "outside_keep.txt"
    outside_secret.write_text("keep", encoding="utf-8")
    with app.state.session_factory() as sess:
        sess.add(
            AuditLog(
                entity="document",
                entity_id="999999",
                action="document_cleanup_incomplete",
                after_value={
                    "document_id": 999999,
                    "storage_key": "../outside_keep.txt",
                    "affected_run_ids": [],
                    "failed_artifacts": ["original_file", f"cached_report_run_{keep_run}"],
                },
            )
        )
        sess.commit()
        s_bad = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
    assert s_bad["invalid_records"] == 1
    assert s_bad["still_pending"] == 1
    assert outside_secret.is_file()
    assert keep_file.is_file()
    assert keep_report.is_file()


@pytest.mark.parametrize(
    "env_name,bad_value",
    [
        ("LEDGERLENS_MAX_IMAGE_PIXELS", "-1"),
        ("LEDGERLENS_MAX_IMAGE_PIXELS", "0"),
        ("LEDGERLENS_MAX_IMAGE_PIXELS", "abc"),
        ("LEDGERLENS_MAX_IMAGE_PIXELS", "999999999999"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "nan"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "inf"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "-inf"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "0"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "-10"),
        ("LEDGERLENS_MAX_PDF_PAGE_POINTS", "1e9"),
    ],
)
def test_settings_from_env_rejects_invalid_resource_limits(
    monkeypatch, env_name: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_name, bad_value)
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_from_env_defaults_and_valid_custom_values(monkeypatch) -> None:
    for var in (
        "LEDGERLENS_MAX_IMAGE_PIXELS",
        "LEDGERLENS_MAX_PDF_PAGE_POINTS",
        "LEDGERLENS_MAX_UPLOAD_BYTES",
        "LEDGERLENS_MAX_PDF_PAGES",
    ):
        monkeypatch.delenv(var, raising=False)
    defaults = Settings.from_env()
    assert defaults.max_image_pixels == 40_000_000
    assert defaults.max_pdf_page_points == 2500.0

    monkeypatch.setenv("LEDGERLENS_MAX_IMAGE_PIXELS", "12000000")
    monkeypatch.setenv("LEDGERLENS_MAX_PDF_PAGE_POINTS", "1800.5")
    custom = Settings.from_env()
    assert custom.max_image_pixels == 12_000_000
    assert custom.max_pdf_page_points == 1800.5


@pytest.mark.parametrize(
    "bad_meta,use_report_artifact",
    [
        ({}, "target"),                                       # affected_run_ids missing
        ({"affected_run_ids": None}, "target"),               # affected_run_ids is None
        ({"affected_run_ids": "1"}, "target"),                # string instead of list
        ({"affected_run_ids": ["1"]}, "target"),              # list containing string
        ({"affected_run_ids": [True]}, "target"),             # list containing bool
        ({"affected_run_ids": [1.0]}, "target"),              # list containing float
        ({"affected_run_ids": [None]}, "target"),             # list containing None
        ({"affected_run_ids": [0]}, "target"),                # non-positive int
        ({"affected_run_ids": [-1]}, "target"),               # negative int
        ({"affected_run_ids": []}, "target"),                 # empty allow-list
        ({"affected_run_ids": [999]}, "target"),              # run ID not in allow-list
        ({"affected_run_ids": [1]}, "cached_report_run_abc"), # malformed artifact name
        ({"affected_run_ids": [1]}, "cached_report_run_01"),  # leading-zero artifact name
        ({"affected_run_ids": [1]}, "cached_report_run_../1"),# traversal artifact name
    ],
)
def test_cleanup_pending_fails_closed_on_invalid_affected_run_ids(
    client: TestClient, settings: Settings, app, bad_meta: dict, use_report_artifact: str
) -> None:
    from app.services import cleanup

    po = upload_and_process(client, 1, "po")
    grn = upload_and_process(client, 1, "grn")
    inv = upload_and_process(client, 1, "invoice")
    tx_id = client.post(
        "/api/transactions",
        json={"po_document_id": po, "grn_document_id": grn, "invoice_document_id": inv},
    ).json()["id"]
    run_id = client.post(f"/api/transactions/{tx_id}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_id}").status_code == 200
    target_report = report_path(settings, run_id)
    assert target_report.is_file()

    artifact = f"cached_report_run_{run_id}" if use_report_artifact == "target" else use_report_artifact
    after_payload = {
        "document_id": 777777,
        "storage_key": "0" * 32 + ".pdf",
        "failed_artifacts": [artifact],
        **bad_meta,
    }
    with app.state.session_factory() as sess:
        sess.add(
            AuditLog(
                entity="document",
                entity_id="777777",
                action="document_cleanup_incomplete",
                after_value=after_payload,
            )
        )
        sess.commit()

        # First run must fail closed: report preserved, no completion audit event.
        s1 = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
        assert s1["invalid_records"] == 1
        assert s1["still_pending"] == 1
        assert s1["completed"] == 0
        assert target_report.is_file()
        assert (
            sess.query(AuditLog)
            .filter_by(entity="document", entity_id="777777", action="document_cleanup_completed")
            .count()
            == 0
        )

        # Second run must remain fail-closed and still preserve the report.
        s2 = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
        assert s2["invalid_records"] == 1
        assert s2["still_pending"] == 1
        assert s2["completed"] == 0
        assert target_report.is_file()


def test_cleanup_pending_deletes_only_explicitly_authorized_reports(
    client: TestClient, settings: Settings, app
) -> None:
    from app.services import cleanup

    po = upload_and_process(client, 7, "po")
    grn = upload_and_process(client, 7, "grn")
    inv = upload_and_process(client, 7, "invoice")
    tx_id = client.post(
        "/api/transactions",
        json={"po_document_id": po, "grn_document_id": grn, "invoice_document_id": inv},
    ).json()["id"]
    run_a = client.post(f"/api/transactions/{tx_id}/reconcile").json()["run_id"]
    run_b = client.post(f"/api/transactions/{tx_id}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_a}").status_code == 200
    assert client.get(f"/api/reports/{run_b}").status_code == 200

    # Create an unrelated report that must remain untouched.
    keep_po = upload_and_process(client, 1, "po")
    keep_grn = upload_and_process(client, 1, "grn")
    keep_inv = upload_and_process(client, 1, "invoice")
    keep_tx = client.post(
        "/api/transactions",
        json={"po_document_id": keep_po, "grn_document_id": keep_grn, "invoice_document_id": keep_inv},
    ).json()["id"]
    keep_run = client.post(f"/api/transactions/{keep_tx}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{keep_run}").status_code == 200

    path_a = report_path(settings, run_a)
    path_b = report_path(settings, run_b)
    path_keep = report_path(settings, keep_run)
    assert path_a.is_file() and path_b.is_file() and path_keep.is_file()

    # Record authorizes run_a and run_b, and tries to smuggle keep_run in failed_artifacts.
    with app.state.session_factory() as sess:
        sess.add(
            AuditLog(
                entity="document",
                entity_id="555555",
                action="document_cleanup_incomplete",
                after_value={
                    "document_id": 555555,
                    "storage_key": "0" * 32 + ".pdf",
                    "affected_run_ids": [run_a, run_b],
                    "failed_artifacts": [
                        f"cached_report_run_{run_a}",
                        f"cached_report_run_{run_b}",
                        f"cached_report_run_{keep_run}",
                    ],
                },
            )
        )
        sess.commit()
        summary = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
    assert summary == {"checked": 1, "completed": 0, "still_pending": 1, "invalid_records": 1}
    assert not path_a.exists()
    assert not path_b.exists()
    assert path_keep.is_file()

    # Valid fully authorized record completes cleanly and deletes authorized report.
    run_c = client.post(f"/api/transactions/{tx_id}/reconcile").json()["run_id"]
    assert client.get(f"/api/reports/{run_c}").status_code == 200
    path_c = report_path(settings, run_c)
    assert path_c.is_file()
    with app.state.session_factory() as sess:
        sess.add(
            AuditLog(
                entity="document",
                entity_id="555556",
                action="document_cleanup_incomplete",
                after_value={
                    "document_id": 555556,
                    "storage_key": "0" * 32 + ".pdf",
                    "affected_run_ids": [run_c],
                    "failed_artifacts": [f"cached_report_run_{run_c}"],
                },
            )
        )
        sess.commit()
        ok_summary = cleanup.retry_pending_cleanups(sess, settings, app.state.storage)
        done_count = (
            sess.query(AuditLog)
            .filter_by(entity="document", entity_id="555556", action="document_cleanup_completed")
            .count()
        )
    assert ok_summary["completed"] == 1
    assert not path_c.exists()
    assert path_keep.is_file()
    assert done_count == 1
