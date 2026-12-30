"""Tests for native PDF extraction, provenance, processing jobs and field correction."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

import app.services.jobs as jobs_service
from app.models import AuditLog, Document, Job, Transaction
from app.services.classify import classify_text
from app.services.extract.fields import extract_header_fields
from app.services.extract.native_pdf import extract_native_pdf
from app.services.extract.tables import detect_layout, extract_table_rows
from app.services.ingest import extract_structured
from app.services.jobs import enqueue_document_processing, run_document_job
from conftest import GT_DIR, SPEC_DIR, blank_pdf_bytes, load_gt, load_spec, pdf_bytes, upload_pdf


def _iso(dd_mm_yyyy: str) -> str:
    return datetime.strptime(dd_mm_yyyy, "%d-%m-%Y").date().isoformat()


# --- Direct native extraction service tests ---------------------------------

def test_native_pdf_text_and_word_coordinates():
    native = extract_native_pdf(pdf_bytes(1, "po"))
    assert native.usable is True
    assert native.char_count > 200
    assert len(native.pages) == 1
    page = native.pages[0]
    assert page.number == 1
    assert page.width > 0 and page.height > 0
    assert "Purchase Order" in page.text
    assert "PO-2026-1001" in page.text
    assert "\f" not in page.text
    assert len(page.words) > 100
    sample = page.words[0]
    assert sample.text
    assert 0 <= sample.x0 < sample.x1 <= page.width
    assert 0 <= sample.y0 < sample.y1 <= page.height
    assert isinstance(sample.block_no, int) and isinstance(sample.line_no, int)
    # Word-level bbox of a known value is preserved.
    number_words = [w for w in page.words if w.text == "PO-2026-1001"]
    assert len(number_words) >= 1
    w = number_words[0]
    assert 0 <= w.x0 < w.x1 and 0 <= w.y0 < w.y1


def test_detect_layout_and_table_rows_on_one_template():
    for txn, key, template, expected_rows in ((1, "po", "B", 4), (1, "grn", "C", 4), (1, "invoice", "A", 4)):
        native = extract_native_pdf(pdf_bytes(txn, key))
        from app.services.extract.native_pdf import fragments_from_page

        layout = detect_layout(fragments_from_page(native.pages[0]))
        assert layout is not None
        assert layout.template == template
        rows = extract_table_rows(native.pages[0], layout)
        assert len(rows) == expected_rows
        for row in rows:
            assert row.page == 1
            assert len(row.bbox) == 4
            assert row.raw.get("description")


def test_field_and_line_item_extraction_on_all_88_synthetic_pdfs():
    """All results here are measurements on this project's synthetic data."""
    checked = 0
    templates_seen = set()
    for gt_path in sorted(GT_DIR.glob("txn_*.json")):
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        txn_no = int(gt["transaction_id"].split("-")[1])
        spec = load_spec(txn_no)
        for key in ("po", "grn", "invoice"):
            doc_gt = gt["expected_documents"][key]
            if not doc_gt["present"]:
                continue
            native = extract_native_pdf(pdf_bytes(txn_no, key))
            assert native.usable, doc_gt["file"]
            page = native.pages[0]
            classification = classify_text(page.text)
            assert classification.document_type == doc_gt["doc_type"], doc_gt["file"]

            structured = extract_structured(native.pages, doc_gt["doc_type"])
            assert structured.effective_doc_type == doc_gt["doc_type"]
            checked += 1
            headers = gt["expected_header_fields"][key]

            fields = {item.field_name: item for item in structured.fields}
            for item in structured.fields:
                assert item.page == 1
                assert item.validation_flags == [] or item.validation_flags
                bbox = item.bbox
                assert len(bbox) == 4
                assert 0 <= bbox[0] < bbox[2] <= page.width + 0.5
                assert 0 <= bbox[1] < bbox[3] <= page.height + 0.5

            number = fields["document_number"]
            assert number.normalised_value == headers["document_number"]
            assert number.raw_value == headers["document_number"]
            date_field = fields["document_date"]
            assert date_field.raw_value == headers["document_date"]
            assert date_field.normalised_value == headers["document_date_iso"]
            assert fields["currency"].normalised_value == headers["currency"]
            assert fields["supplier_name"].normalised_value == headers["supplier_name"]
            assert fields["supplier_gstin"].normalised_value == headers["supplier_gstin"]
            assert fields["buyer_name"].normalised_value == headers["buyer_name"]
            assert fields["buyer_gstin"].normalised_value == headers["buyer_gstin"]

            if key == "po":
                delivery = fields["delivery_date"]
                assert delivery.raw_value == headers["delivery_date"]
                assert delivery.normalised_value == _iso(headers["delivery_date"])
            elif key == "grn":
                assert fields["po_reference"].normalised_value == headers["po_reference"]
                assert fields["received_by"].normalised_value == headers["received_by"]
            else:
                assert fields["po_reference"].normalised_value == headers["po_reference"]
                grn_ref = fields["grn_reference"]
                if headers["grn_reference"] is None:
                    assert grn_ref.raw_value == "Not available"
                    assert grn_ref.normalised_value is None
                    assert "value_not_available" in grn_ref.validation_flags
                else:
                    assert grn_ref.normalised_value == headers["grn_reference"]
                assert fields["place_of_supply"].normalised_value == headers["place_of_supply"]

            stated = spec["documents"][key]["stated_totals"]
            assert fields["taxable_subtotal"].normalised_value == stated["subtotal"]
            for tax_name, tax_value in stated["taxes"].items():
                assert fields[tax_name].normalised_value == tax_value
            assert fields["stated_total"].normalised_value == doc_gt["stated_total"]
            for field_name in ("taxable_subtotal", "stated_total"):
                assert fields[field_name].raw_value != fields[field_name].normalised_value or "," not in fields[field_name].raw_value

            expected_lines = gt["expected_line_items"][key]
            rows = structured.line_items
            assert len(rows) == len(expected_lines), doc_gt["file"]
            if rows:
                assert structured.template in ("A", "B", "C")
                templates_seen.add((structured.template, doc_gt["doc_type"]))
            for index, (row, want) in enumerate(zip(rows, expected_lines)):
                assert row.row_index == index
                assert row.page == 1
                assert len(row.bbox) == 4
                assert 0 <= row.bbox[0] < row.bbox[2] <= page.width + 0.5
                assert 0 <= row.bbox[1] < row.bbox[3] <= page.height + 0.5
                assert row.validation_flags == []
                if "sku" in row.raw:
                    assert (row.raw["sku"] or None) == want["sku"], (doc_gt["file"], index, row.raw)
                assert row.raw["description"] == want["description"]
                assert row.raw["unit"] == want["unit"]
                assert row.norm["unit_price"] == want["unit_price"]
                assert row.norm["line_amount"] == want["line_amount"]
                for qty_field in ("quantity", "ordered_qty", "received_qty", "accepted_qty", "rejected_qty"):
                    if qty_field in row.raw:
                        assert row.norm[qty_field] == want[qty_field], (doc_gt["file"], index, qty_field)
                if "tax_rate" in row.raw:
                    assert row.norm["tax_rate"] == want["tax_rate"]
            # Totals box text is not extracted as a line item.
            assert all(row.raw.get("description") not in ("Taxable Subtotal (INR)", "Total (INR)") for row in rows)

    assert checked == 88
    assert templates_seen == {
        (template, doc_type)
        for template in ("A", "B", "C")
        for doc_type in ("purchase_order", "goods_received_note", "supplier_tax_invoice")
    }


# --- Processing job and API tests --------------------------------------------

def test_process_api_returns_job_and_extraction(client, settings):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    job_body = response.json()
    assert job_body["state"] == "queued"
    assert job_body["attempts"] == 0
    job_id = job_body["id"]

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["state"] == "completed"
    assert job["attempts"] == 1
    assert job["last_error"] is None
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert job["processing_status"] == "awaiting_review"
    assert job["reconciliation_status"] is None

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "awaiting_review"
    assert doc["extraction_status"] == "extracted"
    assert doc["extractor_version"] == "native-pdf-v1"
    assert doc["needs_ocr"] is False
    assert doc["error_message"] is None
    assert doc["page_count"] == 1
    assert doc["document_type"] == "supplier_tax_invoice"

    extraction = client.get(f"/api/documents/{doc_id}/extraction")
    assert extraction.status_code == 200
    body = extraction.json()
    assert body["processing_status"] == "awaiting_review"
    assert body["reconciliation_status"] is None
    assert body["extraction_status"] == "extracted"
    assert body["extractor_version"] == "native-pdf-v1"
    assert body["extraction_method"] == "native"
    fields = {item["field_name"]: item for item in body["fields"]}
    number = fields["document_number"]
    assert number["raw_value"] == "CDH/2026-27/001"
    assert number["normalised_value"] == "CDH/2026-27/001"
    assert number["corrected_value"] is None
    assert number["method"] == "native"
    assert number["confidence"] is None
    assert number["page"] == 1
    assert len(number["bbox"]) == 4
    assert "Invoice No." in number["source_text"]
    assert fields["document_date"]["raw_value"] == "24-11-2026"
    assert fields["document_date"]["normalised_value"] == "2026-11-24"
    assert fields["stated_total"]["raw_value"] == "43,317.80"
    assert fields["stated_total"]["normalised_value"] == "43317.80"
    assert fields["cgst"]["normalised_value"] == "3303.90"
    assert fields["sgst"]["normalised_value"] == "3303.90"
    assert fields["place_of_supply"]["normalised_value"] == "Tamil Nadu (33)"

    items = body["line_items"]
    assert len(items) == 4
    assert items[0]["description_raw"] == "Lubricant Grease Cartridge"
    assert items[0]["quantity_norm"] == "6"
    assert items[0]["unit_price_norm"] == "480.00"
    assert items[0]["line_amount_norm"] == "2880.00"
    for item in items:
        assert item["confidence"] is None
        assert item["method"] == "native"
        assert item["page"] == 1
        assert len(item["bbox"]) == 4
        assert item["quantity_corrected"] is None
        assert item["description_corrected"] is None

    # No absolute filesystem paths or storage keys leak in API responses.
    for payload in (job, doc, body):
        text = json.dumps(payload)
        assert str(settings.data_dir) not in text
        assert "storage_key" not in text
        assert "uploads" not in text


def test_missing_native_text_pdf_is_marked_requires_ocr(client_factory, blank_pdf_bytes):
    client, _settings, _app = client_factory(ocr_enabled=False)
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("blank.pdf", blank_pdf_bytes, "application/pdf")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]
    assert upload.json()["document_type"] == "unknown"

    process = client.post(f"/api/documents/{doc_id}/process")
    assert process.status_code == 202
    job = client.get(f"/api/jobs/{process.json()['id']}").json()
    assert job["state"] == "failed"
    assert "OCR" in job["last_error"]
    assert job["processing_status"] == "failed"

    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "failed"
    assert doc["extraction_status"] == "requires_ocr"
    assert doc["needs_ocr"] is True
    assert "OCR" in doc["error_message"]

    extraction = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert extraction["extraction_status"] == "requires_ocr"
    assert extraction["needs_ocr"] is True
    assert extraction["fields"] == []
    assert extraction["line_items"] == []
    assert extraction["error_message"]


def test_image_processing_requires_ocr(client_factory, png_bytes):
    client, _settings, _app = client_factory(ocr_enabled=False)
    doc_id = client.post(
        "/api/documents/upload",
        files={"file": ("scan.png", png_bytes, "image/png")},
    ).json()["id"]
    process = client.post(f"/api/documents/{doc_id}/process")
    assert process.status_code == 202
    job = client.get(f"/api/jobs/{process.json()['id']}").json()
    assert job["state"] == "failed"
    assert "OCR" in job["last_error"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "failed"
    assert doc["extraction_status"] == "requires_ocr"
    assert doc["needs_ocr"] is True
    assert doc["extractor_version"] is None


# --- Field correction API tests ----------------------------------------------

def test_field_correction_preserves_original_values_and_writes_audit(client, app):
    doc_id = upload_pdf(client, 1, "invoice").json()["id"]
    assert client.post(f"/api/documents/{doc_id}/process").status_code == 202

    before = client.get(f"/api/documents/{doc_id}/extraction").json()
    fields_before = {item["field_name"]: item for item in before["fields"]}
    original = fields_before["supplier_name"]
    assert original["raw_value"] == "Cauvery Demo Hardware Distributors"
    assert original["normalised_value"] == "Cauvery Demo Hardware Distributors"
    assert original["corrected_value"] is None

    patch = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [{"field_name": "supplier_name", "corrected_value": "Corrected Demo Supplier"}],
            "reason": "Checked against PO",
        },
    )
    assert patch.status_code == 200
    after = patch.json()
    field = {item["field_name"]: item for item in after["fields"]}["supplier_name"]
    assert field["raw_value"] == original["raw_value"]
    assert field["normalised_value"] == original["normalised_value"]
    assert field["corrected_value"] == "Corrected Demo Supplier"
    assert field["corrected_by"] == "Local user"
    assert field["corrected_at"] is not None
    assert field["confidence"] is None
    assert field["page"] == 1 and field["bbox"] == original["bbox"]

    # Persisted and audited.
    fetched = client.get(f"/api/documents/{doc_id}/extraction").json()
    assert {item["field_name"]: item for item in fetched["fields"]}["supplier_name"]["corrected_value"] == "Corrected Demo Supplier"
    with app.state.session_factory() as session:
        field_id = field["id"]
        audit = session.scalars(
            select(AuditLog).where(
                AuditLog.entity == "extracted_field",
                AuditLog.entity_id == str(field_id),
                AuditLog.action == "extracted_field_corrected",
            )
        ).one()
        assert audit.before_value["raw_value"] == "Cauvery Demo Hardware Distributors"
        assert audit.before_value["corrected_value"] is None
        assert audit.after_value["corrected_value"] == "Corrected Demo Supplier"
        assert audit.reason == "Checked against PO"
        assert audit.actor == "Local user"

    # Line item corrections keep raw and normalised values separately.
    item = before["line_items"][0]
    item_patch = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "line_items": [{"id": item["id"], "quantity": "40", "unit_price": "500.5"}],
            "reason": "Manual row check",
        },
    )
    assert item_patch.status_code == 200
    changed = {row["id"]: row for row in item_patch.json()["line_items"]}[item["id"]]
    assert changed["quantity_raw"] == item["quantity_raw"]
    assert changed["quantity_norm"] == item["quantity_norm"] == "6"
    assert changed["quantity_corrected"] == "40"
    assert changed["unit_price_norm"] == item["unit_price_norm"] == "480.00"
    assert changed["unit_price_corrected"] == "500.50"
    assert changed["description_raw"] == item["description_raw"]
    assert changed["corrected_by"] == "Local user"
    assert changed["corrected_at"] is not None

    with app.state.session_factory() as session:
        actions = session.scalars(
            select(AuditLog).where(AuditLog.entity == "line_item", AuditLog.entity_id == str(item["id"]))
        ).all()
        assert sorted(a.after_value["field"] for a in actions) == ["quantity", "unit_price"]
        assert all(a.action == "line_item_corrected" and a.actor == "Local user" for a in actions)

    # Clearing a correction removes the correction but keeps original values.
    cleared = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"fields": [{"field_name": "supplier_name", "corrected_value": None}]},
    )
    assert cleared.status_code == 200
    field = {row["field_name"]: row for row in cleared.json()["fields"]}["supplier_name"]
    assert field["corrected_value"] is None
    assert field["corrected_by"] is None
    assert field["corrected_at"] is None
    assert field["raw_value"] == "Cauvery Demo Hardware Distributors"


def test_field_correction_validation_errors(client):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    client.post(f"/api/documents/{doc_id}/process")
    extraction = client.get(f"/api/documents/{doc_id}/extraction").json()
    item_id = extraction["line_items"][0]["id"]

    unknown_field = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"fields": [{"field_name": "not_a_field", "corrected_value": "x"}]},
    )
    assert unknown_field.status_code == 404
    assert unknown_field.json()["error"]["code"] == "field_not_found"

    unknown_item = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"line_items": [{"id": 999999, "quantity": "1"}]},
    )
    assert unknown_item.status_code == 404
    assert unknown_item.json()["error"]["code"] == "line_item_not_found"

    bad_number = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"line_items": [{"id": item_id, "unit_price": "not-money"}]},
    )
    assert bad_number.status_code == 422
    assert bad_number.json()["error"]["code"] == "invalid_correction"
    assert client.get("/api/documents/9999/extraction").status_code == 404


# --- Job transitions and duplicate processing prevention ---------------------

def test_job_status_transitions_and_duplicate_prevention(client, settings, app, monkeypatch):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    storage = app.state.storage

    with factory() as session:
        job, created = enqueue_document_processing(session, doc_id)
        assert created is True
        assert job.state == "queued"
        again, created_again = enqueue_document_processing(session, doc_id)
        assert created_again is False
        assert again.id == job.id
        count = session.scalar(select(func.count()).select_from(Job))
        assert count == 1
        job_id = job.id

    # Observe the persisted running state during processing.
    observed = {}

    def fake_process(session, settings_, storage_, document_id):
        with factory() as check:
            current = check.get(Job, job_id)
            observed["state"] = current.state
            observed["attempts"] = current.attempts
        return {"ok": False, "error": "Simulated extraction failure."}

    monkeypatch.setattr(jobs_service, "process_document", fake_process)
    run_document_job(factory, settings, storage, job_id)

    assert observed == {"state": "running", "attempts": 1}
    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "failed"
        assert job.attempts == 1
        assert job.last_error == "Simulated extraction failure."
        assert job.started_at is not None and job.finished_at is not None
        doc = session.get(Document, doc_id)
        assert doc.status == "failed"
        assert doc.error_message == "Simulated extraction failure."

    # A new run after a terminal state is allowed (retry path) and completes.
    monkeypatch.undo()
    doc2_id = upload_pdf(client, 1, "grn").json()["id"]
    with factory() as session:
        job2, created = enqueue_document_processing(session, doc2_id)
        assert created is True
        job2_id = job2.id
    run_document_job(factory, settings, storage, job2_id)
    with factory() as session:
        job2 = session.get(Job, job2_id)
        assert job2.state == "completed"
        assert job2.attempts == 1
        assert job2.last_error is None
        doc2 = session.get(Document, doc2_id)
        assert doc2.status == "awaiting_review"
        assert doc2.extraction_status == "extracted"
    api_job = client.get(f"/api/jobs/{job2_id}").json()
    assert api_job["state"] == "completed"
    assert api_job["processing_status"] == "awaiting_review"
    assert api_job["reconciliation_status"] is None


def test_process_route_reuses_active_job(client, settings, app):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    with factory() as session:
        job, created = enqueue_document_processing(session, doc_id)
        assert created is True
        existing_id = job.id

    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    assert response.json()["id"] == existing_id
    assert response.json()["state"] == "queued"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 1
        assert session.get(Job, existing_id).state == "queued"
        assert session.get(Document, doc_id).status == "uploaded"


def test_missing_stored_file_fails_job_cleanly(client, settings, app):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    with factory() as session:
        doc = session.get(Document, doc_id)
        storage_key = doc.storage_key
        job, _ = enqueue_document_processing(session, doc_id)
        job_id = job.id
    (settings.uploads_dir / storage_key).unlink()
    run_document_job(factory, settings, app.state.storage, job_id)
    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "failed"
        assert job.last_error == "The stored file is missing."
        doc = session.get(Document, doc_id)
        assert doc.status == "failed"
        assert doc.extraction_status == "failed"
        assert doc.error_message == "The stored file is missing."
    job_api = client.get(f"/api/jobs/{job_id}").json()
    assert job_api["state"] == "failed"
    assert job_api["processing_status"] == "failed"
    assert job_api["last_error"] == "The stored file is missing."
    assert str(settings.data_dir) not in json.dumps(job_api)
    assert client.get("/api/jobs/999999").status_code == 404


def test_job_api_separates_processing_and_reconciliation_status(client, app):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    with app.state.session_factory() as session:
        transaction = Transaction(status="Needs review", supplier_name="Cauvery Demo Hardware Distributors")
        session.add(transaction)
        session.flush()
        doc = session.get(Document, doc_id)
        doc.transaction_id = transaction.id
        session.commit()
        transaction_id = transaction.id

    process = client.post(f"/api/documents/{doc_id}/process")
    assert process.status_code == 202
    job_id = process.json()["id"]
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["processing_status"] == "awaiting_review"
    assert job["reconciliation_status"] == "Needs review"
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["processing_status"] == "awaiting_review"
    assert doc["reconciliation_status"] == "Needs review"
    assert doc["transaction_id"] == transaction_id
    # Processing status vocabulary and reconciliation status vocabulary stay distinct.
    assert doc["processing_status"] in {
        "uploaded", "validating", "extracting", "awaiting_review",
        "ready_to_reconcile", "reconciling", "completed", "failed",
    }
    assert doc["reconciliation_status"] in {"Matched", "Discrepancy", "Needs review", "Incomplete"}
