"""Header field and totals extraction from native PDF text fragments.

Field extraction uses transparent label maps per document type and layout geometry.
Every value keeps its page, bounding box and source text. No confidence score is
invented: native extraction always stores confidence = None.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.classify import (
    GOODS_RECEIVED_NOTE,
    PURCHASE_ORDER,
    SUPPLIER_TAX_INVOICE,
)
from app.services.extract.native_pdf import PageText, TextFragment, fragments_from_page
from app.utils.money import normalize_money, parse_date_dd_mm_yyyy

_COLON_RE = re.compile(r"^(?P<label>[^:]{1,60}):\s*(?P<value>.*)$")
_MONEY_RE = re.compile(r"^[\d,]+\.\d{2}$")
_CURRENCY_RE = re.compile(r"\bCurrency:\s*([A-Z]{3})\b")

SUPPLIER_LABELS = {"supplier", "vendor / supplier", "seller details"}
BUYER_LABELS = {"buyer", "buyer / customer", "buyer details"}

DATE_FIELDS = {"document_date", "delivery_date"}
MONEY_FIELDS = {"taxable_subtotal", "cgst", "sgst", "igst", "stated_total"}

FIELD_ORDER = [
    "document_number",
    "document_date",
    "delivery_date",
    "po_reference",
    "grn_reference",
    "received_by",
    "place_of_supply",
    "currency",
    "supplier_name",
    "supplier_gstin",
    "buyer_name",
    "buyer_gstin",
    "taxable_subtotal",
    "cgst",
    "sgst",
    "igst",
    "stated_total",
]

LABEL_MAPS: dict[str, dict[str, str]] = {
    PURCHASE_ORDER: {
        "po number": "document_number",
        "order ref": "document_number",
        "po no": "document_number",
        "po date": "document_date",
        "order date": "document_date",
        "issued on": "document_date",
        "expected delivery": "delivery_date",
        "required by": "delivery_date",
        "delivery due": "delivery_date",
        "currency": "currency",
    },
    GOODS_RECEIVED_NOTE: {
        "grn number": "document_number",
        "grn ref": "document_number",
        "receipt no": "document_number",
        "receipt date": "document_date",
        "received on": "document_date",
        "grn date": "document_date",
        "po reference": "po_reference",
        "against po": "po_reference",
        "po ref": "po_reference",
        "received by": "received_by",
        "goods received by": "received_by",
        "currency": "currency",
    },
    SUPPLIER_TAX_INVOICE: {
        "invoice no": "document_number",
        "invoice number": "document_number",
        "bill no": "document_number",
        "invoice date": "document_date",
        "bill date": "document_date",
        "dated": "document_date",
        "po reference": "po_reference",
        "customer po": "po_reference",
        "po ref": "po_reference",
        "grn reference": "grn_reference",
        "against grn": "grn_reference",
        "grn ref": "grn_reference",
        "currency": "currency",
    },
}


@dataclass
class ExtractedFieldData:
    field_name: str
    raw_value: str | None
    normalised_value: str | None
    page: int
    bbox: list[float]
    source_text: str
    validation_flags: list[str] = field(default_factory=list)
    method: str = "native"
    confidence: float | None = None


def _squash_key(text: str) -> str:
    return "".join(str(text).lower().split()).rstrip(".")


_SUPPLIER_SQUASHED = {_squash_key(label) for label in SUPPLIER_LABELS}
_BUYER_SQUASHED = {_squash_key(label) for label in BUYER_LABELS}
_LABEL_MAPS_SQUASHED: dict[str, dict[str, str]] = {
    doc_type: {_squash_key(k): v for k, v in mapping.items()}
    for doc_type, mapping in LABEL_MAPS.items()
}


def _combine_confidence(*values: float | None) -> float | None:
    present = [v for v in values if v is not None]
    return round(min(present), 4) if present else None


def _norm_label(text: str) -> str:
    text = text.strip().lower()
    while text.endswith("."):
        text = text[:-1].strip()
    return " ".join(text.split())


def _norm_full(text: str) -> str:
    return " ".join(str(text).strip().lower().split())


def _normalise(field_name: str, raw_value: str) -> tuple[str | None, list[str]]:
    raw = raw_value.strip()
    if not raw:
        return None, ["missing_value"]
    if raw.lower() == "not available":
        return None, ["value_not_available"]
    if field_name in DATE_FIELDS:
        iso = parse_date_dd_mm_yyyy(raw)
        if iso is None:
            return raw, ["date_unparsed"]
        return iso, []
    if field_name in MONEY_FIELDS:
        try:
            return normalize_money(raw, field_name), []
        except ValueError:
            return raw, ["amount_unparsed"]
    if field_name in ("supplier_gstin", "buyer_gstin"):
        return raw.upper(), []
    if field_name in ("supplier_name", "buyer_name", "received_by", "place_of_supply"):
        return " ".join(raw.split()), []
    return raw, []


def _frag(page: int, x0: float, y0: float, x1: float, y1: float, text: str) -> TextFragment:
    return TextFragment(page=page, text=text, x0=x0, y0=y0, x1=x1, y1=y1)


def _lookup_label_field(label: str, doc_type: str, field_map: dict[str, str], *, is_ocr: bool) -> str | None:
    hit = field_map.get(label)
    if hit is not None:
        return hit
    if not is_ocr:
        return None
    squashed = _squash_key(label)
    ocr_map = _LABEL_MAPS_SQUASHED.get(doc_type, {})
    hit = ocr_map.get(squashed)
    if hit is not None:
        return hit
    # Common single-character OCR confusion: "received0n" -> "receivedon".
    if squashed == "received0n":
        return ocr_map.get("receivedon")
    return None


def _party_fields(
    fragments: list[TextFragment],
    page_no: int,
    fields: dict,
    *,
    method: str = "native",
) -> None:
    is_ocr = method == "ocr"
    x_tol = 10.0 if is_ocr else 5.0
    for label in fragments:
        norm = _norm_full(label.text)
        if norm in SUPPLIER_LABELS or (is_ocr and _squash_key(norm) in _SUPPLIER_SQUASHED):
            role = "supplier"
        elif norm in BUYER_LABELS or (is_ocr and _squash_key(norm) in _BUYER_SQUASHED):
            role = "buyer"
        else:
            continue
        followers = [
            f
            for f in fragments
            if abs(f.x0 - label.x0) <= x_tol
            and label.y0 + 1.0 < f.y0 < label.y0 + 90.0
        ]
        followers.sort(key=lambda f: (f.y0, f.x0))
        if not followers:
            continue
        name_frag = followers[0]
        fields.setdefault(
            f"{role}_name",
            ExtractedFieldData(
                field_name=f"{role}_name",
                raw_value=name_frag.text.strip(),
                normalised_value=" ".join(name_frag.text.split()),
                page=page_no,
                bbox=name_frag.bbox,
                source_text=name_frag.text,
                method=method,
                confidence=name_frag.confidence if is_ocr else None,
            ),
        )
        for follower in followers[1:]:
            match = _COLON_RE.match(follower.text.strip())
            if not match:
                continue
            key = _norm_label(match.group("label"))
            value = match.group("value").strip()
            if not value:
                continue
            if key == "gstin":
                raw, flags = _normalise(f"{role}_gstin", value)
                fields.setdefault(
                    f"{role}_gstin",
                    ExtractedFieldData(
                        field_name=f"{role}_gstin",
                        raw_value=value,
                        normalised_value=raw,
                        page=page_no,
                        bbox=follower.bbox,
                        source_text=follower.text,
                        validation_flags=flags,
                        method=method,
                        confidence=follower.confidence if is_ocr else None,
                    ),
                )
            elif key == "state" and role == "buyer":
                raw, flags = _normalise("place_of_supply", value)
                fields.setdefault(
                    "place_of_supply",
                    ExtractedFieldData(
                        field_name="place_of_supply",
                        raw_value=value,
                        normalised_value=raw,
                        page=page_no,
                        bbox=follower.bbox,
                        source_text=follower.text,
                        validation_flags=flags,
                        method=method,
                        confidence=follower.confidence if is_ocr else None,
                    ),
                )


def _totals_fields(
    fragments: list[TextFragment],
    page_no: int,
    fields: dict,
    *,
    method: str = "native",
) -> None:
    is_ocr = method == "ocr"
    y_tol = 7.0 if is_ocr else 2.5
    totals_labels = {
        "taxable_subtotal": "taxable_subtotal",
        "cgst": "cgst",
        "sgst": "sgst",
        "igst": "igst",
        "stated_total": "stated_total",
    }
    for label_frag in fragments:
        norm = _norm_full(label_frag.text)
        squashed = norm.replace(" ", "") if is_ocr else ""
        field_name = None
        if norm.startswith("taxable subtotal") or (is_ocr and squashed.startswith("taxablesubtotal")):
            field_name = totals_labels["taxable_subtotal"]
        elif norm.startswith("cgst"):
            field_name = totals_labels["cgst"]
        elif norm.startswith("sgst"):
            field_name = totals_labels["sgst"]
        elif norm.startswith("igst"):
            field_name = totals_labels["igst"]
        elif norm.startswith("total (") or norm.startswith("total("):
            field_name = totals_labels["stated_total"]
        if field_name is None or field_name in fields:
            continue
        value_frag = None
        for candidate in fragments:
            if candidate is label_frag:
                continue
            if abs(candidate.y0 - label_frag.y0) > y_tol:
                continue
            if candidate.x0 < label_frag.x1 - 2.0:
                continue
            if _MONEY_RE.match(candidate.text.strip()):
                if value_frag is None or candidate.x1 > value_frag.x1:
                    value_frag = candidate
        if value_frag is None:
            inline = re.search(r"([\d,]+\.\d{2})\s*$", label_frag.text)
            if not inline:
                fields[field_name] = ExtractedFieldData(
                    field_name=field_name,
                    raw_value=None,
                    normalised_value=None,
                    page=page_no,
                    bbox=label_frag.bbox,
                    source_text=label_frag.text,
                    validation_flags=["missing_value"],
                    method=method,
                    confidence=label_frag.confidence if is_ocr else None,
                )
                continue
            value_text = inline.group(1)
            bbox = label_frag.bbox
            source_text = label_frag.text
            confidence = label_frag.confidence if is_ocr else None
        else:
            value_text = value_frag.text.strip()
            bbox = [
                round(min(label_frag.x0, value_frag.x0), 2),
                round(min(label_frag.y0, value_frag.y0), 2),
                round(max(label_frag.x1, value_frag.x1), 2),
                round(max(label_frag.y1, value_frag.y1), 2),
            ]
            source_text = f"{label_frag.text} {value_frag.text}"
            confidence = _combine_confidence(label_frag.confidence, value_frag.confidence) if is_ocr else None
        norm_value, flags = _normalise(field_name, value_text)
        fields[field_name] = ExtractedFieldData(
            field_name=field_name,
            raw_value=value_text,
            normalised_value=norm_value,
            page=page_no,
            bbox=bbox,
            source_text=source_text,
            validation_flags=flags,
            method=method,
            confidence=confidence,
        )


def extract_header_fields(page: PageText, doc_type: str) -> list[ExtractedFieldData]:
    """Extract header and totals fields from one page of a document."""
    fragments = fragments_from_page(page)
    page_no = page.number
    method = page.method
    is_ocr = method == "ocr"
    field_map = LABEL_MAPS.get(doc_type, {})
    found: dict[str, ExtractedFieldData] = {}

    # 1. Label: value pairs (meta box).
    for frag in fragments:
        match = _COLON_RE.match(frag.text.strip())
        if not match:
            continue
        label = _norm_label(match.group("label"))
        value = match.group("value").strip()
        if not value:
            continue
        field_name = _lookup_label_field(label, doc_type, field_map, is_ocr=is_ocr)
        if field_name is None or field_name in found:
            continue
        norm_value, flags = _normalise(field_name, value)
        found[field_name] = ExtractedFieldData(
            field_name=field_name,
            raw_value=value,
            normalised_value=norm_value,
            page=page_no,
            bbox=frag.bbox,
            source_text=frag.text,
            validation_flags=flags,
            method=method,
            confidence=frag.confidence if is_ocr else None,
        )

    # 2. Party blocks (supplier and buyer names, GSTINs, buyer state).
    party: dict[str, ExtractedFieldData] = {}
    _party_fields(fragments, page_no, party, method=method)
    for key, item in party.items():
        if key == "place_of_supply" and doc_type != SUPPLIER_TAX_INVOICE:
            continue
        found.setdefault(key, item)

    # 3. Totals box.
    _totals_fields(fragments, page_no, found, method=method)

    # 4. Currency fallback: "Currency: INR" text, else an "(INR)" token.
    if "currency" not in found:
        for frag in fragments:
            match = _CURRENCY_RE.search(frag.text)
            if match:
                value = match.group(1)
                found["currency"] = ExtractedFieldData(
                    field_name="currency",
                    raw_value=value,
                    normalised_value=value.upper(),
                    page=page_no,
                    bbox=frag.bbox,
                    source_text=frag.text,
                    method=method,
                    confidence=frag.confidence if is_ocr else None,
                )
                break
    if "currency" not in found:
        for frag in fragments:
            if "INR" in frag.text:
                found["currency"] = ExtractedFieldData(
                    field_name="currency",
                    raw_value="INR",
                    normalised_value="INR",
                    page=page_no,
                    bbox=frag.bbox,
                    source_text=frag.text,
                    validation_flags=["currency_from_currency_marker"],
                    method=method,
                    confidence=frag.confidence if is_ocr else None,
                )
                break

    ordered: list[ExtractedFieldData] = []
    for name in FIELD_ORDER:
        if name in found:
            ordered.append(found[name])
    for name, item in found.items():
        if name not in FIELD_ORDER:
            ordered.append(item)
    return ordered
