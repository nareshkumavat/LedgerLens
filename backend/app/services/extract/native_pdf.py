"""Native PDF text and word-coordinate extraction with PyMuPDF.

This module only reads the PDF text layer. It never runs OCR and never invents a
confidence score. A PDF without usable native text is marked as not usable.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pymupdf

MIN_USABLE_TEXT_CHARS = 20
# Watermark words are wide and rotated; sidebar furniture sits left of the content.
MAX_CONTENT_WORD_WIDTH = 150.0
MIN_CONTENT_X = 30.0


@dataclass(frozen=True)
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    block_no: int
    line_no: int
    word_no: int
    confidence: float | None = None


@dataclass
class PageText:
    number: int
    width: float
    height: float
    text: str
    words: list[Word] = field(default_factory=list)
    method: str = "native"
    coord_scale_x: float = 1.0
    coord_scale_y: float = 1.0
    has_unmapped_ocr: bool = False


@dataclass
class NativePdfResult:
    pages: list[PageText]
    full_text: str
    char_count: int
    usable: bool


@dataclass(frozen=True)
class TextFragment:
    page: int
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    confidence: float | None = None

    @property
    def bbox(self) -> list[float]:
        return [round(self.x0, 2), round(self.y0, 2), round(self.x1, 2), round(self.y1, 2)]


def _round(value: float) -> float:
    return round(float(value), 2)


def extract_native_pdf(data: bytes) -> NativePdfResult:
    """Extract native text and word boxes from every page of a PDF."""
    doc = pymupdf.open(stream=data, filetype="pdf")
    pages: list[PageText] = []
    try:
        for index in range(doc.page_count):
            page = doc[index]
            text = page.get_text("text")
            raw_words = page.get_text("words")
            words = [
                Word(
                    x0=_round(w[0]),
                    y0=_round(w[1]),
                    x1=_round(w[2]),
                    y1=_round(w[3]),
                    text=str(w[4]),
                    block_no=int(w[5]),
                    line_no=int(w[6]),
                    word_no=int(w[7]),
                )
                for w in raw_words
            ]
            pages.append(
                PageText(
                    number=index + 1,
                    width=_round(page.rect.width),
                    height=_round(page.rect.height),
                    text=text,
                    words=words,
                )
            )
    finally:
        doc.close()

    full_text = "\f".join(page.text for page in pages)
    char_count = sum(len("".join(page.text.split())) for page in pages)
    return NativePdfResult(
        pages=pages,
        full_text=full_text,
        char_count=char_count,
        usable=char_count >= MIN_USABLE_TEXT_CHARS,
    )


def fragments_from_page(page: PageText) -> list[TextFragment]:
    """Group content words into draw-call-like text fragments with page coordinates."""
    is_ocr = page.method == "ocr"
    groups: dict[tuple[int, int], list[Word]] = {}
    for word in page.words:
        if not is_ocr:
            if word.x1 < MIN_CONTENT_X:
                continue
            if (word.x1 - word.x0) > MAX_CONTENT_WORD_WIDTH:
                continue  # rotated watermark word
        if not word.text.strip():
            continue
        groups.setdefault((word.block_no, word.line_no), []).append(word)
    fragments: list[TextFragment] = []
    for words in groups.values():
        words = sorted(words, key=lambda w: w.x0)
        text = " ".join(w.text for w in words).strip()
        if not text:
            continue
        scores = [w.confidence for w in words if w.confidence is not None]
        confidence = min(scores) if scores else None
        fragments.append(
            TextFragment(
                page=page.number,
                text=text,
                x0=min(w.x0 for w in words),
                y0=min(w.y0 for w in words),
                x1=max(w.x1 for w in words),
                y1=max(w.y1 for w in words),
                confidence=confidence,
            )
        )
    fragments.sort(key=lambda f: (round(f.y0, 1), f.x0))
    return fragments
