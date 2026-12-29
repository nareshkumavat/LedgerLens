"""Regression tests for Phase 1B.2: duplicate-invoice detection integrity."""
from __future__ import annotations

from app.models import Document
import app.services.ingest as ingest_service
from conftest import upload_and_process, upload_pdf


def _process(client, doc_id: int) -> dict:
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    job = client.get(f"/api/jobs/{response.json()['id']}").json()
    assert job["state"] == "completed"
    return client.get(f"/api/documents/{doc_id}/extraction").json()


def _create_and_reconcile(client, po_id: int, grn_id: int, inv_id: int, ref: str) -> dict:
    created = client.post(
        "/api/transactions",
        json={
            "po_document_id": po_id,
            "grn_document_id": grn_id,
            "invoice_document_id": inv_id,
            "reference": ref,
        },
    )
    assert created.status_code == 201, created.text
    tid = created.json()["id"]
    result = client.post(f"/api/transactions/{tid}/reconcile")
    assert result.status_code == 200, result.text
    return result.json()


def _header_value(client, doc_id: int, field_name: str) -> str:
    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    field = next(f for f in ext["fields"] if f["field_name"] == field_name)
    return field["corrected_value"] or field["normalised_value"] or field["raw_value"]


def _patch_header(client, doc_id: int, **updates: str | None) -> None:
    resp = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={
            "fields": [
                {"field_name": name, "corrected_value": value}
                for name, value in updates.items()
            ]
        },
    )
    assert resp.status_code == 200, resp.text


def test_current_invoice_corrected_to_match_earlier_is_flagged_with_effective_display(client):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    _create_and_reconcile(client, po1, grn1, inv1, "DUP-BASE-1")

    inv1_num = _header_value(client, inv1, "document_number")
    inv1_gstin = _header_value(client, inv1, "supplier_gstin")

    po2 = upload_and_process(client, 2, "po")
    grn2 = upload_and_process(client, 2, "grn")
    inv2 = upload_and_process(client, 2, "invoice")
    _patch_header(
        client,
        inv2,
        document_number=f" {inv1_num.lower()} ",
        supplier_gstin=inv1_gstin.lower(),
        document_date="09-09-2026",
    )

    body = _create_and_reconcile(client, po2, grn2, inv2, "DUP-CUR-2")
    dup_findings = [f for f in body["findings"] if f["rule_id"] == "potential_duplicate_invoice"]
    assert len(dup_findings) == 1
    compared = dup_findings[0]["compared_values"]
    assert compared["duplicate_of_transaction"] == "DUP-BASE-1"
    assert compared["invoice_number"] == inv1_num.lower()
    assert compared["invoice_date"] == "09-09-2026"
    assert compared["supplier_gstin"] == inv1_gstin


def test_earlier_invoice_corrected_to_match_later_is_flagged(client):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    _create_and_reconcile(client, po1, grn1, inv1, "DUP-EARLIER-1")

    po2 = upload_and_process(client, 2, "po")
    grn2 = upload_and_process(client, 2, "grn")
    inv2 = upload_and_process(client, 2, "invoice")
    inv2_num = _header_value(client, inv2, "document_number")
    inv2_gstin = _header_value(client, inv2, "supplier_gstin")

    _patch_header(client, inv1, document_number=inv2_num, supplier_gstin=inv2_gstin)

    body = _create_and_reconcile(client, po2, grn2, inv2, "DUP-LATER-2")
    dup_findings = [f for f in body["findings"] if f["rule_id"] == "potential_duplicate_invoice"]
    assert len(dup_findings) == 1
    assert dup_findings[0]["compared_values"]["duplicate_of_transaction"] == "DUP-EARLIER-1"


def test_duplicate_invoice_corrected_to_unique_number_clears_alert(client):
    po25 = upload_and_process(client, 25, "po")
    grn25 = upload_and_process(client, 25, "grn")
    inv25 = upload_and_process(client, 25, "invoice")
    _create_and_reconcile(client, po25, grn25, inv25, "TXN-0025")

    po26 = upload_and_process(client, 26, "po")
    grn26 = upload_and_process(client, 26, "grn")
    inv26 = upload_and_process(client, 26, "invoice")

    # Ordinary uncorrected duplicate still triggers as before.
    uncorrected = _create_and_reconcile(client, po26, grn26, inv26, "TXN-0026")
    assert [f["rule_id"] for f in uncorrected["findings"]] == ["potential_duplicate_invoice"]

    # Correcting the duplicate invoice number to a unique value clears the alert.
    _patch_header(client, inv26, document_number="UNIQUE-INV-9999")
    tid26 = uncorrected["transaction"]["id"]
    corrected = client.post(f"/api/transactions/{tid26}/reconcile").json()
    assert [f["rule_id"] for f in corrected["findings"]] == []
    assert corrected["status"] == "Matched"


def test_supplier_gstin_corrected_to_match_earlier_invoice_is_flagged(client):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    _create_and_reconcile(client, po1, grn1, inv1, "GSTIN-1")

    inv1_num = _header_value(client, inv1, "document_number")
    inv1_gstin = _header_value(client, inv1, "supplier_gstin")

    # Use a different supplier's invoice, correct number first (no match yet), then GSTIN (match!).
    po25 = upload_and_process(client, 25, "po")
    grn25 = upload_and_process(client, 25, "grn")
    inv25 = upload_and_process(client, 25, "invoice")
    _patch_header(client, inv25, document_number=inv1_num)
    created = client.post(
        "/api/transactions",
        json={
            "po_document_id": po25,
            "grn_document_id": grn25,
            "invoice_document_id": inv25,
            "reference": "GSTIN-2",
        },
    ).json()
    tid = created["id"]
    before = client.post(f"/api/transactions/{tid}/reconcile").json()
    assert "potential_duplicate_invoice" not in [f["rule_id"] for f in before["findings"]]

    _patch_header(client, inv25, supplier_gstin=inv1_gstin)
    after = client.post(f"/api/transactions/{tid}/reconcile").json()
    assert "potential_duplicate_invoice" in [f["rule_id"] for f in after["findings"]]


def test_corrected_lookup_columns_survive_reprocess_and_respect_conflict_resolution(
    client, app, monkeypatch
):
    doc_id = upload_pdf(client, 26, "invoice").json()["id"]
    _process(client, doc_id)
    original_num = _header_value(client, doc_id, "document_number")
    _patch_header(client, doc_id, document_number="USER-FIXED-77")

    # Reprocessing same file keeps corrected lookup columns.
    _process(client, doc_id)
    with app.state.session_factory() as session:
        doc = session.get(Document, doc_id)
        assert doc.document_number == "USER-FIXED-77"
        assert doc.document_number_norm == "USERFIXED77"

    # Reprocessing changed extraction raises conflict and keeps corrected lookup columns.
    real_extract = ingest_service.extract_structured

    def changed_extract(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field in result.fields:
            if field.field_name == "document_number":
                field.raw_value = "NEW-PDF-88"
                field.normalised_value = "NEW-PDF-88"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", changed_extract)
    reprocessed = _process(client, doc_id)
    num_field = next(f for f in reprocessed["fields"] if f["field_name"] == "document_number")
    assert "correction_conflict" in (num_field["validation_flags"] or [])
    with app.state.session_factory() as session:
        doc = session.get(Document, doc_id)
        assert doc.document_number == "USER-FIXED-77"
        assert doc.document_number_norm == "USERFIXED77"

    # keep_correction preserves corrected lookup columns.
    kept = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "field",
            "field_name": "document_number",
            "decision": "keep_correction",
            "reason": "Checked scan",
        },
    )
    assert kept.status_code == 200
    with app.state.session_factory() as session:
        doc = session.get(Document, doc_id)
        assert doc.document_number == "USER-FIXED-77"
        assert doc.document_number_norm == "USERFIXED77"

    # New differing extraction -> accept_extraction restores lookup columns to extracted value.
    def changed_extract_2(pages, doc_type):
        result = real_extract(pages, doc_type)
        for field in result.fields:
            if field.field_name == "document_number":
                field.raw_value = "FINAL-PDF-99"
                field.normalised_value = "FINAL-PDF-99"
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", changed_extract_2)
    _process(client, doc_id)
    accepted = client.post(
        f"/api/documents/{doc_id}/conflicts/resolve",
        json={
            "target": "field",
            "field_name": "document_number",
            "decision": "accept_extraction",
            "reason": "Use new PDF value",
        },
    )
    assert accepted.status_code == 200
    with app.state.session_factory() as session:
        doc = session.get(Document, doc_id)
        assert doc.document_number == "FINAL-PDF-99"
        assert doc.document_number_norm == "FINALPDF99"
    assert original_num != "FINAL-PDF-99"


def test_stale_denormalised_lookup_columns_are_handled_correctly(client, app):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    _create_and_reconcile(client, po1, grn1, inv1, "STALE-1")

    po2 = upload_and_process(client, 2, "po")
    grn2 = upload_and_process(client, 2, "grn")
    inv2 = upload_and_process(client, 2, "invoice")
    inv2_num = _header_value(client, inv2, "document_number")
    inv2_gstin = _header_value(client, inv2, "supplier_gstin")

    # Simulate a pre-Phase-1B.2 database where inv1 has corrected_value matching inv2,
    # but its denormalised Document columns remained stale.
    with app.state.session_factory() as session:
        for field in session.get(Document, inv1).extracted_fields:
            if field.field_name == "document_number":
                field.corrected_value = inv2_num
            elif field.field_name == "supplier_gstin":
                field.corrected_value = inv2_gstin
        doc1 = session.get(Document, inv1)
        doc1.document_number = "STALE-OLD-NUM"
        doc1.document_number_norm = "STALEOLDNUM"
        doc1.supplier_identifier = "STALEGSTIN"
        session.commit()

    body = _create_and_reconcile(client, po2, grn2, inv2, "STALE-2")
    dup_findings = [f for f in body["findings"] if f["rule_id"] == "potential_duplicate_invoice"]
    assert len(dup_findings) == 1
    assert dup_findings[0]["compared_values"]["duplicate_of_transaction"] == "STALE-1"

    # Also simulate stale false-positive columns on a duplicate copy corrected to a unique value.
    po25 = upload_and_process(client, 25, "po")
    grn25 = upload_and_process(client, 25, "grn")
    inv25 = upload_and_process(client, 25, "invoice")
    _create_and_reconcile(client, po25, grn25, inv25, "STALE-25")

    po26 = upload_and_process(client, 26, "po")
    grn26 = upload_and_process(client, 26, "grn")
    inv26 = upload_and_process(client, 26, "invoice")
    with app.state.session_factory() as session:
        doc26 = session.get(Document, inv26)
        for field in doc26.extracted_fields:
            if field.field_name == "document_number":
                field.corrected_value = "STALE-UNIQUE-777"
        # Leave denormalised columns pointing at txn_0025's number (stale!).
        session.commit()

    body26 = _create_and_reconcile(client, po26, grn26, inv26, "STALE-26")
    assert "potential_duplicate_invoice" not in [f["rule_id"] for f in body26["findings"]]


def test_reprocess_clears_stale_lookup_columns_when_fields_disappear(client, app, monkeypatch):
    po25 = upload_and_process(client, 25, "po")
    grn25 = upload_and_process(client, 25, "grn")
    inv25 = upload_and_process(client, 25, "invoice")
    _create_and_reconcile(client, po25, grn25, inv25, "REM-25")

    po26 = upload_and_process(client, 26, "po")
    grn26 = upload_and_process(client, 26, "grn")
    inv26 = upload_and_process(client, 26, "invoice")
    uncorrected = _create_and_reconcile(client, po26, grn26, inv26, "REM-26")
    tid26 = uncorrected["transaction"]["id"]
    assert [f["rule_id"] for f in uncorrected["findings"]] == ["potential_duplicate_invoice"]

    real_extract = ingest_service.extract_structured

    def without_number(pages, doc_type):
        result = real_extract(pages, doc_type)
        result.fields = [f for f in result.fields if f.field_name != "document_number"]
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", without_number)
    _process(client, inv25)

    with app.state.session_factory() as session:
        doc25 = session.get(Document, inv25)
        assert doc25.document_number is None
        assert doc25.document_number_norm is None
        assert doc25.supplier_identifier is not None

    after_num_removed = client.post(f"/api/transactions/{tid26}/reconcile").json()
    assert "potential_duplicate_invoice" not in [f["rule_id"] for f in after_num_removed["findings"]]

    # Removing both uncorrected fields clears all three denormalised columns.
    def without_both(pages, doc_type):
        result = real_extract(pages, doc_type)
        result.fields = [
            f for f in result.fields if f.field_name not in ("document_number", "supplier_gstin")
        ]
        return result

    monkeypatch.setattr(ingest_service, "extract_structured", without_both)
    _process(client, inv25)
    with app.state.session_factory() as session:
        doc25 = session.get(Document, inv25)
        assert doc25.document_number is None
        assert doc25.document_number_norm is None
        assert doc25.supplier_identifier is None

    # A user correction on a missing source field stays preserved while an
    # uncorrected missing field is cleared.
    _patch_header(client, inv26, document_number="KEEP-CORR-1")
    reprocessed26 = _process(client, inv26)
    num_field = next(f for f in reprocessed26["fields"] if f["field_name"] == "document_number")
    assert num_field["corrected_value"] == "KEEP-CORR-1"
    assert "correction_source_missing" in (num_field["validation_flags"] or [])
    with app.state.session_factory() as session:
        doc26 = session.get(Document, inv26)
        assert doc26.document_number == "KEEP-CORR-1"
        assert doc26.document_number_norm == "KEEPCORR1"
        assert doc26.supplier_identifier is None


def test_correcting_unrelated_header_field_preserves_existing_lookup_columns(client, app):
    inv1 = upload_and_process(client, 1, "invoice")
    with app.state.session_factory() as session:
        doc1 = session.get(Document, inv1)
        doc1.extracted_fields = [
            f
            for f in doc1.extracted_fields
            if f.field_name not in ("document_number", "supplier_gstin")
        ]
        doc1.document_number = "LEGACY-DOC-1"
        doc1.document_number_norm = "LEGACYDOC1"
        doc1.supplier_identifier = "24LEGACY0000A1Z5"
        session.commit()

    _patch_header(client, inv1, supplier_name="Updated Supplier Name")
    with app.state.session_factory() as session:
        doc1 = session.get(Document, inv1)
        assert doc1.document_number == "LEGACY-DOC-1"
        assert doc1.document_number_norm == "LEGACYDOC1"
        assert doc1.supplier_identifier == "24LEGACY0000A1Z5"


def test_stale_historical_document_with_null_corrected_value_is_still_found(client, app):
    po1 = upload_and_process(client, 1, "po")
    grn1 = upload_and_process(client, 1, "grn")
    inv1 = upload_and_process(client, 1, "invoice")
    _create_and_reconcile(client, po1, grn1, inv1, "HIST-1")

    po2 = upload_and_process(client, 2, "po")
    grn2 = upload_and_process(client, 2, "grn")
    inv2 = upload_and_process(client, 2, "invoice")
    inv2_num = _header_value(client, inv2, "document_number")
    inv2_gstin = _header_value(client, inv2, "supplier_gstin")

    # Simulate a pre-Phase-1B.2 invoice whose correction was cleared (NULL) while
    # denormalised lookup columns stayed stale and do not match inv2.
    with app.state.session_factory() as session:
        doc1 = session.get(Document, inv1)
        for field in doc1.extracted_fields:
            if field.field_name == "document_number":
                field.corrected_value = None
                field.raw_value = inv2_num
                field.normalised_value = inv2_num
            elif field.field_name == "supplier_gstin":
                field.corrected_value = None
                field.raw_value = inv2_gstin
                field.normalised_value = inv2_gstin
        doc1.document_number = "STALE-OLD-99"
        doc1.document_number_norm = "STALEOLD99"
        doc1.supplier_identifier = "STALEGSTIN99"
        session.commit()

    body = _create_and_reconcile(client, po2, grn2, inv2, "HIST-2")
    dup_findings = [f for f in body["findings"] if f["rule_id"] == "potential_duplicate_invoice"]
    assert len(dup_findings) == 1
    assert dup_findings[0]["compared_values"]["duplicate_of_transaction"] == "HIST-1"

    # Also verify stale false-positive protection when corrected_value is NULL.
    po25 = upload_and_process(client, 25, "po")
    grn25 = upload_and_process(client, 25, "grn")
    inv25 = upload_and_process(client, 25, "invoice")
    _create_and_reconcile(client, po25, grn25, inv25, "HIST-FP-25")

    po26 = upload_and_process(client, 26, "po")
    grn26 = upload_and_process(client, 26, "grn")
    inv26 = upload_and_process(client, 26, "invoice")
    with app.state.session_factory() as session:
        doc26 = session.get(Document, inv26)
        for field in doc26.extracted_fields:
            if field.field_name == "document_number":
                field.corrected_value = None
                field.raw_value = "UNIQUE-CLEARED-888"
                field.normalised_value = "UNIQUECLEARED888"
        # Denormalised columns still match inv25 (stale!).
        session.commit()

    body26 = _create_and_reconcile(client, po26, grn26, inv26, "HIST-FP-26")
    assert "potential_duplicate_invoice" not in [f["rule_id"] for f in body26["findings"]]
