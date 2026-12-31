"""Generate versioned Phase 3.3 evaluation corpus (synthetic, layout-family separated).

All documents are fictional demonstration records with clearly labeled DEMO/SAMPLE
markers and checksum-valid fictional GSTINs. Ground truth is derived directly from
the fixture specs using Python Decimal — never from LedgerLens extractors.

Layout families:
  DEV (used during extraction improvement):
    - D1_gst_boxed_invoice       (native PDF + scanned PDF 0.7 deg skew)
    - D2_two_column_po           (native PDF + PNG image)
    - D3_warehouse_grn           (native PDF + scanned PDF 0.6 deg skew)
    - D4_multipage_gst_invoice   (2-page native PDF + 2-page mixed native/scanned PDF)

  HELD_OUT (unseen layout families, NOT used while tuning):
    - H1_compact_tally_invoice   (native PDF + scanned PDF 0.9 deg skew + JPEG image)
    - H2_corporate_po            (native PDF + PNG image)
    - H3_receiving_voucher_grn   (2-page native PDF + 2-page scanned PDF 0.6 deg skew)

Usage:
  .venv-backend\\Scripts\\python.exe tools\\eval_corpus_gen.py --out <dir>
"""
from __future__ import annotations

import argparse
import io
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
import pymupdf

CORPUS_VERSION = "eval-v1"
PAGE_W, PAGE_H = A4  # 595.27 x 841.89 pt
TWO_PLACES = Decimal("0.01")


def _d(val: str) -> Decimal:
    return Decimal(val)


def _money(val: Decimal) -> str:
    return f"{val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP):.2f}"


def _format_inr_indian(val: Decimal) -> str:
    """Format Decimal with Indian lakh/crore grouping, e.g. 125000.00 -> 1,25,000.00."""
    text = _money(val)
    neg = text.startswith("-")
    if neg:
        text = text[1:]
    whole, frac = text.split(".")
    if len(whole) <= 3:
        grouped = whole
    else:
        last3 = whole[-3:]
        rest = whole[:-3]
        parts = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        parts.reverse()
        grouped = ",".join(parts) + "," + last3
    return f"{'-' if neg else ''}{grouped}.{frac}"


def _compute_totals(
    lines: list[dict[str, Any]],
    *,
    tax_mode: str,
    discount: Decimal = Decimal("0.00"),
    other_charges: Decimal = Decimal("0.00"),
) -> dict[str, str]:
    subtotal = sum((_d(line["line_amount"]) for line in lines), Decimal("0.00"))
    taxable = (subtotal - discount + other_charges).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if tax_mode == "cgst_sgst":
        cgst = (taxable * Decimal("0.09")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sgst = (taxable * Decimal("0.09")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        igst = Decimal("0.00")
    else:
        cgst = Decimal("0.00")
        sgst = Decimal("0.00")
        igst = (taxable * Decimal("0.18")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total = (taxable + cgst + sgst + igst).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    result = {
        "taxable_subtotal": _money(subtotal),
        "stated_total": _money(total),
    }
    if discount > 0:
        result["discounts"] = _money(discount)
    if other_charges > 0:
        result["other_charges"] = _money(other_charges)
    if tax_mode == "cgst_sgst":
        result["cgst"] = _money(cgst)
        result["sgst"] = _money(sgst)
    else:
        result["igst"] = _money(igst)
    return result


def _line_entry(
    *,
    sku: str | None,
    description: str,
    hsn: str,
    unit: str,
    unit_price: str,
    tax_rate: str = "0.18",
    quantity: str | None = None,
    ordered_qty: str | None = None,
    received_qty: str | None = None,
    accepted_qty: str | None = None,
    rejected_qty: str | None = None,
) -> dict[str, Any]:
    qty_for_amt = quantity if quantity is not None else accepted_qty
    assert qty_for_amt is not None
    amt = (_d(qty_for_amt) * _d(unit_price)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    entry: dict[str, Any] = {
        "sku": sku,
        "description": description,
        "hsn": hsn,
        "unit": unit,
        "unit_price": _money(_d(unit_price)),
        "tax_rate": tax_rate,
        "line_amount": _money(amt),
    }
    if quantity is not None:
        entry["quantity"] = quantity
    if ordered_qty is not None:
        entry["ordered_qty"] = ordered_qty
    if received_qty is not None:
        entry["received_qty"] = received_qty
    if accepted_qty is not None:
        entry["accepted_qty"] = accepted_qty
    if rejected_qty is not None:
        entry["rejected_qty"] = rejected_qty
    return entry


def _draw_demo_footer(c: canvas.Canvas, text: str) -> None:
    c.saveState()
    c.setFont("Helvetica", 7.5)
    c.setFillColor(colors.HexColor("#64748b"))
    c.drawString(36, 22, text)
    c.restoreState()


def _pdf_to_scanned(pdf_bytes: bytes, *, dpi: int = 150, rotate: float = 0.7, quality: int = 75, blur: float = 0.0) -> bytes:
    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = pymupdf.open()
    try:
        for i in range(src.page_count):
            page = src[i]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            if blur > 0:
                img = img.filter(ImageFilter.GaussianBlur(radius=blur))
            if rotate:
                img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality)
            np = out.new_page(width=page.rect.width, height=page.rect.height)
            np.insert_image(np.rect, stream=buf.getvalue())
        return out.tobytes()
    finally:
        src.close()
        out.close()


def _pdf_to_mixed(pdf_bytes: bytes, *, scan_pages: set[int], dpi: int = 150, rotate: float = 0.5) -> bytes:
    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = pymupdf.open()
    try:
        for i in range(src.page_count):
            if (i + 1) not in scan_pages:
                out.insert_pdf(src, from_page=i, to_page=i)
            else:
                page = src[i]
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                if rotate:
                    img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=78)
                np = out.new_page(width=page.rect.width, height=page.rect.height)
                np.insert_image(np.rect, stream=buf.getvalue())
        return out.tobytes()
    finally:
        src.close()
        out.close()


def _pdf_to_image(pdf_bytes: bytes, *, fmt: str = "PNG", dpi: int = 150, rotate: float = 0.0) -> bytes:
    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        pix = src[0].get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if rotate:
            img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
        buf = io.BytesIO()
        kw = {"quality": 80} if fmt == "JPEG" else {}
        img.save(buf, format=fmt, **kw)
        return buf.getvalue()
    finally:
        src.close()


def _draw_table_grid(
    c: canvas.Canvas,
    x0: float,
    y_top: float,
    headers: list[tuple[str, float, str]],
    rows: list[list[list[str]]],
    *,
    header_fill: str = "#e2e8f0",
    font_size: float = 8.0,
    line_step: float = 10.5,
    pad_y: float = 5.0,
    draw_lines: bool = True,
) -> float:
    total_w = sum(w for _, w, _ in headers)
    hdr_h = 20.0
    c.saveState()
    c.setFillColor(colors.HexColor(header_fill))
    c.rect(x0, y_top - hdr_h, total_w, hdr_h, stroke=1 if draw_lines else 0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", font_size)
    cx = x0
    for title, w, align in headers:
        if align == "R":
            c.drawRightString(cx + w - 4, y_top - 13, title)
        elif align == "C":
            c.drawCentredString(cx + w / 2, y_top - 13, title)
        else:
            c.drawString(cx + 4, y_top - 13, title)
        cx += w

    y = y_top - hdr_h
    c.setFont("Helvetica", font_size)
    for row_cells in rows:
        max_lines = max(len(lines) for lines in row_cells)
        row_h = max(17.0, max_lines * line_step + pad_y * 2)
        if draw_lines:
            c.rect(x0, y - row_h, total_w, row_h, stroke=1, fill=0)
        cx = x0
        for (title, w, align), cell_lines in zip(headers, row_cells):
            if draw_lines:
                c.line(cx, y, cx, y - row_h)
            ty = y - pad_y - font_size + 1.0
            for ln in cell_lines:
                if align == "R":
                    c.drawRightString(cx + w - 4, ty, ln)
                elif align == "C":
                    c.drawCentredString(cx + w / 2, ty, ln)
                else:
                    c.drawString(cx + 4, ty, ln)
                ty -= line_step
            cx += w
        if draw_lines:
            c.line(cx, y, cx, y - row_h)
        y -= row_h
    c.restoreState()
    return y


# ---------------------------------------------------------------------------
# DEV LAYOUT FAMILIES (D1 - D4)
# ---------------------------------------------------------------------------


def build_d1_gst_boxed_invoice() -> tuple[bytes, dict[str, Any]]:
    lines = [
        _line_entry(sku=None, description="Heavy Duty Industrial V-Belt\nSection B-68 (Rubber)", hsn="4010", unit="PCS", quantity="25", unit_price="340.00"),
        _line_entry(sku="MTR-BRG-02", description="Taper Roller Bearing 30208", hsn="8482", unit="NOS", quantity="40", unit_price="625.00"),
        _line_entry(sku=None, description="High Temperature Hydraulic Oil\nISO VG 68 Grade - 20L Drum", hsn="2710", unit="DRUM", quantity="12", unit_price="3850.00"),
        _line_entry(sku="FL-KIT-9", description="Inline Cartridge Filter Element", hsn="8421", unit="SET", quantity="18", unit_price="950.00"),
    ]
    discount = Decimal("1500.00")
    freight = Decimal("850.00")
    totals = _compute_totals(lines, tax_mode="cgst_sgst", discount=discount, other_charges=freight)
    # Wait: subtotal=8500+25000+46200+17100 = 96800.00; taxable=96150.00

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(PAGE_W / 2, 800, "Tax Invoice")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 802, "SAMPLE - DEMO DATA")

    # Outer boxed header
    c.rect(36, 650, PAGE_W - 72, 138)
    c.line(300, 650, 300, 788)
    c.line(36, 718, PAGE_W - 36, 718)

    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(44, 774, "Bill From:")
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(44, 760, "Deccan Precision Engineering Pvt Ltd")
    c.setFont("Helvetica", 8.5)
    c.drawString(44, 747, "Plot 44, Peenya Demo Phase II, Bengaluru 560058")
    c.drawString(44, 734, "GSTIN/UIN: 29AABCD1234E1Z5")
    c.drawString(44, 722, "State: Karnataka (29)")

    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(308, 774, "Bill To:")
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(308, 760, "Malabar Auto Components LLP")
    c.setFont("Helvetica", 8.5)
    c.drawString(308, 747, "12, Kanjikode Sample Estate, Palakkad 678621")
    c.drawString(308, 734, "GSTIN/UIN: 29AAGFM5678L1Z2")
    c.drawString(308, 722, "State: Karnataka (29)")

    c.setFont("Helvetica", 9)
    c.drawString(44, 700, "Invoice #: DPE/26-27/0418")
    c.drawString(308, 700, "Dt.: 14/11/2026")
    c.drawString(44, 682, "Your PO No.: PO-MAC-882")
    c.drawString(308, 682, "Delivery Note / GRN: GRN-MAC-314")
    c.drawString(44, 664, "Currency: INR")

    headers = [
        ("Sr.", 28, "C"),
        ("Particulars", 195, "L"),
        ("HSN/SAC", 52, "C"),
        ("Qty", 38, "R"),
        ("Per", 38, "C"),
        ("Rate", 60, "R"),
        ("GST%", 38, "R"),
        ("Amount", 74, "R"),
    ]
    rows = []
    for idx, line in enumerate(lines, start=1):
        desc_lines = line["description"].split("\n")
        if line["sku"]:
            desc_lines.append(f"SKU: {line['sku']}")
        rows.append([
            [str(idx)],
            desc_lines,
            [line["hsn"]],
            [line["quantity"]],
            [line["unit"]],
            [_format_inr_indian(_d(line["unit_price"]))],
            ["18%"],
            [_format_inr_indian(_d(line["line_amount"]))],
        ])
    y_after = _draw_table_grid(c, 36, 636, headers, rows, header_fill="#f1f5f9", font_size=8.0)

    # Totals block (with discount and freight)
    ty = y_after - 18
    c.setFont("Helvetica", 9)
    label_x, val_x = 340, PAGE_W - 42
    for lbl, val in [
        ("Sub Total", f"Rs. {_format_inr_indian(_d(totals['taxable_subtotal']))}"),
        ("Less: Discount", f"Rs. {_format_inr_indian(discount)}"),
        ("Freight Charges", f"Rs. {_format_inr_indian(freight)}"),
        ("CGST @ 9%", f"Rs. {_format_inr_indian(_d(totals['cgst']))}"),
        ("SGST @ 9%", f"Rs. {_format_inr_indian(_d(totals['sgst']))}"),
    ]:
        c.drawString(label_x, ty, lbl)
        c.drawRightString(val_x, ty, val)
        ty -= 15
    c.setFont("Helvetica-Bold", 10)
    c.line(label_x, ty + 11, val_x, ty + 11)
    c.drawString(label_x, ty - 2, "Grand Total")
    c.drawRightString(val_x, ty - 2, f"Rs. {_format_inr_indian(_d(totals['stated_total']))}")

    # Footer furniture that must NOT become line items
    c.setFont("Helvetica", 8)
    c.drawString(36, ty - 34, "Amount in Words: Indian Rupees One Lakh Thirteen Thousand Four Hundred Fifty Seven only.")
    c.drawString(36, ty - 50, "Bank Details: Demo National Bank, A/C 000012345678, IFSC DEMO0000123")
    c.drawString(36, ty - 66, "Note: Goods inspected at buyer warehouse. Subject to Bengaluru jurisdiction.")
    c.drawRightString(PAGE_W - 36, ty - 86, "Authorized Signatory")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 evaluation fixture (D1_gst_boxed_invoice)")
    c.save()

    gt = {
        "id": "D1_gst_boxed_invoice",
        "split": "dev",
        "layout_family": "D1_gst_boxed_invoice",
        "source": "synthetic_independent",
        "expected_doc_type": "supplier_tax_invoice",
        "expected_fields": {
            "document_number": "DPE/26-27/0418",
            "document_date": "2026-11-14",
            "po_reference": "PO-MAC-882",
            "grn_reference": "GRN-MAC-314",
            "currency": "INR",
            "supplier_name": "Deccan Precision Engineering Pvt Ltd",
            "supplier_gstin": "29AABCD1234E1Z5",
            "buyer_name": "Malabar Auto Components LLP",
            "buyer_gstin": "29AAGFM5678L1Z2",
            "place_of_supply": "Karnataka (29)",
            **totals,
        },
        "expected_line_items": lines,
    }
    return buf.getvalue(), gt


def build_d2_two_column_po() -> tuple[bytes, dict[str, Any]]:
    lines = [
        _line_entry(sku="IND-BLT-44", description="Stainless Hex Flange Bolt M12", hsn="7318", unit="NOS", quantity="500", unit_price="18.50"),
        _line_entry(sku="IND-GSK-08", description="EPDM Rubber Gasket Ring 3 inch\nHeat resistant industrial seal", hsn="4016", unit="PCS", quantity="120", unit_price="45.00"),
        _line_entry(sku="IND-VLV-15", description="Brass Ball Valve 1.5 inch PN25", hsn="8481", unit="NOS", quantity="35", unit_price="1420.00"),
    ]
    totals = _compute_totals(lines, tax_mode="igst")

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFillColor(colors.HexColor("#1e293b"))
    c.rect(0, PAGE_H - 72, PAGE_W, 72, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, PAGE_H - 44, "PURCHASE ORDER")
    c.setFont("Helvetica", 8.5)
    c.drawRightString(PAGE_W - 40, PAGE_H - 40, "SAMPLE - DEMO DATA")

    c.setFillColor(colors.black)
    # Meta strip
    c.setFont("Helvetica", 9)
    c.drawString(40, 738, "P.O. Number: PO-2026-9045")
    c.drawString(240, 738, "Order Date: 08 Nov 2026")
    c.drawString(40, 721, "Expected Delivery Date: 20 Nov 2026")
    c.drawString(240, 721, "Currency: INR")

    # Supplier left / Ship To right
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, 690, "Supplier Details")
    c.drawString(310, 690, "Ship To")
    c.setFont("Helvetica", 8.8)
    c.drawString(40, 675, "Sahyadri Valves & Fittings Demo Co")
    c.drawString(40, 662, "MIDC Bhosari Plot 9, Pune 411026")
    c.drawString(40, 649, "GSTIN: 27AADCS1234F1Z9")

    c.drawString(310, 675, "Narmada Agro Machines Ltd")
    c.drawString(310, 662, "GIDC Makarpura, Vadodara 390010")
    c.drawString(310, 649, "GSTIN: 24AABCN5678P1Z1")

    headers = [
        ("Item", 190, "L"),
        ("Part No", 74, "L"),
        ("Quantity", 50, "R"),
        ("UOM", 40, "C"),
        ("Unit Cost", 74, "R"),
        ("Taxable Value", 87, "R"),
    ]
    rows = []
    for line in lines:
        rows.append([
            line["description"].split("\n"),
            [line["sku"]],
            [line["quantity"]],
            [line["unit"]],
            [_format_inr_indian(_d(line["unit_price"]))],
            [_format_inr_indian(_d(line["line_amount"]))],
        ])
    y_after = _draw_table_grid(c, 40, 622, headers, rows, header_fill="#dbeafe", font_size=8.3, draw_lines=False)

    ty = y_after - 22
    c.setFont("Helvetica", 9)
    for lbl, val in [
        ("Subtotal", f"INR {_format_inr_indian(_d(totals['taxable_subtotal']))}"),
        ("IGST @ 18%", f"INR {_format_inr_indian(_d(totals['igst']))}"),
    ]:
        c.drawString(355, ty, lbl)
        c.drawRightString(555, ty, val)
        ty -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawString(355, ty - 2, "Net Total")
    c.drawRightString(555, ty - 2, f"INR {_format_inr_indian(_d(totals['stated_total']))}")

    c.setFont("Helvetica", 8)
    c.drawString(40, ty - 38, "Terms: Deliver during working hours. Quote P.O. Number on all invoices.")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 evaluation fixture (D2_two_column_po)")
    c.save()

    gt = {
        "id": "D2_two_column_po",
        "split": "dev",
        "layout_family": "D2_two_column_po",
        "source": "synthetic_independent",
        "expected_doc_type": "purchase_order",
        "expected_fields": {
            "document_number": "PO-2026-9045",
            "document_date": "2026-11-08",
            "delivery_date": "2026-11-20",
            "currency": "INR",
            "supplier_name": "Sahyadri Valves & Fittings Demo Co",
            "supplier_gstin": "27AADCS1234F1Z9",
            "buyer_name": "Narmada Agro Machines Ltd",
            "buyer_gstin": "24AABCN5678P1Z1",
            **totals,
        },
        "expected_line_items": lines,
    }
    return buf.getvalue(), gt


def build_d3_warehouse_grn() -> tuple[bytes, dict[str, Any]]:
    lines = [
        _line_entry(sku="MAT-8810", description="Seamless Steel Pipe 50mm NB", hsn="7304", unit="MTR", ordered_qty="100", received_qty="100", accepted_qty="96", rejected_qty="4", unit_price="410.00"),
        _line_entry(sku="MAT-8824", description="Welding Electrode E6013 3.15mm", hsn="8311", unit="BOX", ordered_qty="30", received_qty="30", accepted_qty="30", rejected_qty="0", unit_price="520.00"),
        _line_entry(sku=None, description="Cotton Industrial Hand Gloves", hsn="6116", unit="SET", ordered_qty="50", received_qty="50", accepted_qty="50", rejected_qty="0", unit_price="85.00"),
    ]
    totals = _compute_totals(lines, tax_mode="igst")

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(36, 800, "GOODS RECEIPT NOTE")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 802, "SAMPLE - DEMO DATA")

    c.setFont("Helvetica", 8.8)
    c.drawString(36, 770, "GRN #: GRN-WH-709")
    c.drawString(215, 770, "GRN Date: 2026-11-29")
    c.drawString(395, 770, "PO Ref #: PO-2026-9045")
    c.drawString(36, 752, "Inspected & Received By: Stores Team (Demo)")
    c.drawString(395, 752, "Currency: INR")

    c.line(36, 742, PAGE_W - 36, 742)
    c.setFont("Helvetica", 8.8)
    c.drawString(36, 724, "Vendor Name: Kalinga Steel Tubes Demo Pvt Ltd")
    c.drawString(36, 709, "Vendor GSTIN: 21AAECK4433B1Z8")
    c.drawString(310, 724, "Receiving Plant: Narmada Agro Machines Ltd")
    c.drawString(310, 709, "Buyer GSTIN: 24AABCN5678P1Z1")

    headers = [
        ("Material Code", 66, "L"),
        ("Material Description", 152, "L"),
        ("Challan Qty", 52, "R"),
        ("Accepted", 46, "R"),
        ("Rejected", 44, "R"),
        ("Unit", 34, "C"),
        ("Unit Rate", 60, "R"),
        ("Value", 69, "R"),
    ]
    rows = []
    for line in lines:
        rows.append([
            [line["sku"] or "-"],
            [line["description"]],
            [line["received_qty"]],
            [line["accepted_qty"]],
            [line["rejected_qty"]],
            [line["unit"]],
            [_format_inr_indian(_d(line["unit_price"]))],
            [_format_inr_indian(_d(line["line_amount"]))],
        ])
    y_after = _draw_table_grid(c, 36, 686, headers, rows, header_fill="#ecfdf5", font_size=7.8)

    ty = y_after - 18
    c.setFont("Helvetica", 9)
    c.drawString(360, ty, "Taxable Subtotal")
    c.drawRightString(555, ty, _format_inr_indian(_d(totals["taxable_subtotal"])))
    c.drawString(360, ty - 15, "IGST 18%")
    c.drawRightString(555, ty - 15, _format_inr_indian(_d(totals["igst"])))
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(360, ty - 32, "Total Value")
    c.drawRightString(555, ty - 32, _format_inr_indian(_d(totals["stated_total"])))

    c.setFont("Helvetica", 8)
    c.drawString(36, ty - 56, "Remarks: 4 MTR steel pipe rejected due to surface dent.")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 evaluation fixture (D3_warehouse_grn)")
    c.save()

    gt = {
        "id": "D3_warehouse_grn",
        "split": "dev",
        "layout_family": "D3_warehouse_grn",
        "source": "synthetic_independent",
        "expected_doc_type": "goods_received_note",
        "expected_fields": {
            "document_number": "GRN-WH-709",
            "document_date": "2026-11-29",
            "po_reference": "PO-2026-9045",
            "received_by": "Stores Team (Demo)",
            "currency": "INR",
            "supplier_name": "Kalinga Steel Tubes Demo Pvt Ltd",
            "supplier_gstin": "21AAECK4433B1Z8",
            "buyer_name": "Narmada Agro Machines Ltd",
            "buyer_gstin": "24AABCN5678P1Z1",
            **totals,
        },
        "expected_line_items": lines,
        # D3 prints Challan Qty (received_qty), Accepted, and Rejected only;
        # ordered_qty is NOT printed on the PDF and must not be counted as an extraction failure.
        "absent_line_columns": {
            "ordered_qty": "not_printed_in_source_document",
            "tax_rate": "not_printed_in_source_document",
        },
        "absent_header_fields": {
            "discounts": "not_printed_in_source_document",
            "other_charges": "not_printed_in_source_document",
            "cgst": "not_printed_in_source_document",
            "sgst": "not_printed_in_source_document",
        },
    }
    return buf.getvalue(), gt


def build_d4_multipage_gst_invoice() -> tuple[bytes, dict[str, Any]]:
    p1_lines = [
        _line_entry(sku="EL-CB-16", description="MCB 16A Single Pole C-Curve", hsn="8536", unit="NOS", quantity="40", unit_price="185.00"),
        _line_entry(sku="EL-CB-32", description="MCB 32A Double Pole C-Curve", hsn="8536", unit="NOS", quantity="20", unit_price="410.00"),
        _line_entry(sku="EL-WR-15", description="FRLS Copper Wire 1.5 sq mm\n90m Standard Coil", hsn="8544", unit="COIL", quantity="15", unit_price="1650.00"),
        _line_entry(sku="EL-SW-06", description="Modular Switch 6A 1-Way White", hsn="8536", unit="PCS", quantity="100", unit_price="32.00"),
    ]
    p2_lines = [
        _line_entry(sku="EL-SK-16", description="Modular Socket 16A 3-Pin", hsn="8536", unit="PCS", quantity="45", unit_price="145.00"),
        _line_entry(sku="EL-DB-08", description="8-Way Metal Distribution Box", hsn="8537", unit="NOS", quantity="6", unit_price="2150.00"),
    ]
    all_lines = p1_lines + p2_lines
    totals = _compute_totals(all_lines, tax_mode="cgst_sgst")

    headers = [
        ("Item Code", 62, "L"),
        ("Particulars", 190, "L"),
        ("Qty", 40, "R"),
        ("UOM", 42, "C"),
        ("Rate (INR)", 68, "R"),
        ("GST %", 42, "R"),
        ("Amount (INR)", 79, "R"),
    ]

    def _to_rows(items):
        return [
            [
                [ln["sku"]],
                ln["description"].split("\n"),
                [ln["quantity"]],
                [ln["unit"]],
                [_format_inr_indian(_d(ln["unit_price"]))],
                ["18%"],
                [_format_inr_indian(_d(ln["line_amount"]))],
            ]
            for ln in items
        ]

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)

    # Page 1
    c.setFont("Helvetica-Bold", 15)
    c.drawString(36, 798, "TAX INVOICE")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 800, "SAMPLE - DEMO DATA | Page 1 of 2")
    c.setFont("Helvetica-Bold", 9)
    c.drawString(36, 766, "Bill From")
    c.drawString(310, 766, "Bill To")
    c.setFont("Helvetica", 8.8)
    c.drawString(36, 752, "Godavari Electricals Demo Works")
    c.drawString(36, 739, "GSTIN: 36AABCG1122K1Z4")
    c.drawString(310, 752, "Deccan Textiles Sample Pvt Ltd")
    c.drawString(310, 739, "GSTIN: 36AABCD8899M1Z7")
    c.drawString(310, 726, "State: Telangana (36)")

    c.drawString(36, 700, "Invoice No.: GED/2026/1102")
    c.drawString(310, 700, "Invoice Date: 21/11/2026")
    c.drawString(36, 684, "PO Ref: PO-TEX-401")
    c.drawString(310, 684, "Currency: INR")

    y1 = _draw_table_grid(c, 36, 660, headers, _to_rows(p1_lines), header_fill="#f1f5f9", font_size=8.0)
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawRightString(PAGE_W - 36, y1 - 18, "Continued on next page...")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 evaluation fixture (D4_multipage_gst_invoice)")
    c.showPage()

    # Page 2
    c.setFont("Helvetica-Bold", 11)
    c.drawString(36, 798, "TAX INVOICE (Continued) - GED/2026/1102")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 800, "SAMPLE - DEMO DATA | Page 2 of 2")
    y2 = _draw_table_grid(c, 36, 770, headers, _to_rows(p2_lines), header_fill="#f1f5f9", font_size=8.0)

    ty = y2 - 22
    c.setFont("Helvetica", 9)
    for lbl, val in [
        ("Taxable Amount", f"INR {_format_inr_indian(_d(totals['taxable_subtotal']))}"),
        ("Add: CGST 9%", f"INR {_format_inr_indian(_d(totals['cgst']))}"),
        ("Add: SGST 9%", f"INR {_format_inr_indian(_d(totals['sgst']))}"),
    ]:
        c.drawString(345, ty, lbl)
        c.drawRightString(559, ty, val)
        ty -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawString(345, ty - 2, "Invoice Total")
    c.drawRightString(559, ty - 2, f"INR {_format_inr_indian(_d(totals['stated_total']))}")
    c.setFont("Helvetica", 8)
    c.drawString(36, ty - 34, "Terms & Conditions: Payment within 30 days. Demo document only.")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 evaluation fixture (D4_multipage_gst_invoice)")
    c.save()

    gt = {
        "id": "D4_multipage_gst_invoice",
        "split": "dev",
        "layout_family": "D4_multipage_gst_invoice",
        "source": "synthetic_independent",
        "expected_doc_type": "supplier_tax_invoice",
        "expected_fields": {
            "document_number": "GED/2026/1102",
            "document_date": "2026-11-21",
            "po_reference": "PO-TEX-401",
            "currency": "INR",
            "supplier_name": "Godavari Electricals Demo Works",
            "supplier_gstin": "36AABCG1122K1Z4",
            "buyer_name": "Deccan Textiles Sample Pvt Ltd",
            "buyer_gstin": "36AABCD8899M1Z7",
            "place_of_supply": "Telangana (36)",
            **totals,
        },
        "expected_line_items": all_lines,
    }
    return buf.getvalue(), gt


# ---------------------------------------------------------------------------
# HELD-OUT LAYOUT FAMILIES (H1 - H3) — UNSEEN DURING TUNING
# ---------------------------------------------------------------------------


def build_h1_compact_tally_invoice() -> tuple[bytes, dict[str, Any]]:
    lines = [
        _line_entry(sku="TL-PMP-01", description="Submersible Pump 1.5 HP\nCopper Winding Single Phase", hsn="8413", unit="NOS", quantity="4", unit_price="12500.00"),
        _line_entry(sku="TL-CAB-3C", description="Flat Submersible Cable 3C 2.5mm", hsn="8544", unit="MTR", quantity="150", unit_price="110.00"),
        _line_entry(sku=None, description="Starter Control Panel 2HP", hsn="8537", unit="NOS", quantity="4", unit_price="2850.00"),
    ]
    totals = _compute_totals(lines, tax_mode="cgst_sgst")

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(PAGE_W / 2, 804, "TAX INVOICE (ORIGINAL FOR RECIPIENT)")
    c.setFont("Helvetica", 7.8)
    c.drawRightString(PAGE_W - 34, 806, "SAMPLE - DEMO DATA")

    c.rect(34, 650, PAGE_W - 68, 144)
    c.line(298, 650, 298, 794)
    c.line(34, 722, PAGE_W - 34, 722)

    c.setFont("Helvetica-Bold", 8.2)
    c.drawString(40, 780, "Seller")
    c.setFont("Helvetica", 8.2)
    c.drawString(40, 767, "Tungabhadra Pumps Demo Traders")
    c.drawString(40, 754, "Station Road, Hubballi 580020")
    c.drawString(40, 741, "GSTIN/UIN: 29AABCT7788R1Z3")
    c.drawString(40, 728, "State: Karnataka (29)")

    c.setFont("Helvetica-Bold", 8.2)
    c.drawString(305, 780, "Consignee (Ship to)")
    c.setFont("Helvetica", 8.2)
    c.drawString(305, 767, "Krishna Irrigation Demo Farm Supply")
    c.drawString(305, 754, "MG Road, Vijayawada 520010")
    c.drawString(305, 741, "GSTIN/UIN: 29AAFCK9988D1Z6")
    c.drawString(305, 728, "State: Karnataka (29)")

    c.drawString(40, 706, "Inv. No.: TPT-2627-089")
    c.drawString(305, 706, "Dated: 05-Dec-2026")
    c.drawString(40, 689, "Buyer's Order No.: KIF/PO/204")
    c.drawString(305, 689, "Receipt Note No.: KIF/RN/118")
    c.drawString(40, 672, "Currency: INR")

    headers = [
        ("Sl", 24, "C"),
        ("Description of Goods", 168, "L"),
        ("HSN", 44, "C"),
        ("Part Code", 58, "L"),
        ("Billed Qty", 48, "R"),
        ("UOM", 36, "C"),
        ("Rate", 52, "R"),
        ("GST", 31, "R"),
        ("Amount", 66, "R"),
    ]
    rows = []
    for idx, ln in enumerate(lines, start=1):
        rows.append([
            [str(idx)],
            ln["description"].split("\n"),
            [ln["hsn"]],
            [ln["sku"] or ""],
            [ln["quantity"]],
            [ln["unit"]],
            [_format_inr_indian(_d(ln["unit_price"]))],
            ["18%"],
            [_format_inr_indian(_d(ln["line_amount"]))],
        ])
    y_after = _draw_table_grid(c, 34, 636, headers, rows, header_fill="#f8fafc", font_size=7.6)

    ty = y_after - 18
    c.setFont("Helvetica", 8.8)
    for lbl, val in [
        ("Total Taxable Value", f"Rs. {_format_inr_indian(_d(totals['taxable_subtotal']))}"),
        ("CGST @ 9%", f"Rs. {_format_inr_indian(_d(totals['cgst']))}"),
        ("SGST @ 9%", f"Rs. {_format_inr_indian(_d(totals['sgst']))}"),
    ]:
        c.drawString(330, ty, lbl)
        c.drawRightString(556, ty, val)
        ty -= 14
    c.setFont("Helvetica-Bold", 9.6)
    c.drawString(330, ty - 2, "Total Invoice Value")
    c.drawRightString(556, ty - 2, f"Rs. {_format_inr_indian(_d(totals['stated_total']))}")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 held-out fixture (H1_compact_tally_invoice)")
    c.save()

    gt = {
        "id": "H1_compact_tally_invoice",
        "split": "held_out",
        "layout_family": "H1_compact_tally_invoice",
        "source": "synthetic_independent",
        "expected_doc_type": "supplier_tax_invoice",
        "expected_fields": {
            "document_number": "TPT-2627-089",
            "document_date": "2026-12-05",
            "po_reference": "KIF/PO/204",
            "grn_reference": "KIF/RN/118",
            "currency": "INR",
            "supplier_name": "Tungabhadra Pumps Demo Traders",
            "supplier_gstin": "29AABCT7788R1Z3",
            "buyer_name": "Krishna Irrigation Demo Farm Supply",
            "buyer_gstin": "29AAFCK9988D1Z6",
            "place_of_supply": "Karnataka (29)",
            **totals,
        },
        "expected_line_items": lines,
    }
    return buf.getvalue(), gt


def build_h2_corporate_po() -> tuple[bytes, dict[str, Any]]:
    lines = [
        _line_entry(sku="CP-PC-01", description="Industrial Barcode Scanner USB", hsn="8471", unit="NOS", quantity="8", unit_price="3450.00"),
        _line_entry(sku="CP-LBL-46", description="Thermal Shipping Label Roll 4x6", hsn="4821", unit="ROLL", quantity="60", unit_price="240.00"),
        _line_entry(sku="CP-PRN-02", description="Direct Thermal Printer 203 dpi", hsn="8443", unit="NOS", quantity="3", unit_price="9800.00"),
    ]
    totals = _compute_totals(lines, tax_mode="igst")

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(42, 796, "OFFICIAL PURCHASE ORDER")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 42, 798, "SAMPLE - DEMO DATA")

    c.setFont("Helvetica", 8.8)
    c.drawString(42, 766, "Ref. No.: LGC/PO/2026/512")
    c.drawString(245, 766, "PO Date: 12.11.2026")
    c.drawString(42, 750, "Required Delivery: 25.11.2026")
    c.drawString(245, 750, "Currency: INR")

    c.setFont("Helvetica-Bold", 8.8)
    c.drawString(42, 720, "From (Buyer)")
    c.drawString(305, 720, "To (Vendor)")
    c.setFont("Helvetica", 8.6)
    c.drawString(42, 706, "Indus Logistics Demo Pvt Ltd")
    c.drawString(42, 693, "GSTIN: 07AABCI5544L1Z9")
    c.drawString(305, 706, "Apex Automations Sample Corp")
    c.drawString(305, 693, "GSTIN: 27AADCA6677Q1Z2")

    headers = [
        ("Line", 30, "C"),
        ("SKU", 68, "L"),
        ("Item Name", 190, "L"),
        ("U/M", 40, "C"),
        ("Qty", 38, "R"),
        ("Price", 68, "R"),
        ("Extended Price", 78, "R"),
    ]
    rows = [
        [
            [str(idx)],
            [ln["sku"]],
            [ln["description"]],
            [ln["unit"]],
            [ln["quantity"]],
            [_format_inr_indian(_d(ln["unit_price"]))],
            [_format_inr_indian(_d(ln["line_amount"]))],
        ]
        for idx, ln in enumerate(lines, start=1)
    ]
    y_after = _draw_table_grid(c, 42, 666, headers, rows, header_fill="#fef3c7", font_size=8.0, draw_lines=False)

    ty = y_after - 20
    c.setFont("Helvetica", 9)
    c.drawString(355, ty, "Goods Total")
    c.drawRightString(550, ty, f"INR {_format_inr_indian(_d(totals['taxable_subtotal']))}")
    c.drawString(355, ty - 15, "IGST 18%")
    c.drawRightString(550, ty - 15, f"INR {_format_inr_indian(_d(totals['igst']))}")
    c.setFont("Helvetica-Bold", 10)
    c.drawString(355, ty - 32, "Total Payable")
    c.drawRightString(550, ty - 32, f"INR {_format_inr_indian(_d(totals['stated_total']))}")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 held-out fixture (H2_corporate_po)")
    c.save()

    gt = {
        "id": "H2_corporate_po",
        "split": "held_out",
        "layout_family": "H2_corporate_po",
        "source": "synthetic_independent",
        "expected_doc_type": "purchase_order",
        "expected_fields": {
            "document_number": "LGC/PO/2026/512",
            "document_date": "2026-11-12",
            "delivery_date": "2026-11-25",
            "currency": "INR",
            "supplier_name": "Apex Automations Sample Corp",
            "supplier_gstin": "27AADCA6677Q1Z2",
            "buyer_name": "Indus Logistics Demo Pvt Ltd",
            "buyer_gstin": "07AABCI5544L1Z9",
            **totals,
        },
        "expected_line_items": lines,
    }
    return buf.getvalue(), gt


def build_h3_receiving_voucher_grn() -> tuple[bytes, dict[str, Any]]:
    p1_lines = [
        _line_entry(sku="MR-CHM-01", description="Industrial Degreaser 5L Can", hsn="3402", unit="CAN", ordered_qty="20", received_qty="20", accepted_qty="20", rejected_qty="0", unit_price="680.00"),
        _line_entry(sku="MR-CHM-02", description="Rust Preventive Spray 500ml", hsn="3824", unit="CAN", ordered_qty="50", received_qty="50", accepted_qty="48", rejected_qty="2", unit_price="210.00"),
    ]
    p2_lines = [
        _line_entry(sku="MR-PKG-09", description="Stretch Film Roll 500mm x 300m", hsn="3920", unit="ROLL", ordered_qty="15", received_qty="15", accepted_qty="15", rejected_qty="0", unit_price="890.00"),
    ]
    all_lines = p1_lines + p2_lines
    totals = _compute_totals(all_lines, tax_mode="igst")

    headers = [
        ("S.No", 28, "C"),
        ("Item Description", 142, "L"),
        ("Code", 58, "L"),
        ("Ordered", 42, "R"),
        ("Received", 44, "R"),
        ("Accepted", 44, "R"),
        ("Rej.", 28, "R"),
        ("Unit", 34, "C"),
        ("Rate", 48, "R"),
        ("Total", 55, "R"),
    ]

    def _to_rows(items, start):
        return [
            [
                [str(start + i)],
                [ln["description"]],
                [ln["sku"]],
                [ln["ordered_qty"]],
                [ln["received_qty"]],
                [ln["accepted_qty"]],
                [ln["rejected_qty"]],
                [ln["unit"]],
                [_format_inr_indian(_d(ln["unit_price"]))],
                [_format_inr_indian(_d(ln["line_amount"]))],
            ]
            for i, ln in enumerate(items)
        ]

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)

    c.setFont("Helvetica-Bold", 14)
    c.drawString(36, 798, "MATERIAL RECEIPT VOUCHER (GRN)")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 800, "SAMPLE - DEMO DATA | Page 1 of 2")
    c.setFont("Helvetica", 8.8)
    c.drawString(36, 766, "MRV No.: MRV-2026-302")
    c.drawString(245, 766, "Receipt Date: 18/11/2026")
    c.drawString(36, 749, "Against Order: LGC/PO/2026/512")
    c.drawString(245, 749, "Received By: Gate Stores (Demo)")
    c.drawString(430, 749, "Currency: INR")

    c.setFont("Helvetica-Bold", 8.6)
    c.drawString(36, 720, "Supplier")
    c.drawString(305, 720, "Received At (Buyer)")
    c.setFont("Helvetica", 8.4)
    c.drawString(36, 706, "Surya Chemicals Demo Industries")
    c.drawString(36, 693, "GSTIN: 24AABCS2233H1Z5")
    c.drawString(305, 706, "Indus Logistics Demo Pvt Ltd")
    c.drawString(305, 693, "GSTIN: 07AABCI5544L1Z9")

    y1 = _draw_table_grid(c, 36, 666, headers, _to_rows(p1_lines, 1), header_fill="#f1f5f9", font_size=7.4)
    c.setFont("Helvetica-Oblique", 8)
    c.drawRightString(PAGE_W - 36, y1 - 16, "Page 1 ends - continued on page 2")
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 held-out fixture (H3_receiving_voucher_grn)")
    c.showPage()

    c.setFont("Helvetica-Bold", 11)
    c.drawString(36, 798, "MATERIAL RECEIPT VOUCHER (Continued)")
    c.setFont("Helvetica", 8)
    c.drawRightString(PAGE_W - 36, 800, "SAMPLE - DEMO DATA | Page 2 of 2")
    y2 = _draw_table_grid(c, 36, 768, headers, _to_rows(p2_lines, 3), header_fill="#f1f5f9", font_size=7.4)

    ty = y2 - 20
    c.setFont("Helvetica", 8.8)
    c.drawString(345, ty, "Taxable Subtotal")
    c.drawRightString(555, ty, _format_inr_indian(_d(totals["taxable_subtotal"])))
    c.drawString(345, ty - 14, "IGST 18%")
    c.drawRightString(555, ty - 14, _format_inr_indian(_d(totals["igst"])))
    c.setFont("Helvetica-Bold", 9.4)
    c.drawString(345, ty - 30, "Total Accepted Value")
    c.drawRightString(555, ty - 30, _format_inr_indian(_d(totals["stated_total"])))
    _draw_demo_footer(c, "SAMPLE - DEMO DATA | Synthetic Phase 3.3 held-out fixture (H3_receiving_voucher_grn)")
    c.save()

    gt = {
        "id": "H3_receiving_voucher_grn",
        "split": "held_out",
        "layout_family": "H3_receiving_voucher_grn",
        "source": "synthetic_independent",
        "expected_doc_type": "goods_received_note",
        "expected_fields": {
            "document_number": "MRV-2026-302",
            "document_date": "2026-11-18",
            "po_reference": "LGC/PO/2026/512",
            "received_by": "Gate Stores (Demo)",
            "currency": "INR",
            "supplier_name": "Surya Chemicals Demo Industries",
            "supplier_gstin": "24AABCS2233H1Z5",
            "buyer_name": "Indus Logistics Demo Pvt Ltd",
            "buyer_gstin": "07AABCI5544L1Z9",
            **totals,
        },
        "expected_line_items": all_lines,
    }
    return buf.getvalue(), gt


def generate_corpus(out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    docs_dir = out_dir / "documents"
    gt_dir = out_dir / "ground_truth"
    docs_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)

    builders = [
        (build_d1_gst_boxed_invoice, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("scanned_pdf", ".pdf", "application/pdf", lambda b: _pdf_to_scanned(b, dpi=150, rotate=0.7, quality=74)),
        ]),
        (build_d2_two_column_po, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("png", ".png", "image/png", lambda b: _pdf_to_image(b, fmt="PNG", dpi=150, rotate=0.0)),
        ]),
        (build_d3_warehouse_grn, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("scanned_pdf", ".pdf", "application/pdf", lambda b: _pdf_to_scanned(b, dpi=150, rotate=0.6, quality=76)),
        ]),
        (build_d4_multipage_gst_invoice, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("mixed_pdf", ".pdf", "application/pdf", lambda b: _pdf_to_mixed(b, scan_pages={2}, dpi=150, rotate=0.5)),
        ]),
        (build_h1_compact_tally_invoice, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("scanned_pdf", ".pdf", "application/pdf", lambda b: _pdf_to_scanned(b, dpi=150, rotate=0.9, quality=72)),
            ("jpeg", ".jpg", "image/jpeg", lambda b: _pdf_to_image(b, fmt="JPEG", dpi=150, rotate=0.5)),
        ]),
        (build_h2_corporate_po, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("png", ".png", "image/png", lambda b: _pdf_to_image(b, fmt="PNG", dpi=150, rotate=0.0)),
        ]),
        (build_h3_receiving_voucher_grn, [
            ("native_pdf", ".pdf", "application/pdf", lambda b: b),
            ("scanned_pdf", ".pdf", "application/pdf", lambda b: _pdf_to_scanned(b, dpi=150, rotate=0.6, quality=75)),
        ]),
    ]

    manifest_entries: list[dict[str, Any]] = []
    for builder, variants in builders:
        base_pdf, base_gt = builder()
        for variant_name, ext, media_type, transform in variants:
            doc_id = f"{base_gt['id']}__{variant_name}"
            file_name = f"{doc_id}{ext}"
            data = transform(base_pdf)
            (docs_dir / file_name).write_bytes(data)
            gt = dict(base_gt)
            gt["doc_id"] = doc_id
            gt["variant"] = variant_name
            gt["file"] = file_name
            gt["media_type"] = media_type
            # Build explicit 4-state expectation metadata:
            #   expected_present | explicitly_absent | not_applicable
            # (expected_missing is assigned by evaluate_extraction.py at evaluation time).
            all_header_keys = (
                "document_number", "document_date", "delivery_date", "po_reference",
                "grn_reference", "received_by", "place_of_supply", "currency",
                "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin",
                "taxable_subtotal", "discounts", "other_charges",
                "cgst", "sgst", "igst", "stated_total",
            )
            doc_type = gt["expected_doc_type"]
            header_not_applicable = {
                "purchase_order": {"grn_reference", "received_by", "place_of_supply"},
                "goods_received_note": {"delivery_date", "grn_reference", "place_of_supply"},
                "supplier_tax_invoice": {"delivery_date", "received_by"},
            }[doc_type]
            absent_hdr = gt.get("absent_header_fields", {})
            gt["field_expectations"] = {}
            for hk in all_header_keys:
                if hk in gt["expected_fields"]:
                    gt["field_expectations"][hk] = "expected_present"
                elif hk in absent_hdr:
                    gt["field_expectations"][hk] = "explicitly_absent"
                elif hk in header_not_applicable:
                    gt["field_expectations"][hk] = "not_applicable"
                else:
                    gt["field_expectations"][hk] = "explicitly_absent"

            all_line_keys = (
                "sku", "description", "quantity", "ordered_qty", "received_qty",
                "accepted_qty", "rejected_qty", "unit", "unit_price", "tax_rate", "line_amount",
            )
            line_not_applicable = (
                {"quantity"}
                if doc_type == "goods_received_note"
                else {"ordered_qty", "received_qty", "accepted_qty", "rejected_qty"}
            )
            absent_cols = gt.get("absent_line_columns", {})
            # Note: D2/H2/H3 do not print tax_rate column on the source table.
            printed_tax_col = doc_type == "supplier_tax_invoice"
            gt["line_expectations"] = []
            for row in gt["expected_line_items"]:
                row_exp: dict[str, str] = {}
                for lk in all_line_keys:
                    if lk in line_not_applicable:
                        row_exp[lk] = "not_applicable"
                    elif lk in absent_cols:
                        row_exp[lk] = "explicitly_absent"
                    elif lk == "tax_rate" and not printed_tax_col:
                        row_exp[lk] = "explicitly_absent"
                    elif row.get(lk) is None:
                        row_exp[lk] = "explicitly_absent"
                    else:
                        row_exp[lk] = "expected_present"
                gt["line_expectations"].append(row_exp)

            (gt_dir / f"{doc_id}.json").write_text(json.dumps(gt, indent=2) + "\n", encoding="utf-8")
            manifest_entries.append({
                "doc_id": doc_id,
                "split": gt["split"],
                "layout_family": gt["layout_family"],
                "doc_type": gt["expected_doc_type"],
                "variant": variant_name,
                "file": file_name,
                "media_type": media_type,
                "gt_file": f"{doc_id}.json",
            })

    manifest = {
        "corpus_version": CORPUS_VERSION,
        "source_note": "Independently designed synthetic evaluation fixtures with Decimal ground truth. Not real-world supplier records.",
        "total_documents": len(manifest_entries),
        "dev_count": sum(1 for e in manifest_entries if e["split"] == "dev"),
        "held_out_count": sum(1 for e in manifest_entries if e["split"] == "held_out"),
        "entries": manifest_entries,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Phase 3.3 evaluation corpus.")
    parser.add_argument("--out", required=True, help="Output folder outside tracked data.")
    args = parser.parse_args(argv)
    manifest = generate_corpus(Path(args.out))
    print(f"Generated {manifest['total_documents']} docs (dev={manifest['dev_count']}, held_out={manifest['held_out_count']}) -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
