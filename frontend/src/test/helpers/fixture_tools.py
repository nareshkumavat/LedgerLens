"""Small test helper for frontend integration tests.

Commands:
  make <outdir>
      Write two invoice PDFs with the same layout and different supplier names.
  replace-upload <data_dir> <document_id> <pdf_path>
      Replace the stored upload file for a document. Used to simulate a source
      file change between two processing runs in the Vitest integration test.
"""
from __future__ import annotations

import sqlite3
import sys
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas as pdfcanvas

TABLE_WIDTH = 500.0
TWO = Decimal("0.01")
LAYOUT_A_INVOICE = {
    "left": 40.0,
    "columns": [
        ("Item Code", 64, "L"),
        ("Description", 184, "L"),
        ("Qty", 36, "R"),
        ("Unit", 34, "C"),
        ("Rate (INR)", 66, "R"),
        ("GST %", 40, "R"),
        ("Amount (INR)", 76, "R"),
    ],
}


def _draw_cell(c, align: str, x: float, width: float, y: float, text: str) -> None:
    if align == "R":
        c.drawRightString(x + width - 2, y, text)
    elif align == "C":
        c.drawCentredString(x + width / 2.0, y, text)
    else:
        c.drawString(x + 2, y, text)


def _draw_header_fields(c, supplier_name: str) -> None:
    width, height = A4
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, height - 45, "Tax Invoice")
    c.setFont("Helvetica", 9)
    c.drawString(40, height - 70, "Invoice No.: INV-FIX-101")
    c.drawString(40, height - 84, "Invoice Date: 05-01-2027")
    c.drawString(40, height - 98, "PO Reference: PO-FIX-101")
    c.drawString(40, height - 112, "GRN Reference: GRN-FIX-101")
    c.drawString(40, height - 126, "Currency: INR")
    c.drawString(40, height - 160, "Supplier")
    c.drawString(40, height - 174, supplier_name)
    c.drawString(40, height - 188, "GSTIN: 33AAHFC3456P1Z5")
    c.drawString(300, height - 160, "Buyer")
    c.drawString(300, height - 174, "Fixture Buyer Works")
    c.drawString(300, height - 188, "GSTIN: 33AAAFB1234C1Z8")
    c.drawString(300, height - 202, "State: Tamil Nadu (33)")


def _draw_table(c, top_y: float, rows: list[tuple[str, str, str, str, str, str, str]]) -> float:
    left = LAYOUT_A_INVOICE["left"]
    columns = LAYOUT_A_INVOICE["columns"]
    cursor = left
    for label, width, align in columns:
        _draw_cell(c, align, cursor, width, top_y, label)
        cursor += width
    y = top_y - 16
    for row in rows:
        cursor = left
        for value, (_label, width, align) in zip(row, columns):
            _draw_cell(c, align, cursor, width, y, str(value))
            cursor += width
        y -= 14
    return y


def _draw_totals(c, y: float, rows: list[tuple[str, str, str, str, str, str, str]]) -> None:
    subtotal = sum((Decimal(row[6]) for row in rows), Decimal("0"))
    cgst = (subtotal * Decimal("0.09")).quantize(TWO, rounding=ROUND_HALF_UP)
    sgst = (subtotal * Decimal("0.09")).quantize(TWO, rounding=ROUND_HALF_UP)
    total = (subtotal + cgst + sgst).quantize(TWO, rounding=ROUND_HALF_UP)
    y = y - 42
    for label, value in [
        ("Taxable Subtotal (INR)", f"{subtotal:.2f}"),
        ("CGST (9%)", f"{cgst:.2f}"),
        ("SGST (9%)", f"{sgst:.2f}"),
        ("Total (INR)", f"{total:.2f}"),
    ]:
        c.drawString(340, y, label)
        c.drawRightString(540, y, value)
        y -= 14


def make_pdf(supplier_name: str) -> bytes:
    width, height = A4
    rows = [
        ("BR-100", "Ball Bearing 6205 ZZ", "5", "NOS", "100.00", "18%", "500.00"),
        ("CW-200", "Copper Wire 2.5 sq mm", "10", "MTR", "50.00", "18%", "500.00"),
    ]
    buffer = BytesIO()
    c = pdfcanvas.Canvas(buffer, pagesize=A4)
    _draw_header_fields(c, supplier_name)
    end_y = _draw_table(c, height - 260, rows)
    _draw_totals(c, end_y, rows)
    c.showPage()
    c.save()
    return buffer.getvalue()


def make_fixtures(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "fixture_a.pdf").write_bytes(make_pdf("Sample Fixture Traders"))
    (outdir / "fixture_b.pdf").write_bytes(make_pdf("Changed Fixture Traders"))


def replace_upload(data_dir: Path, document_id: int, pdf_path: Path) -> None:
    db_path = data_dir / "app.db"
    connection = sqlite3.connect(str(db_path))
    try:
        row = connection.execute(
            "SELECT storage_key FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise SystemExit(f"Document {document_id} was not found in {db_path}")
    target = data_dir / "uploads" / row[0]
    target.write_bytes(pdf_path.read_bytes())
    print(row[0])


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "make":
        make_fixtures(Path(argv[1]))
        return 0
    if len(argv) >= 4 and argv[0] == "replace-upload":
        replace_upload(Path(argv[1]), int(argv[2]), Path(argv[3]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
