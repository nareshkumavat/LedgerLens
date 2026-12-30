"""Evidence helpers: render local PDF pages and read image page dimensions.

Page coordinates always stay in the original page space (PDF points for PDFs,
pixels for images). The rendered PNG is scaled by a fixed factor. The API sends
both page dimensions and image dimensions in response headers, so the browser
can map PDF coordinates to image pixels without guessing.
"""
from __future__ import annotations

import math
from pathlib import Path

import pymupdf

from app.config import DEFAULT_MAX_IMAGE_PIXELS, DEFAULT_MAX_PDF_PAGE_POINTS, Settings
from app.errors import AppError
from app.services.storage import ensure_contained, validate_storage_key
from app.services.validate import read_jpeg_dimensions, read_png_dimensions

RENDER_SCALE = 2.0


def _check_pixel_cap(width: int, height: int, max_pixels: int) -> None:
    if width <= 0 or height <= 0:
        raise AppError(400, "corrupted_image", "The image has invalid dimensions.")
    if width * height > max_pixels:
        raise AppError(
            400,
            "image_too_large",
            f"The image dimensions exceed the maximum allowed size ({max_pixels:,} pixels).",
        )


def _image_dimensions(
    data: bytes,
    media_type: str,
    *,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> tuple[int, int]:
    # Enforce header-level pixel caps BEFORE decoding pixel buffers via Pixmap(data).
    if media_type == "image/png":
        header_width, header_height = read_png_dimensions(data)
    elif media_type in ("image/jpeg", "image/jpg"):
        header_width, header_height = read_jpeg_dimensions(data, max_pixels=max_pixels)
    else:
        raise AppError(400, "unsupported_file_type", "Only PNG and JPEG images are supported.")
    _check_pixel_cap(header_width, header_height, max_pixels)

    try:
        pix = pymupdf.Pixmap(data)
        width, height = int(pix.width), int(pix.height)
        pix = None
    except Exception as exc:
        raise AppError(400, "corrupted_image", "The image cannot be read.") from exc
    _check_pixel_cap(width, height, max_pixels)
    if media_type in ("image/jpeg", "image/jpg"):
        try:
            import io
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                orientation = im.getexif().get(274)  # EXIF Orientation tag
            if orientation in (5, 6, 7, 8):
                width, height = height, width
        except Exception:
            pass
    return width, height


def page_cache_path(settings: Settings, storage_key: str, page_number: int) -> Path:
    key = validate_storage_key(storage_key)
    if not isinstance(page_number, int) or page_number < 1:
        raise ValueError("Invalid page number.")
    stem = key.split(".", 1)[0]
    candidate = settings.pages_dir / stem / f"page_{page_number:04d}.png"
    return ensure_contained(settings.pages_dir, candidate)


def render_pdf_page(
    data: bytes,
    page_number: int,
    *,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    max_page_points: float = DEFAULT_MAX_PDF_PAGE_POINTS,
) -> tuple[bytes, dict]:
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
        if (
            not math.isfinite(rect.width)
            or not math.isfinite(rect.height)
            or rect.width <= 0
            or rect.height <= 0
        ):
            raise AppError(400, "corrupted_pdf", "The PDF page has invalid dimensions.")
        if rect.width > max_page_points or rect.height > max_page_points:
            raise AppError(
                400,
                "pdf_page_too_large",
                "The PDF page dimensions exceed the maximum supported size for rendering.",
            )
        est_width = int(rect.width * RENDER_SCALE) + 1
        est_height = int(rect.height * RENDER_SCALE) + 1
        _check_pixel_cap(est_width, est_height, max_pixels)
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


def image_page_info(
    data: bytes,
    media_type: str,
    page_number: int,
    *,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> dict:
    """An uploaded PNG or JPEG has one viewable page: the image itself."""
    if page_number != 1:
        raise AppError(404, "page_not_found", "Image documents have one page only.")
    width, height = _image_dimensions(data, media_type, max_pixels=max_pixels)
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
