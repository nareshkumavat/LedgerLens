"""Line-item table extraction from PyMuPDF word coordinates.

Three synthetic layouts (templates A, B and C) are supported first. Each layout
describes its column headers, widths and field keys, so a new layout can be added
by adding one entry to LAYOUTS. No extraction logic is fitted to one document only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.services.extract.native_pdf import PageText, TextFragment
from app.utils.money import (
    normalize_money,
    normalize_quantity,
    normalize_tax_rate,
)

TEMPLATES = ("A", "B", "C")
TABLE_LEFT = {"A": 40.0, "B": 54.0, "C": 44.0}
TABLE_WIDTH = 500.0
ROW_HEIGHT_HINT = 15.0
ROW_BAND_TOLERANCE = 4.0
MAX_ROWS = 30


@dataclass(frozen=True)
class TableColumn:
    header: str
    width: float
    align: str
    field_name: str


# Mirrors tools/generate_samples.py COLUMN_DEFS for the three synthetic templates.
LAYOUTS: dict[tuple[str, str], list[TableColumn]] = {
    ("A", "po"): [
        TableColumn("Item Code", 64, "L", "sku"),
        TableColumn("Description", 200, "L", "description"),
        TableColumn("Qty", 40, "R", "quantity"),
        TableColumn("Unit", 36, "C", "unit"),
        TableColumn("Rate (INR)", 70, "R", "unit_price"),
        TableColumn("Amount (INR)", 90, "R", "line_amount"),
    ],
    ("A", "grn"): [
        TableColumn("Item Code", 60, "L", "sku"),
        TableColumn("Description", 122, "L", "description"),
        TableColumn("Received Qty", 58, "R", "received_qty"),
        TableColumn("Accepted Qty", 58, "R", "accepted_qty"),
        TableColumn("Rejected", 46, "R", "rejected_qty"),
        TableColumn("Unit", 32, "C", "unit"),
        TableColumn("Rate (INR)", 56, "R", "unit_price"),
        TableColumn("Amount (INR)", 68, "R", "line_amount"),
    ],
    ("A", "invoice"): [
        TableColumn("Item Code", 64, "L", "sku"),
        TableColumn("Description", 184, "L", "description"),
        TableColumn("Qty", 36, "R", "quantity"),
        TableColumn("Unit", 34, "C", "unit"),
        TableColumn("Rate (INR)", 66, "R", "unit_price"),
        TableColumn("GST %", 40, "R", "tax_rate"),
        TableColumn("Amount (INR)", 76, "R", "line_amount"),
    ],
    ("B", "po"): [
        TableColumn("Code", 56, "L", "sku"),
        TableColumn("Description", 202, "L", "description"),
        TableColumn("UOM", 34, "C", "unit"),
        TableColumn("Unit Price (INR)", 76, "R", "unit_price"),
        TableColumn("Qty", 36, "R", "quantity"),
        TableColumn("Line Value (INR)", 96, "R", "line_amount"),
    ],
    ("B", "grn"): [
        TableColumn("Code", 52, "L", "sku"),
        TableColumn("Description", 124, "L", "description"),
        TableColumn("Ordered Qty", 52, "R", "ordered_qty"),
        TableColumn("Accepted Qty", 54, "R", "accepted_qty"),
        TableColumn("Rejected", 44, "R", "rejected_qty"),
        TableColumn("UOM", 30, "C", "unit"),
        TableColumn("Rate (INR)", 62, "R", "unit_price"),
        TableColumn("Value (INR)", 82, "R", "line_amount"),
    ],
    ("B", "invoice"): [
        TableColumn("Code", 54, "L", "sku"),
        TableColumn("Description", 186, "L", "description"),
        TableColumn("UOM", 32, "C", "unit"),
        TableColumn("Qty", 34, "R", "quantity"),
        TableColumn("Unit Price (INR)", 76, "R", "unit_price"),
        TableColumn("GST %", 38, "R", "tax_rate"),
        TableColumn("Line Total (INR)", 80, "R", "line_amount"),
    ],
    ("C", "po"): [
        TableColumn("Description", 200, "L", "description"),
        TableColumn("Item Code", 62, "L", "sku"),
        TableColumn("Quantity", 44, "R", "quantity"),
        TableColumn("Unit", 38, "C", "unit"),
        TableColumn("Unit Rate (INR)", 72, "R", "unit_price"),
        TableColumn("Amount (INR)", 84, "R", "line_amount"),
    ],
    ("C", "grn"): [
        TableColumn("Description", 128, "L", "description"),
        TableColumn("Item Code", 58, "L", "sku"),
        TableColumn("Received", 50, "R", "received_qty"),
        TableColumn("Accepted", 50, "R", "accepted_qty"),
        TableColumn("Rejected", 46, "R", "rejected_qty"),
        TableColumn("Unit", 32, "C", "unit"),
        TableColumn("Rate (INR)", 62, "R", "unit_price"),
        TableColumn("Amount (INR)", 74, "R", "line_amount"),
    ],
    ("C", "invoice"): [
        TableColumn("Description", 190, "L", "description"),
        TableColumn("Item Code", 58, "L", "sku"),
        TableColumn("Qty", 40, "R", "quantity"),
        TableColumn("Unit", 34, "C", "unit"),
        TableColumn("Rate (INR)", 64, "R", "unit_price"),
        TableColumn("GST %", 40, "R", "tax_rate"),
        TableColumn("Amount (INR)", 74, "R", "line_amount"),
    ],
}

for _key, _cols in LAYOUTS.items():
    assert sum(col.width for col in _cols) == TABLE_WIDTH, _key

DOC_KEY_TO_TYPE = {
    "po": "purchase_order",
    "grn": "goods_received_note",
    "invoice": "supplier_tax_invoice",
}

QUANTITY_FIELDS = ("quantity", "ordered_qty", "received_qty", "accepted_qty", "rejected_qty")
MONEY_FIELDS = ("unit_price", "line_amount")


def _norm_header(text: str) -> str:
    return " ".join(str(text).lower().split())


@dataclass
class LayoutMatch:
    template: str
    doc_key: str
    header_y0: float
    x0: float
    columns: list[TableColumn]
    header_y0_max: float | None = None


def detect_layout(fragments: list[TextFragment], *, y_tolerance: float = 2.5) -> LayoutMatch | None:
    """Find a known table header row and return its layout description."""
    groups: list[list[TextFragment]] = []
    for frag in sorted(fragments, key=lambda f: (f.y0, f.x0)):
        if groups and abs(frag.y0 - groups[-1][0].y0) <= y_tolerance:
            groups[-1].append(frag)
        else:
            groups.append([frag])
    # PyMuPDF can merge nearby header labels into one text fragment, so the
    # comparison ignores spaces and matches the ordered header text only.
    wanted = {
        _norm_header(" ".join(col.header for col in cols)).replace(" ", ""): (key, cols)
        for key, cols in LAYOUTS.items()
    }
    for group in groups:
        ordered = sorted(group, key=lambda f: f.x0)
        line = _norm_header(" ".join(f.text for f in ordered)).replace(" ", "")
        if line in wanted:
            (template, doc_key), cols = wanted[line]
            return LayoutMatch(
                template=template,
                doc_key=doc_key,
                header_y0=min(f.y0 for f in group),
                header_y0_max=max(f.y0 for f in group),
                x0=TABLE_LEFT[template],
                columns=list(cols),
            )
    return None


@dataclass
class ExtractedRow:
    row_index: int
    page: int
    bbox: list[float]
    raw: dict[str, str | None] = field(default_factory=dict)
    norm: dict[str, str | None] = field(default_factory=dict)
    validation_flags: list[str] = field(default_factory=list)
    method: str = "native"
    confidence: float | None = None


def _cluster_rows(
    words,
    header_y0: float,
    x0: float,
    *,
    y_tolerance: float = 3.0,
    is_ocr: bool = False,
    header_y0_max: float | None = None,
) -> list[list]:
    """Pick row clusters directly below the header, stopping at the totals box."""
    # On skewed OCR scans the header row tilts slightly across the page; use
    # the lowest header cell y0 as the cutoff so header words never become row 0.
    cutoff_y = (header_y0_max if (is_ocr and header_y0_max is not None) else header_y0) + 4.0
    table_words = []
    for word in words:
        if not is_ocr and (word.x1 < 30.0 or (word.x1 - word.x0) > 150.0):
            continue
        center = (word.x0 + word.x1) / 2.0
        if center < x0 - 1.0 or center > x0 + TABLE_WIDTH + 1.0:
            continue
        if word.y0 <= cutoff_y:
            continue
        table_words.append(word)
    table_words.sort(key=lambda w: (w.y0, w.x0))

    clusters: list[list] = []
    for word in table_words:
        if clusters and abs(word.y0 - clusters[-1][0].y0) <= y_tolerance:
            clusters[-1].append(word)
        else:
            clusters.append([word])

    rows: list[list] = []
    previous_y: float | None = None
    for cluster in clusters:
        cluster_y = cluster[0].y0
        if previous_y is None:
            if 4.0 < cluster_y - header_y0 <= 25.0:
                rows.append(cluster)
                previous_y = cluster_y
            continue
        gap = cluster_y - previous_y
        if 8.0 <= gap <= 20.0:
            rows.append(cluster)
            previous_y = cluster_y
            if len(rows) >= MAX_ROWS:
                break
        else:
            break
    return rows


def _norm_value(field_name: str, raw: str | None, flags: list[str]) -> str | None:
    if raw is None or raw == "":
        return None
    try:
        if field_name in QUANTITY_FIELDS:
            return normalize_quantity(raw, field_name)
        if field_name in MONEY_FIELDS:
            return normalize_money(raw, field_name)
        if field_name == "tax_rate":
            return normalize_tax_rate(raw, field_name)
    except ValueError:
        if f"{field_name}_unparsed" not in flags:
            flags.append(f"{field_name}_unparsed")
        return None
    if field_name == "sku":
        return raw.strip().upper()
    if field_name == "description":
        return " ".join(raw.lower().split())
    if field_name == "unit":
        return raw.strip().upper()
    return raw.strip()


def extract_table_rows(
    page: PageText, match: LayoutMatch, *, start_index: int = 0
) -> list[ExtractedRow]:
    """Extract line-item rows for a detected layout using word coordinates.

    start_index keeps row numbering continuous across pages of one document.
    """
    is_ocr = page.method == "ocr"
    row_clusters = _cluster_rows(
        page.words,
        match.header_y0,
        match.x0,
        y_tolerance=6.5 if is_ocr else 3.0,
        is_ocr=is_ocr,
        header_y0_max=match.header_y0_max,
    )

    boundaries: list[tuple[float, float]] = []
    cursor = match.x0
    for col in match.columns:
        boundaries.append((cursor, cursor + col.width))
        cursor += col.width

    extracted: list[ExtractedRow] = []
    for offset, cluster in enumerate(row_clusters):
        row_index = start_index + offset
        cells: list[list] = [[] for _ in match.columns]
        for word in cluster:
            center = (word.x0 + word.x1) / 2.0
            for col_index, (start, end) in enumerate(boundaries):
                if start <= center < end:
                    cells[col_index].append(word)
                    break
        raw: dict[str, str | None] = {}
        for col, cell_words in zip(match.columns, cells):
            text = " ".join(w.text for w in sorted(cell_words, key=lambda w: w.x0)).strip()
            raw[col.field_name] = text or None
        flags: list[str] = []
        if raw.get("description") is None:
            flags.append("missing_description")
        norm = {
            col.field_name: _norm_value(col.field_name, raw.get(col.field_name), flags)
            for col in match.columns
        }
        row_bbox = [
            round(min(w.x0 for w in cluster), 2),
            round(min(w.y0 for w in cluster), 2),
            round(max(w.x1 for w in cluster), 2),
            round(max(w.y1 for w in cluster), 2),
        ]
        scores = [w.confidence for w in cluster if getattr(w, "confidence", None) is not None]
        confidence = round(min(scores), 4) if (is_ocr and scores) else None
        extracted.append(
            ExtractedRow(
                row_index=row_index,
                page=page.number,
                bbox=row_bbox,
                raw=raw,
                norm=norm,
                validation_flags=flags,
                method=page.method,
                confidence=confidence,
            )
        )
    return extracted
