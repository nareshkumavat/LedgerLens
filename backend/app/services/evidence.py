"""Evidence helpers: render local PDF pages and read image page dimensions.

Page coordinates always stay in the original page space (PDF points for PDFs,
pixels for images). The rendered PNG is scaled by a fixed factor. The API sends
both page dimensions and image dimensions in response headers, so the browser
can map PDF coordinates to image pixels without guessing.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf

from app.config import Settings
from app.errors import AppError

RENDER_SCALE = 2.0


def _image_dimensions(data: bytes, media_type: str) -> tuple[int, int]:
    try:
        pix = pymupdf.Pixmap(data)
        width, height = int(pix.width), int(pix.height)
        pix = None
    except Exception as exc:
        raise AppError(400, "corrupted_image", "The image cannot be read.") from exc
    if width <= 0 or height <= 0:
        raise AppError(400, "corrupted_image", "The image has invalid dimensions.")
    return width, height


def page_cache_path(settings: Settings, storage_key: str, page_number: int) -> Path:
    return settings.pages_dir / Path(storage_key).stem / f"page_{page_number:04d}.png"


def render_pdf_page(data: bytes, page_number: int) -> tuple[bytes, dict]:
    """Render one PDF page to PNG without OCR. Page numbers are 1-based."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise AppError(400, "corrupted_pdf", "The PDF file is damaged or cannot be read.") from exc
    try:
        if pending_encryption(doc):
            raise AppError(400, "encrypted_pdf", "Password-protected PDF files are not supported.")
        page_count = doc.page_count
        if page_number < 1 or page_number > page_count:
            raise AppError(
                404,
                "page_not_found",
                f"Page {page_number} does not exist. The document has {page_count} page(s).",
            )
        page = doc[page_number - 1]
        rect = page.rect
        pix = page.get_pixmap(matrix=pymupdf.Matrix(RENDER_SCALE, RENDER_SCALE), alpha=False)
        png = pix.tobytes("png")
        return png, {
            "page": page_number,
            "page_count": page_count,
            "page_width": round(float(rect.width), 2),
            "page_height": round(float(rect.height), 2),
            "image_width": int(pix.width),
            "image_height": int(pix.height),
            "scale": RENDER_SCALE,
        }
    finally:
        doc.close()


def pending_encryption(doc) -> bool:
    return bool(getattr(doc, "needs_pass", False))


def image_page_info(data: bytes, media_type: str, page_number: int) -> dict:
    """An uploaded PNG or JPEG has one viewable page: the image itself."""
    if page_number != 1:
        raise AppError(404, "page_not_found", "Image documents have one page only.")
    width, height = _image_dimensions(data, media_type)
    return {
        "page": 1,
        "page_count": 1,
        "page_width": float(width),
        "page_height": float(height),
        "image_width": width,
        "image_height": height,
        "scale": 1.0,
    }


def safe_download_name(name: str, fallback: str = "document") -> str:
    """ASCII-only file name for Content-Disposition headers."""
    base = Path(str(name or "").replace("\\", "/")).name
    cleaned = "".join(ch for ch in base if 32 <= ord(ch) < 127 and ch not in '"\\;')
    cleaned = cleaned.strip() or fallback
    return cleaned[:120]
