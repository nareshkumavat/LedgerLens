"""Tests for multi-page native PDF extraction using ReportLab fixtures."""
from __future__ import annotations

from sqlalchemy import select

from app.models import Job
from app.services.extract.native_pdf import extract_native_pdf
from app.services.ingest import extract_structured
from conftest import upload_pdf  # noqa: F401
from pdf_fixtures import FIXTURES


def _structured(fixture_bytes: bytes):
    native = extract_native_pdf(fixture_bytes)
    assert native.usable is True
    structured = extract_structured(native.pages, "supplier_tax_invoice")
    return native, structured


def test_multipage_extraction_fixtures():
    for name, (builder, expected_pages, expected_count) in FIXTURES.items():
        data = builder()
        native, structured = _structured(data)
        assert structured.effective_doc_type == "supplier_tax_invoice", name
        assert structured.template in ("A", "C"), name

        rows = structured.line_items
        assert [row.page for row in rows] == expected_pages, name
        assert len(rows) == expected_count, name
        assert [row.row_index for row in rows] == list(range(expected_count)), name
        for row in rows:
            page = native.pages[row.page - 1]
            assert len(row.bbox) == 4, name
            assert 0 <= row.bbox[0] < row.bbox[2] <= page.width + 0.5, name
            assert 0 <= row.bbox[1] < row.bbox[3] <= page.height + 0.5, name
            assert row.raw.get("description") and row.raw.get("sku"), name

        fields = {item.field_name: item for item in structured.fields}
        # Header information stays on page 1 even when page 2 repeats it.
        assert fields["document_number"].page == 1, name
        assert fields["supplier_name"].page == 1, name
        assert fields["buyer_name"].page == 1, name
        assert fields["document_number"].normalised_value == "INV-FIX-001", name
        # Field names are unique (no duplicated header fields from later pages).
        names = [item.field_name for item in structured.fields]
        assert len(names) == len(set(names)), name
        # Totals come from the page that has the totals box.
        expected_total_page = 1 if name == "single_page_items" else (3 if name == "empty_or_irrelevant_page" else 2)
        assert fields["stated_total"].page == expected_total_page, name
        page = native.pages[fields["stated_total"].page - 1]
        bbox = fields["stated_total"].bbox
        assert 0 <= bbox[0] < bbox[2] <= page.width + 0.5, name
        assert 0 <= bbox[1] < bbox[3] <= page.height + 0.5, name


def test_multipage_row_order_and_values_are_stable():
    native, structured = _structured(FIXTURES["different_page_layouts"][0]())
    rows = structured.line_items
    assert [row.raw["sku"] for row in rows] == ["BR-100", "CW-200", "GV-300", "HB-400"]
    assert [row.page for row in rows] == [1, 1, 2, 2]
    assert [row.row_index for row in rows] == [0, 1, 2, 3]
    assert all(row.norm["quantity"] for row in rows)
    assert rows[0].norm["unit_price"] == "100.00"
    assert rows[2].norm["line_amount"] == "600.00"


def test_multipage_document_through_process_api(client, app):
    data = FIXTURES["continuation_pages"][0]()
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("multipage_invoice.pdf", data, "application/pdf")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]
    assert upload.json()["document_type"] == "supplier_tax_invoice"
    assert upload.json()["page_count"] == 2

    process = client.post(f"/api/documents/{doc_id}/process")
    assert process.status_code == 202
    job = client.get(f"/api/jobs/{process.json()['id']}").json()
    assert job["state"] == "completed"

    extraction = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert extraction["extraction_status"] == "extracted"
    assert extraction["extractor_version"] == "native-pdf-v1"
    assert len(extraction["line_items"]) == 4
    assert [item["page"] for item in extraction["line_items"]] == [1, 1, 2, 2]
    assert [item["row_index"] for item in extraction["line_items"]] == [0, 1, 2, 3]
    for item in extraction["line_items"]:
        assert len(item["bbox"]) == 4
        assert item["confidence"] is None
        assert item["method"] == "native"
    fields = {item["field_name"]: item for item in extraction["fields"]}
    assert fields["stated_total"]["page"] == 2
    assert fields["stated_total"]["normalised_value"] == "2360.00"
    assert fields["document_number"]["page"] == 1
    with app.state.session_factory() as session:
        assert session.scalars(select(Job)).one().state == "completed"
