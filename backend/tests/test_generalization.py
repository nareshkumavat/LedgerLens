"""Phase 3.3 generalization & evaluation regression tests across diverse layout families.

All documents are generated deterministically in memory by tools/eval_corpus_gen.py
(synthetic, independently designed layout families with Decimal ground truth).
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = PROJECT_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import eval_corpus_gen as gen  # noqa: E402
from app.config import Settings  # noqa: E402
from app.services.extract.native_pdf import PageText, Word  # noqa: E402
from app.services.extract.ocr import OcrRunResult, is_ocr_available  # noqa: E402
from app.utils.money import normalize_money, parse_date_flexible, strip_currency_prefix  # noqa: E402

OCR_INSTALLED = is_ocr_available(Settings())


def _upload_and_process(client, filename: str, data: bytes, media_type: str) -> tuple[int, dict]:
    up = client.post(
        "/api/documents/upload",
        files={"file": (filename, data, media_type)},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]
    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 202, proc.text
    job = client.get(f"/api/jobs/{proc.json()['id']}").json()
    assert job["state"] == "completed", job
    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    return doc_id, ext


def _fields_map(ext: dict) -> dict[str, dict]:
    return {f["field_name"]: f for f in ext["fields"]}


# --- 1. Multi-format dates & Indian money normalization ----------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("14-11-2026", "2026-11-14"),
        ("14/11/2026", "2026-11-14"),
        ("12.11.2026", "2026-11-12"),
        ("2026-11-29", "2026-11-29"),
        ("08 Nov 2026", "2026-11-08"),
        ("05-Dec-2026", "2026-12-05"),
        ("08Nov 2026", "2026-11-08"),
        ("20Nov2026", "2026-11-20"),
        ("31/02/2026", None),
        ("04/05/26", None),
        ("not-a-date", None),
    ],
)
def test_parse_date_flexible(raw, expected):
    assert parse_date_flexible(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Rs. 1,25,000.00", "125000.00"),
        ("₹1,04,500.00", "104500.00"),
        ("INR 64,350.00", "64350.00"),
        ("1,234,567.89", "1234567.89"),
    ],
)
def test_indian_grouping_and_currency_prefixes(raw, expected):
    assert normalize_money(strip_currency_prefix(raw), "stated_total") == expected


# --- 2. DEV layout families (D1 - D4) ---------------------------------------


def test_d1_gst_boxed_invoice_native_with_discounts_freight_and_multiline(client):
    pdf, gt = gen.build_d1_gst_boxed_invoice()
    doc_id, ext = _upload_and_process(client, "d1.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "supplier_tax_invoice"
    assert ext["extraction_method"] == "native"

    fields = _fields_map(ext)
    for key in (
        "document_number",
        "document_date",
        "po_reference",
        "grn_reference",
        "currency",
        "supplier_name",
        "supplier_gstin",
        "buyer_name",
        "buyer_gstin",
        "place_of_supply",
        "taxable_subtotal",
        "discounts",
        "other_charges",
        "cgst",
        "sgst",
        "stated_total",
    ):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key

    # Verify exact Decimal arithmetic compatibility: subtotal - discounts + other_charges + tax == stated_total.
    subtotal = Decimal(fields["taxable_subtotal"]["normalised_value"])
    discounts = Decimal(fields["discounts"]["normalised_value"])
    other_charges = Decimal(fields["other_charges"]["normalised_value"])
    cgst = Decimal(fields["cgst"]["normalised_value"])
    sgst = Decimal(fields["sgst"]["normalised_value"])
    stated = Decimal(fields["stated_total"]["normalised_value"])
    assert subtotal - discounts + other_charges + cgst + sgst == stated

    # No footer/totals rows leaked into line items; multiline descriptions & embedded SKU extracted.
    assert len(ext["line_items"]) == 4
    row0 = ext["line_items"][0]
    assert row0["sku_norm"] is None  # missing SKU preserved as None
    assert "section b-68" in row0["description_norm"]  # multiline continuation merged
    row1 = ext["line_items"][1]
    assert row1["sku_norm"] == "MTR-BRG-02"  # embedded "SKU: ..." extracted
    assert row1["line_amount_norm"] == "25000.00"

    # Evidence boxes stay inside rendered PDF dimensions.
    page = client.get(f"/api/documents/{doc_id}/pages/1")
    pw = float(page.headers["X-Page-Width-Points"])
    ph = float(page.headers["X-Page-Height-Points"])
    for f in ext["fields"]:
        x0, y0, x1, y1 = f["bbox"]
        assert 0 <= x0 < x1 <= pw + 1.0 and 0 <= y0 < y1 <= ph + 1.0


def test_d2_two_column_po_native(client):
    pdf, gt = gen.build_d2_two_column_po()
    _doc_id, ext = _upload_and_process(client, "d2.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "purchase_order"
    fields = _fields_map(ext)
    for key in ("document_number", "document_date", "delivery_date", "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin", "taxable_subtotal", "igst", "stated_total"):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key
    assert len(ext["line_items"]) == 3
    for act, exp in zip(ext["line_items"], gt["expected_line_items"]):
        assert act["sku_norm"] == exp["sku"].upper()
        assert act["description_norm"] == " ".join(exp["description"].lower().split())
        assert act["quantity_norm"] == exp["quantity"]
        assert act["unit_norm"] == exp["unit"]
        assert act["unit_price_norm"] == exp["unit_price"]
        assert act["line_amount_norm"] == exp["line_amount"]


def test_d3_warehouse_grn_native_with_missing_sku(client):
    pdf, gt = gen.build_d3_warehouse_grn()
    _doc_id, ext = _upload_and_process(client, "d3.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "goods_received_note"
    fields = _fields_map(ext)
    for key in ("document_number", "document_date", "po_reference", "received_by", "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin", "taxable_subtotal", "igst", "stated_total"):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key
    assert len(ext["line_items"]) == 3
    assert ext["line_items"][0]["accepted_qty_norm"] == "96"
    assert ext["line_items"][0]["rejected_qty_norm"] == "4"
    assert ext["line_items"][2]["sku_norm"] is None  # "-" normalized to None


def test_d4_multipage_invoice_native_preserves_continuous_rows(client):
    pdf, gt = gen.build_d4_multipage_gst_invoice()
    _doc_id, ext = _upload_and_process(client, "d4.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "supplier_tax_invoice"
    fields = _fields_map(ext)
    assert fields["document_number"]["normalised_value"] == gt["expected_fields"]["document_number"]
    assert fields["stated_total"]["normalised_value"] == gt["expected_fields"]["stated_total"]
    assert fields["cgst"]["normalised_value"] == gt["expected_fields"]["cgst"]
    assert fields["sgst"]["normalised_value"] == gt["expected_fields"]["sgst"]
    assert len(ext["line_items"]) == 6
    assert [row["row_index"] for row in ext["line_items"]] == [0, 1, 2, 3, 4, 5]
    assert {row["page"] for row in ext["line_items"]} == {1, 2}


# --- 3. HELD-OUT generalization layout families (H1 - H3) --------------------


def test_h1_compact_tally_invoice_native(client):
    pdf, gt = gen.build_h1_compact_tally_invoice()
    _doc_id, ext = _upload_and_process(client, "h1.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "supplier_tax_invoice"
    fields = _fields_map(ext)
    for key in ("document_number", "document_date", "po_reference", "grn_reference", "supplier_gstin", "buyer_gstin", "taxable_subtotal", "cgst", "sgst", "stated_total"):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key
    assert len(ext["line_items"]) == 3
    assert [r["line_amount_norm"] for r in ext["line_items"]] == [ln["line_amount"] for ln in gt["expected_line_items"]]


def test_h2_corporate_po_native_with_dot_dates(client):
    pdf, gt = gen.build_h2_corporate_po()
    _doc_id, ext = _upload_and_process(client, "h2.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "purchase_order"
    fields = _fields_map(ext)
    for key in ("document_number", "document_date", "delivery_date", "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin", "taxable_subtotal", "igst", "stated_total"):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key
    assert len(ext["line_items"]) == 3


def test_h3_receiving_voucher_grn_multipage_native(client):
    pdf, gt = gen.build_h3_receiving_voucher_grn()
    _doc_id, ext = _upload_and_process(client, "h3.pdf", pdf, "application/pdf")
    assert ext["document_type"] == "goods_received_note"
    fields = _fields_map(ext)
    for key in ("document_number", "document_date", "po_reference", "received_by", "supplier_gstin", "buyer_gstin", "taxable_subtotal", "igst", "stated_total"):
        assert fields[key]["normalised_value"] == gt["expected_fields"][key], key
    assert len(ext["line_items"]) == 3
    assert {r["page"] for r in ext["line_items"]} == {1, 2}
    assert [r["accepted_qty_norm"] for r in ext["line_items"]] == ["20", "48", "15"]


# --- 4. High-confidence wrong value & correction preservation ----------------


def test_high_ocr_confidence_invalid_date_still_flagged_for_review(client_factory, png_bytes):
    client, _settings, _app = client_factory(ocr_enabled=True, ocr_low_confidence_threshold=0.85)
    bad_page = PageText(
        number=1,
        width=595.0,
        height=842.0,
        text="TAX INVOICE\nInvoice #: INV-BADDATE\nDt.: 31/02/2026\nGrand Total 100.00",
        words=[
            Word(40, 40, 140, 56, "TAX INVOICE", 0, 0, 0, confidence=0.99),
            Word(40, 80, 190, 95, "Invoice #: INV-BADDATE", 1, 0, 0, confidence=0.98),
            Word(40, 100, 150, 115, "Dt.: 31/02/2026", 2, 0, 0, confidence=0.98),
            Word(40, 200, 120, 215, "Grand Total", 3, 0, 0, confidence=0.97),
            Word(200, 200, 250, 215, "100.00", 3, 1, 0, confidence=0.99),
        ],
        method="ocr",
    )
    with patch("app.services.ingest.run_ocr_for_image", return_value=(bad_page, OcrRunResult("rapidocr", "1.4.4", []))):
        up = client.post("/api/documents/upload", files={"file": ("bad_date.png", png_bytes, "image/png")})
        doc_id = up.json()["id"]
        proc = client.post(f"/api/documents/{doc_id}/process")
        assert client.get(f"/api/jobs/{proc.json()['id']}").json()["state"] == "completed"

    ext = client.get(f"/api/documents/{doc_id}/extraction").json()
    dt = _fields_map(ext)["document_date"]
    assert dt["confidence"] == 0.98  # genuine score preserved
    assert dt["raw_value"] == "31/02/2026"
    assert "date_unparsed" in (dt["validation_flags"] or [])
    assert dt["needs_review"] is True


def test_reprocessing_generic_layout_preserves_user_correction(client):
    pdf, _gt = gen.build_d1_gst_boxed_invoice()
    doc_id, _ext = _upload_and_process(client, "d1_corr.pdf", pdf, "application/pdf")
    patch_resp = client.patch(
        f"/api/documents/{doc_id}/extraction",
        json={"fields": [{"field_name": "document_number", "corrected_value": "DPE/FIXED/001"}], "reason": "Verify"},
    )
    assert patch_resp.status_code == 200

    proc2 = client.post(f"/api/documents/{doc_id}/process")
    assert client.get(f"/api/jobs/{proc2.json()['id']}").json()["state"] == "completed"
    ext2 = client.get(f"/api/documents/{doc_id}/extraction").json()
    doc_no = _fields_map(ext2)["document_number"]
    assert doc_no["corrected_value"] == "DPE/FIXED/001"
    assert doc_no["normalised_value"] == "DPE/26-27/0418"


# --- 5. Real RapidOCR smoke test on new mixed PDF layout ---------------------


@pytest.mark.skipif(not OCR_INSTALLED, reason="Optional .venv-ocr environment is not installed.")
def test_real_ocr_d4_mixed_multipage_invoice(client):
    pdf, gt = gen.build_d4_multipage_gst_invoice()
    mixed = gen._pdf_to_mixed(pdf, scan_pages={2}, dpi=150, rotate=0.5)
    _doc_id, ext = _upload_and_process(client, "d4_mixed.pdf", mixed, "application/pdf")
    assert ext["extraction_method"] == "mixed"
    assert ext["extractor_version"] == "native-pdf-v1+rapidocr-1.4.4"
    assert len(ext["line_items"]) == 6
    fields = _fields_map(ext)
    assert fields["document_number"]["method"] == "native"
    assert fields["stated_total"]["method"] == "ocr"
    assert fields["stated_total"]["confidence"] is not None
    assert fields["stated_total"]["normalised_value"] == gt["expected_fields"]["stated_total"]
    p1_rows = [r for r in ext["line_items"] if r["page"] == 1]
    p2_rows = [r for r in ext["line_items"] if r["page"] == 2]
    assert len(p1_rows) == 4 and all(r["method"] == "native" for r in p1_rows)
    assert len(p2_rows) == 2 and all(r["method"] == "ocr" for r in p2_rows)


@pytest.mark.skipif(not OCR_INSTALLED, reason="Optional .venv-ocr environment is not installed.")
def test_real_ocr_d3_warehouse_grn_scanned_recovers_skus_and_keeps_absent_none(client):
    pdf, gt = gen.build_d3_warehouse_grn()
    scanned = gen._pdf_to_scanned(pdf, dpi=150, rotate=0.6, quality=76)
    doc_id, ext = _upload_and_process(client, "d3_scanned.pdf", scanned, "application/pdf")
    assert ext["extraction_method"] == "ocr"
    assert len(ext["line_items"]) == 3

    page_resp = client.get(f"/api/documents/{doc_id}/pages/1")
    pw = float(page_resp.headers["X-Page-Width-Points"])
    ph = float(page_resp.headers["X-Page-Height-Points"])

    expected_skus = ["MAT-8810", "MAT-8824", None]
    for act, exp, exp_sku in zip(ext["line_items"], gt["expected_line_items"], expected_skus):
        assert act["sku_norm"] == exp_sku
        assert act["received_qty_norm"] == exp["received_qty"]
        assert act["accepted_qty_norm"] == exp["accepted_qty"]
        assert act["rejected_qty_norm"] == exp["rejected_qty"]
        assert act["unit_norm"] == exp["unit"]
        assert act["unit_price_norm"] == exp["unit_price"]
        assert act["line_amount_norm"] == exp["line_amount"]
        assert act["method"] == "ocr"
        assert act["confidence"] is not None
        x0, y0, x1, y1 = act["bbox"]
        assert 0 <= x0 < x1 <= pw + 1.0 and 0 <= y0 < y1 <= ph + 1.0


# --- 6. Independent synthetic algorithmic generalization tests ---------------


@pytest.mark.parametrize(
    ("sku_fmt", "desc_words", "sku_x"),
    [
        ("AB/2026-09", ["Heavy", "Gauge", "Mild", "Steel", "Channel", "100x50"], 250.0),
        ("100450", ["Bolt"], 220.0),
        ("SKU-9988X", ["Precision", "Angular", "Contact", "Bearing", "7206B", "TVP"], 275.0),
    ],
)
def test_generic_left_anchored_desc_before_sku_handles_varied_widths_and_formats(sku_fmt, desc_words, sku_x):
    from app.services.extract.native_pdf import fragments_from_page
    from app.services.extract.tables import detect_layout, extract_table_rows

    words = [
        Word(40, 100, 62, 110, "Item", 0, 0, 0),
        Word(sku_x, 100, sku_x + 36, 110, "Part No", 0, 1, 0),
        Word(350, 100, 368, 110, "Qty", 0, 2, 0),
        Word(400, 100, 422, 110, "Rate", 0, 3, 0),
        Word(470, 100, 505, 110, "Amount", 0, 4, 0),
    ]
    cx = 40.0
    for i, token in enumerate(desc_words):
        w = max(16.0, len(token) * 5.2)
        words.append(Word(cx, 120, cx + w, 130, token, 1, i, 0))
        cx += w + 3.0
    words.extend([
        Word(sku_x, 120, sku_x + 54, 130, sku_fmt, 1, 20, 0),
        Word(350, 120, 368, 130, "10", 1, 21, 0),
        Word(400, 120, 430, 130, "250.00", 1, 22, 0),
        Word(470, 120, 512, 130, "2,500.00", 1, 23, 0),
    ])
    page = PageText(number=1, width=595.0, height=842.0, text="", words=words)
    match = detect_layout(fragments_from_page(page), doc_type="purchase_order")
    assert match is not None
    rows = extract_table_rows(page, match)
    assert len(rows) == 1
    assert rows[0].norm["sku"] == sku_fmt.upper()
    assert rows[0].norm["description"] == " ".join(desc_words).lower()


def test_generic_running_mean_clustering_handles_skewed_ocr_header_and_row():
    from app.services.extract.native_pdf import fragments_from_page
    from app.services.extract.tables import detect_layout, extract_table_rows

    # Simulated ~0.9 deg tilt: span across full width is 8.0 pt (> single-anchor 7.0 pt).
    words = [
        Word(35, 168.0, 90, 178.0, "MaterialCode", 0, 0, 0, confidence=0.98),
        Word(110, 166.0, 185, 176.0, "Description", 0, 1, 0, confidence=0.97),
        Word(290, 163.5, 330, 173.5, "Accepted", 0, 2, 0, confidence=0.99),
        Word(400, 161.5, 425, 171.5, "Unit", 0, 3, 0, confidence=0.99),
        Word(510, 160.0, 548, 170.0, "Value", 0, 4, 0, confidence=0.99),
        # Data row tilted by 8.2 pt across width; mixed OCR confidences.
        Word(35, 188.2, 78, 198.2, "MAT-550", 1, 0, 0, confidence=0.79),
        Word(110, 186.0, 210, 196.0, "Brass Coupling", 1, 1, 0, confidence=0.94),
        Word(305, 183.5, 325, 193.5, "12", 1, 2, 0, confidence=0.99),
        Word(402, 181.5, 422, 191.5, "NOS", 1, 3, 0, confidence=0.98),
        Word(510, 180.0, 550, 190.0, "1,200.00", 1, 4, 0, confidence=0.99),
    ]
    page = PageText(number=1, width=595.0, height=842.0, text="", words=words, method="ocr")
    match = detect_layout(fragments_from_page(page), y_tolerance=7.0, doc_type="goods_received_note")
    assert match is not None
    rows = extract_table_rows(page, match)
    assert len(rows) == 1
    assert rows[0].norm["sku"] == "MAT-550"
    assert rows[0].norm["accepted_qty"] == "12"
    assert rows[0].norm["line_amount"] == "1200.00"
    assert rows[0].confidence == 0.79


def test_partial_unrecognized_header_returns_no_layout():
    from app.services.extract.native_pdf import fragments_from_page
    from app.services.extract.tables import detect_layout

    words = [
        Word(40, 100, 100, 110, "Particulars", 0, 0, 0),
        Word(300, 100, 340, 110, "Notes", 0, 1, 0),
    ]
    page = PageText(number=1, width=595.0, height=842.0, text="", words=words)
    assert detect_layout(fragments_from_page(page), doc_type="supplier_tax_invoice") is None
