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
    generic: bool = False
    boundaries: list[tuple[float, float]] | None = None


_GENERIC_COLUMN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "line_no": ("sr.", "sr", "sl.", "sl", "s.no", "sno", "line", "line no", "no.", "#"),
    "sku": ("item code", "code", "sku", "part no", "part no.", "part code", "material code", "product code", "item no"),
    "description": (
        "description of goods",
        "item description",
        "material description",
        "description",
        "particulars",
        "item name",
        "product",
        "goods",
        "item",
    ),
    "hsn": ("hsn/sac", "hsn code", "hsn", "sac"),
    "ordered_qty": ("ordered qty", "ordered", "po qty"),
    "received_qty": ("received qty", "received", "challan qty"),
    "accepted_qty": ("accepted qty", "accepted"),
    "rejected_qty": ("rejected qty", "rejected", "rej.", "rej"),
    "quantity": ("billed qty", "invoiced qty", "quantity", "qty"),
    "unit": ("uom", "u/m", "unit", "per"),
    "unit_price": (
        "unit rate (inr)",
        "unit price (inr)",
        "rate (inr)",
        "unit rate",
        "unit price",
        "unit cost",
        "rate",
        "price",
    ),
    "tax_rate": ("gst %", "gst%", "gst", "tax %", "tax rate", "tax"),
    "line_amount": (
        "amount (inr)",
        "line amount",
        "line value",
        "line total",
        "extended price",
        "taxable value",
        "amount",
        "value",
        "total",
    ),
}

_STOP_ROW_PREFIXES = (
    "sub total",
    "subtotal",
    "taxable subtotal",
    "taxable amount",
    "total taxable",
    "goods total",
    "less: discount",
    "less discount",
    "discount",
    "freight",
    "shipping",
    "packing & forwarding",
    "other charges",
    "cgst",
    "sgst",
    "igst",
    "add: cgst",
    "add: sgst",
    "add: igst",
    "grand total",
    "net total",
    "invoice total",
    "total invoice",
    "total payable",
    "total value",
    "total accepted",
    "amount payable",
    "amount in words",
    "bank details",
    "terms",
    "note:",
    "remarks:",
    "authorized signatory",
    "continued on",
    "page ",
    "sample - demo data",
)


def _match_column_role(text: str) -> str | None:
    cleaned = _norm_header(text).strip(":").strip()
    squashed = cleaned.replace(" ", "")
    for role, synonyms in _GENERIC_COLUMN_SYNONYMS.items():
        for syn in synonyms:
            if cleaned == syn or squashed == syn.replace(" ", ""):
                return role
    return None


def _detect_generic_layout(groups: list[list[TextFragment]], doc_type: str | None = None) -> LayoutMatch | None:
    """Detect a table header row semantically without relying on fixed templates."""
    best: tuple[int, list[tuple[TextFragment, str]]] | None = None
    for group in groups:
        if len(group) < 3:
            continue
        ordered = sorted(group, key=lambda f: f.x0)
        matched: list[tuple[TextFragment, str]] = []
        seen_roles: set[str] = set()
        for frag in ordered:
            role = _match_column_role(frag.text)
            if role is None or role in seen_roles:
                continue
            seen_roles.add(role)
            matched.append((frag, role))
        if len(matched) < 4:
            continue
        if "description" not in seen_roles and "sku" not in seen_roles:
            continue
        if not (seen_roles & {"line_amount", "unit_price", "quantity", "accepted_qty", "received_qty"}):
            continue
        if best is None or len(matched) > best[0]:
            best = (len(matched), matched)

    if best is None:
        return None
    matched = best[1]
    roles = {role for _, role in matched}
    if doc_type == "purchase_order":
        doc_key = "po"
    elif doc_type == "goods_received_note":
        doc_key = "grn"
    elif doc_type == "supplier_tax_invoice":
        doc_key = "invoice"
    elif roles & {"ordered_qty", "received_qty", "accepted_qty", "rejected_qty"}:
        doc_key = "grn"
    elif "tax_rate" in roles:
        doc_key = "invoice"
    else:
        doc_key = "po"

    # Compute dynamic column boundaries from adjacent header cells.
    # For left-aligned text/code columns (description, sku, hsn), anchoring the
    # split just left of the next column header prevents wide descriptions from
    # bleeding across the midpoint into the SKU/code column (and vice versa).
    left_anchored_next = {"sku", "description", "hsn"}
    boundaries: list[tuple[float, float]] = []
    columns: list[TableColumn] = []
    for idx, (frag, role) in enumerate(matched):
        if idx == 0:
            start = max(0.0, frag.x0 - 20.0)
        else:
            prev_frag, prev_role = matched[idx - 1]
            gap = frag.x0 - prev_frag.x1
            if role in left_anchored_next and prev_role in left_anchored_next and gap > 0:
                start = frag.x0 - min(4.0, gap * 0.15)
            else:
                start = (prev_frag.x1 + frag.x0) / 2.0
        if idx == len(matched) - 1:
            end = frag.x1 + 24.0
        else:
            next_frag, next_role = matched[idx + 1]
            gap = next_frag.x0 - frag.x1
            if next_role in left_anchored_next and role in left_anchored_next and gap > 0:
                end = next_frag.x0 - min(4.0, gap * 0.15)
            else:
                end = (frag.x1 + next_frag.x0) / 2.0
        if end <= start:
            end = start + max(12.0, frag.x1 - frag.x0)
        boundaries.append((round(start, 2), round(end, 2)))
        align = "R" if role in (QUANTITY_FIELDS + MONEY_FIELDS + ("tax_rate",)) else "L"
        columns.append(TableColumn(frag.text.strip(), round(end - start, 2), align, role))

    return LayoutMatch(
        template="GENERIC",
        doc_key=doc_key,
        header_y0=min(f.y0 for f, _ in matched),
        header_y0_max=max(f.y0 for f, _ in matched),
        x0=boundaries[0][0],
        columns=columns,
        generic=True,
        boundaries=boundaries,
    )


def detect_layout(
    fragments: list[TextFragment],
    *,
    y_tolerance: float = 2.5,
    doc_type: str | None = None,
) -> LayoutMatch | None:
    """Find a known table header row (A/B/C first, then semantic fallback)."""
    # On OCR pages (wider y_tolerance), compare against the group's running mean
    # y0 so mildly tilted headers stay in one row across full page width.
    use_mean = y_tolerance > 3.0
    groups: list[list[TextFragment]] = []
    for frag in sorted(fragments, key=lambda f: (f.y0, f.x0)):
        if groups:
            ref_y = (
                sum(f.y0 for f in groups[-1]) / len(groups[-1])
                if use_mean
                else groups[-1][0].y0
            )
            if abs(frag.y0 - ref_y) <= y_tolerance:
                groups[-1].append(frag)
                continue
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
    return _detect_generic_layout(groups, doc_type=doc_type)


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


def _is_stop_row_text(text: str, *, is_ocr: bool = False) -> bool:
    norm = _norm_header(text)
    if not norm:
        return False
    squashed = norm.replace(" ", "") if is_ocr else ""
    for prefix in _STOP_ROW_PREFIXES:
        if norm.startswith(prefix):
            return True
        if is_ocr and squashed.startswith(prefix.replace(" ", "")):
            return True
    return False


def _cluster_rows(
    words,
    header_y0: float,
    x0: float,
    *,
    x1: float | None = None,
    y_tolerance: float = 3.0,
    is_ocr: bool = False,
    header_y0_max: float | None = None,
    generic: bool = False,
) -> list[list]:
    """Pick row clusters directly below the header, stopping at the totals box."""
    # On skewed OCR scans the header row tilts slightly across the page; use
    # the lowest header cell y0 as the cutoff so header words never become row 0.
    cutoff_y = (header_y0_max if (is_ocr and header_y0_max is not None) else header_y0) + 4.0
    right_limit = x1 if x1 is not None else (x0 + TABLE_WIDTH + 1.0)
    table_words = []
    for word in words:
        if not is_ocr and not generic and (word.x1 < 30.0 or (word.x1 - word.x0) > 150.0):
            continue
        if not is_ocr and generic and (word.x1 - word.x0) > 260.0:
            continue
        center = (word.x0 + word.x1) / 2.0
        if center < x0 - 1.0 or center > right_limit + 1.0:
            continue
        if word.y0 <= cutoff_y:
            continue
        table_words.append(word)
    table_words.sort(key=lambda w: (w.y0, w.x0))

    clusters: list[list] = []
    for word in table_words:
        if clusters:
            ref_y = (
                sum(w.y0 for w in clusters[-1]) / len(clusters[-1])
                if is_ocr
                else clusters[-1][0].y0
            )
            if abs(word.y0 - ref_y) <= y_tolerance:
                clusters[-1].append(word)
                continue
        clusters.append([word])

    rows: list[list] = []
    previous_y: float | None = None
    first_gap_limit = 34.0 if generic else 25.0
    row_gap_limit = 32.0 if generic else 20.0
    min_gap = 5.0 if generic else 8.0
    for cluster in clusters:
        cluster_y = cluster[0].y0
        if generic:
            joined = " ".join(w.text for w in sorted(cluster, key=lambda w: w.x0))
            if _is_stop_row_text(joined, is_ocr=is_ocr):
                break
        if previous_y is None:
            if 4.0 < cluster_y - header_y0 <= first_gap_limit:
                rows.append(cluster)
                previous_y = cluster_y
            continue
        gap = cluster_y - previous_y
        if min_gap <= gap <= row_gap_limit:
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
    if field_name == "sku" and raw.strip() in ("-", "—", "N/A", "n/a"):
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


def _extract_generic_rows(page: PageText, match: LayoutMatch, *, start_index: int) -> list[ExtractedRow]:
    import re

    is_ocr = page.method == "ocr"
    boundaries = match.boundaries or []
    x1 = boundaries[-1][1] if boundaries else match.x0 + TABLE_WIDTH
    row_clusters = _cluster_rows(
        page.words,
        match.header_y0,
        match.x0,
        x1=x1,
        y_tolerance=6.5 if is_ocr else 3.5,
        is_ocr=is_ocr,
        header_y0_max=match.header_y0_max,
        generic=True,
    )
    sku_inline_re = re.compile(r"^(?:sku|part\s*no\.?|code)\s*:\s*(.+)$", re.IGNORECASE)
    extracted: list[ExtractedRow] = []
    known_keys = {
        "sku",
        "description",
        "unit",
        "quantity",
        "ordered_qty",
        "received_qty",
        "accepted_qty",
        "rejected_qty",
        "unit_price",
        "tax_rate",
        "line_amount",
    }

    for cluster in row_clusters:
        cells: list[list] = [[] for _ in match.columns]
        for word in cluster:
            center = (word.x0 + word.x1) / 2.0
            for col_index, (start, end) in enumerate(boundaries):
                if start <= center < end:
                    cells[col_index].append(word)
                    break

        raw_all: dict[str, str | None] = {}
        for col, cell_words in zip(match.columns, cells):
            text = " ".join(w.text for w in sorted(cell_words, key=lambda w: w.x0)).strip()
            raw_all[col.field_name] = text or None

        has_numeric = any(
            raw_all.get(k) for k in ("line_amount", "unit_price", "quantity", "accepted_qty", "received_qty", "ordered_qty")
        )
        desc_text = raw_all.get("description")
        sku_text = raw_all.get("sku")
        cluster_bbox = [
            round(min(w.x0 for w in cluster), 2),
            round(min(w.y0 for w in cluster), 2),
            round(max(w.x1 for w in cluster), 2),
            round(max(w.y1 for w in cluster), 2),
        ]
        scores = [w.confidence for w in cluster if getattr(w, "confidence", None) is not None]
        cluster_conf = round(min(scores), 4) if (is_ocr and scores) else None

        # Continuation line for multiline description or inline "SKU: ..." line.
        if not has_numeric and extracted:
            prev = extracted[-1]
            if desc_text:
                m_sku = sku_inline_re.match(desc_text.strip())
                if m_sku and not prev.raw.get("sku"):
                    sku_val = m_sku.group(1).strip()
                    prev.raw["sku"] = sku_val
                    prev.norm["sku"] = sku_val.upper()
                else:
                    merged_desc = f"{prev.raw.get('description') or ''} {desc_text}".strip()
                    prev.raw["description"] = merged_desc
                    prev.norm["description"] = " ".join(merged_desc.lower().split())
            if sku_text and not prev.raw.get("sku"):
                sku_clean = sku_text.strip()
                if sku_clean not in ("-", "—"):
                    prev.raw["sku"] = sku_clean
                    prev.norm["sku"] = sku_clean.upper()
            prev.bbox = [
                round(min(prev.bbox[0], cluster_bbox[0]), 2),
                round(min(prev.bbox[1], cluster_bbox[1]), 2),
                round(max(prev.bbox[2], cluster_bbox[2]), 2),
                round(max(prev.bbox[3], cluster_bbox[3]), 2),
            ]
            if cluster_conf is not None:
                prev.confidence = (
                    min(prev.confidence, cluster_conf)
                    if prev.confidence is not None
                    else cluster_conf
                )
            continue

        if not has_numeric:
            continue

        # Normalize raw/norm only for canonical LineItem fields.
        raw: dict[str, str | None] = {}
        for col in match.columns:
            if col.field_name not in known_keys:
                continue
            val = raw_all.get(col.field_name)
            if col.field_name == "sku" and val and val.strip() in ("-", "—"):
                val = None
            raw[col.field_name] = val

        flags: list[str] = []
        if not raw.get("description"):
            flags.append("missing_description")
        norm = {
            k: _norm_value(k, raw.get(k), flags)
            for k in raw
        }
        # Avoid trailing footer rows that happened to hold one stray number.
        if not raw.get("description") and not raw.get("sku"):
            continue
        extracted.append(
            ExtractedRow(
                row_index=start_index + len(extracted),
                page=page.number,
                bbox=cluster_bbox,
                raw=raw,
                norm=norm,
                validation_flags=flags,
                method=page.method,
                confidence=cluster_conf,
            )
        )
    return extracted


def extract_table_rows(
    page: PageText, match: LayoutMatch, *, start_index: int = 0
) -> list[ExtractedRow]:
    """Extract line-item rows for a detected layout using word coordinates.

    start_index keeps row numbering continuous across pages of one document.
    """
    if match.generic:
        return _extract_generic_rows(page, match, start_index=start_index)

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
