"""Transparent keyword-based document classification.

No machine-learning classifier. The prediction and its evidence keywords are stored,
and the user can always correct the predicted type.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PURCHASE_ORDER = "purchase_order"
GOODS_RECEIVED_NOTE = "goods_received_note"
SUPPLIER_TAX_INVOICE = "supplier_tax_invoice"
UNKNOWN = "unknown"

DOCUMENT_TYPES = (PURCHASE_ORDER, GOODS_RECEIVED_NOTE, SUPPLIER_TAX_INVOICE, UNKNOWN)

# (keyword, weight). Longer, more specific phrases carry more weight.
_RULES: dict[str, list[tuple[str, int]]] = {
    PURCHASE_ORDER: [
        ("purchase order", 5),
        ("po number", 3),
        ("po no.", 3),
        ("order ref", 3),
        ("order date", 2),
        ("issued on", 2),
        ("expected delivery", 2),
        ("required by", 2),
        ("delivery due", 2),
    ],
    GOODS_RECEIVED_NOTE: [
        ("goods received note", 5),
        ("goods receipt note", 5),
        ("grn number", 3),
        ("grn ref", 3),
        ("receipt no.", 3),
        ("receipt date", 2),
        ("grn date", 2),
        ("received on", 2),
        ("goods received by", 2),
        ("received by", 2),
        ("against po", 2),
        ("po reference", 1),
    ],
    SUPPLIER_TAX_INVOICE: [
        ("tax invoice", 5),
        ("supplier tax invoice", 5),
        ("invoice no.", 3),
        ("invoice number", 3),
        ("bill no.", 3),
        ("invoice date", 2),
        ("bill date", 2),
        ("dated", 2),
        ("customer po", 2),
        ("against grn", 2),
        ("grn reference", 1),
        ("grn ref.", 1),
        ("gst %", 1),
    ],
}


@dataclass
class ClassificationResult:
    document_type: str
    method: str
    evidence: list[str] = field(default_factory=list)
    scores: dict[str, int] = field(default_factory=dict)


def _normalise(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def classify_text(text: str) -> ClassificationResult:
    """Predict a document type from page text using keyword weights."""
    normalised = _normalise(text)
    if not normalised:
        return ClassificationResult(UNKNOWN, "keyword", [], {})

    def _score(haystack: str, squash: bool) -> tuple[dict[str, int], dict[str, list[str]]]:
        scores: dict[str, int] = {}
        matched: dict[str, list[str]] = {}
        for doc_type, rules in _RULES.items():
            score = 0
            hits = []
            for keyword, weight in rules:
                needle = keyword.replace(" ", "") if squash else keyword
                if needle in haystack:
                    score += weight
                    hits.append(keyword)
            scores[doc_type] = score
            matched[doc_type] = hits
        return scores, matched

    scores, matched = _score(normalised, squash=False)
    best_score = max(scores.values())
    if best_score <= 0:
        # OCR engines sometimes omit word spaces (e.g. "TAXINVOICE", "PONo.").
        squashed = normalised.replace(" ", "")
        scores, matched = _score(squashed, squash=True)
        best_score = max(scores.values())
        if best_score <= 0:
            return ClassificationResult(UNKNOWN, "keyword", [], scores)
    winners = [doc_type for doc_type, score in scores.items() if score == best_score]
    if len(winners) != 1:
        return ClassificationResult(UNKNOWN, "keyword", [], scores)
    winner = winners[0]
    return ClassificationResult(winner, "keyword", matched[winner], scores)
