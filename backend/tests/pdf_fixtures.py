"""ReportLab multi-page PDF fixtures for extraction tests.

These fixtures are generated in memory. They never touch samples/ or ground truth.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas as pdfcanvas

TABLE_WIDTH = 500.0
TWO = Decimal("0.01")

LAYOUT_A_INVOICE = {
    "left": 40.0,
    "columns": [
        ("Item Code", 64, "L", "sku"),
        ("Description", 184, "L", "description"),
        ("Qty", 36, "R", "quantity"),
        ("Unit", 34, "C", "unit"),
        ("Rate (INR)", 66, "R", "unit_price"),
        ("GST %", 40, "R", "tax_rate"),
        ("Amount (INR)", 76, "R", "line_amount"),
    ],
}
LAYOUT_C_INVOICE = {
    "left": 44.0,
    "columns": [
        ("Description", 190, "L", "description"),
        ("Item Code", 58, "L", "sku"),
        ("Qty", 40, "R", "quantity"),
        ("Unit", 34, "C", "unit"),
        ("Rate (INR)", 64, "R", "unit_price"),
        ("GST %", 40, "R", "tax_rate"),
        ("Amount (INR)", 74, "R", "line_amount"),
    ],
}


def _row(sku: str, description: str, qty: str, unit: str, price: str, amount: str, gst: str = "18%") -> dict:
    return {
        "sku": sku,
        "description": description,
        "quantity": qty,
        "unit": unit,
        "unit_price": price,
        "tax_rate": gst,
        "line_amount": amount,
    }


def _sum_totals(rows: list[dict]) -> dict:
    subtotal = sum((Decimal(row["line_amount"]) for row in rows), Decimal("0"))
    cgst = (subtotal * Decimal("0.09")).quantize(TWO, rounding=ROUND_HALF_UP)
    sgst = (subtotal * Decimal("0.09")).quantize(TWO, rounding=ROUND_HALF_UP)
    total = (subtotal + cgst + sgst).quantize(TWO, rounding=ROUND_HALF_UP)
    return {
        "subtotal": f"{subtotal:.2f}",
        "cgst": f"{cgst:.2f}",
        "sgst": f"{sgst:.2f}",
        "total": f"{total:.2f}",
    }


def _draw_cell(c, align: str, x: float, width: float, y: float, text: str) -> None:
    if align == "R":
        c.drawRightString(x + width - 2, y, text)
    elif align == "C":
        c.drawCentredString(x + width / 2.0, y, text)
    else:
        c.drawString(x + 2, y, text)


def _draw_header_fields(c, invoice_no: str = "INV-FIX-001", po_ref: str = "PO-FIX-001", grn_ref: str = "GRN-FIX-001") -> None:
    width, height = A4
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, height - 45, "Tax Invoice")
    c.setFont("Helvetica", 9)
    c.drawString(40, height - 70, f"Invoice No.: {invoice_no}")
    c.drawString(40, height - 84, "Invoice Date: 05-01-2027")
    c.drawString(40, height - 98, f"PO Reference: {po_ref}")
    c.drawString(40, height - 112, f"GRN Reference: {grn_ref}")
    c.drawString(40, height - 126, "Currency: INR")

    # Supplier party block.
    c.drawString(40, height - 160, "Supplier")
    c.drawString(40, height - 174, "Sample Fixture Traders")
    c.drawString(40, height - 188, "GSTIN: 33AAHFC3456P1Z5")
    # Buyer party block.
    c.drawString(300, height - 160, "Buyer")
    c.drawString(300, height - 174, "Fixture Buyer Works")
    c.drawString(300, height - 188, "GSTIN: 33AAAFB1234C1Z8")
    c.drawString(300, height - 202, "State: Tamil Nadu (33)")


def _draw_table(c, layout: dict, top_y: float, rows: list[dict]) -> float:
    left = layout["left"]
    columns = layout["columns"]
    cursor = left
    for label, width, align, _key in columns:
        _draw_cell(c, align, cursor, width, top_y, label)
        cursor += width
    y = top_y - 16
    for row in rows:
        cursor = left
        for _label, width, align, key in columns:
            _draw_cell(c, align, cursor, width, y, str(row[key]))
            cursor += width
        y -= 14
    return y


def _draw_totals(c, y: float, totals: dict) -> None:
    y = y - 42
    lines = [
        ("Taxable Subtotal (INR)", totals["subtotal"]),
        ("CGST (9%)", totals["cgst"]),
        ("SGST (9%)", totals["sgst"]),
        ("Total (INR)", totals["total"]),
    ]
    for label, value in lines:
        c.drawString(340, y, label)
        c.drawRightString(540, y, value)
        y -= 14


def _render(pages: list) -> bytes:
    buffer = BytesIO()
    c = pdfcanvas.Canvas(buffer, pagesize=A4)
    for draw_page in pages:
        draw_page(c)
        c.showPage()
    c.save()
    return buffer.getvalue()


ROWS_A = [
    _row("BR-100", "Ball Bearing 6205 ZZ", "5", "NOS", "100.00", "500.00"),
    _row("CW-200", "Copper Wire 2.5 sq mm", "10", "MTR", "50.00", "500.00"),
]
ROWS_B = [
    _row("GV-300", "Gate Valve 1 inch", "2", "NOS", "300.00", "600.00"),
    _row("HB-400", "Hex Bolt M10 x 40 mm", "4", "NOS", "100.00", "400.00"),
]
ROWS_C = [
    _row("AS-500", "Aluminium Sheet 3 mm", "3", "KG", "100.00", "300.00"),
]


def single_page_items_pdf() -> bytes:
    """All line items on page 1."""
    width, height = A4
    rows = ROWS_A

    def page(c):
        _draw_header_fields(c)
        end_y = _draw_table(c, LAYOUT_A_INVOICE, height - 260, rows)
        _draw_totals(c, end_y, _sum_totals(rows))

    return _render([page])


def continuation_pages_pdf() -> bytes:
    """Line items continue on page 2; page 2 repeats header info and table header."""
    width, height = A4
    rows_page1 = ROWS_A
    rows_page2 = ROWS_B
    all_rows = rows_page1 + rows_page2

    def page1(c):
        _draw_header_fields(c)
        _draw_table(c, LAYOUT_A_INVOICE, height - 260, rows_page1)

    def page2(c):
        _draw_header_fields(c)
        end_y = _draw_table(c, LAYOUT_A_INVOICE, height - 260, rows_page2)
        _draw_totals(c, end_y, _sum_totals(all_rows))

    return _render([page1, page2])


def header_only_page_one_pdf() -> bytes:
    """Header information is only on page 1; the table starts on page 2."""
    width, height = A4
    rows = ROWS_A + ROWS_C

    def page1(c):
        _draw_header_fields(c)
        c.drawString(40, height - 260, "Terms and conditions apply to this fixture invoice.")

    def page2(c):
        end_y = _draw_table(c, LAYOUT_A_INVOICE, height - 120, rows)
        _draw_totals(c, end_y, _sum_totals(rows))

    return _render([page1, page2])


def different_page_layouts_pdf() -> bytes:
    """Page 1 uses template A; page 2 continues with template C column order."""
    width, height = A4
    rows_page1 = ROWS_A
    rows_page2 = ROWS_B
    all_rows = rows_page1 + rows_page2

    def page1(c):
        _draw_header_fields(c)
        _draw_table(c, LAYOUT_A_INVOICE, height - 260, rows_page1)

    def page2(c):
        end_y = _draw_table(c, LAYOUT_C_INVOICE, height - 120, rows_page2)
        _draw_totals(c, end_y, _sum_totals(all_rows))

    return _render([page1, page2])


def empty_or_irrelevant_page_pdf() -> bytes:
    """Page 2 is irrelevant text; page 3 continues the table."""
    width, height = A4
    rows_page1 = ROWS_A
    rows_page3 = ROWS_B
    all_rows = rows_page1 + rows_page3

    def page1(c):
        _draw_header_fields(c)
        _draw_table(c, LAYOUT_A_INVOICE, height - 260, rows_page1)

    def page2(c):
        c.setFont("Helvetica", 11)
        c.drawString(40, height - 100, "Terms and conditions apply.")
        c.drawString(40, height - 120, "This page has no table and no invoice values.")

    def page3(c):
        end_y = _draw_table(c, LAYOUT_A_INVOICE, height - 120, rows_page3)
        _draw_totals(c, end_y, _sum_totals(all_rows))

    return _render([page1, page2, page3])


FIXTURES = {
    "single_page_items": (single_page_items_pdf, [1, 1], 2),
    "continuation_pages": (continuation_pages_pdf, [1, 1, 2, 2], 4),
    "header_only_page_one": (header_only_page_one_pdf, [2, 2, 2], 3),
    "different_page_layouts": (different_page_layouts_pdf, [1, 1, 2, 2], 4),
    "empty_or_irrelevant_page": (empty_or_irrelevant_page_pdf, [1, 1, 3, 3], 4),
}
