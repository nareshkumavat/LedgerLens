"""Upload validation: extension, real file signature and parseability.

The original filename, browser MIME type and extension are never trusted on their own.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from app.config import ALLOWED_EXTENSIONS, Settings
from app.errors import AppError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PDF_SIGNATURE = b"%PDF-"
JPEG_SIGNATURE = b"\xff\xd8\xff"
_JPEG_SOF_MARKERS = frozenset(
    (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF)
)


@dataclass
class ValidationResult:
    original_filename: str
    extension: str
    media_type: str
    page_count: int | None
    first_page_text: str | None


def _safe_original_name(filename: str | None) -> str:
    if filename is None:
        return ""
    text = str(filename).replace("\\", "/").replace("\x00", "")
    name = Path(text).name.strip()
    return name[:255]


def _detect_signature(data: bytes) -> str | None:
    if data.startswith(PDF_SIGNATURE):
        return "pdf"
    if data.startswith(PNG_SIGNATURE):
        return "png"
    if data.startswith(JPEG_SIGNATURE):
        return "jpeg"
    return None


def _validate_pdf(data: bytes, settings: Settings) -> tuple[int, str]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise AppError(400, "corrupted_pdf", "The PDF file is damaged or cannot be read.") from exc
    try:
        if getattr(doc, "needs_pass", False):
            raise AppError(400, "encrypted_pdf", "Password-protected PDF files are not supported.")
        page_count = doc.page_count
        if page_count <= 0:
            raise AppError(400, "corrupted_pdf", "The PDF file has no readable pages.")
        if page_count > settings.max_pdf_pages:
            raise AppError(
                400,
                "too_many_pages",
                f"The PDF has {page_count} pages. The maximum is {settings.max_pdf_pages}.",
            )
        first_page_text = ""
        for index in range(page_count):
            page = doc[index]
            rect = page.rect  # forces page loading; a broken page raises here
            if (
                not math.isfinite(rect.width)
                or not math.isfinite(rect.height)
                or rect.width <= 0
                or rect.height <= 0
            ):
                raise AppError(400, "corrupted_pdf", "The PDF file contains a page with invalid dimensions.")
            if rect.width > settings.max_pdf_page_points or rect.height > settings.max_pdf_page_points:
                raise AppError(
                    400,
                    "pdf_page_too_large",
                    "The PDF contains a page whose dimensions exceed the maximum supported size.",
                )
            if index == 0:
                first_page_text = page.get_text("text")
        return page_count, first_page_text
    except AppError:
        raise
    except Exception as exc:
        raise AppError(400, "corrupted_pdf", "The PDF file is damaged or cannot be read.") from exc
    finally:
        doc.close()


def read_png_dimensions(data: bytes) -> tuple[int, int]:
    """Read (width, height) from PNG IHDR header without decoding pixel data."""
    if not data.startswith(PNG_SIGNATURE) or len(data) < 33 or data[12:16] != b"IHDR":
        raise AppError(400, "corrupted_image", "The PNG file is damaged or cannot be read.")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        raise AppError(400, "corrupted_image", "The PNG file has invalid dimensions.")
    return width, height


def read_jpeg_dimensions(data: bytes, *, max_pixels: int | None = None) -> tuple[int, int]:
    """Read (width, height) from JPEG SOF marker without decoding pixel data.

    Validates every Start-of-Frame marker encountered before SOS and rejects
    multiple SOF headers so crafted multi-SOF files cannot bypass pixel caps.
    Single-frame progressive JPEGs (SOF2) are accepted normally.
    """
    if not data.startswith(JPEG_SIGNATURE) or not data.rstrip().endswith(b"\xff\xd9"):
        raise AppError(400, "corrupted_image", "The JPEG file is damaged or cannot be read.")
    length = len(data)
    index = 2
    frames: list[tuple[int, int]] = []
    try:
        while index < length:
            if data[index] != 0xFF:
                raise ValueError("expected marker")
            while index < length and data[index] == 0xFF:
                index += 1
            if index >= length:
                raise ValueError("truncated")
            marker = data[index]
            index += 1
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xDA:  # start of scan; image data follows
                break
            if index + 2 > length:
                raise ValueError("truncated segment")
            segment_length = int.from_bytes(data[index : index + 2], "big")
            if segment_length < 2 or index + segment_length > length:
                raise ValueError("bad segment length")
            if marker in _JPEG_SOF_MARKERS:
                if segment_length < 7:
                    raise ValueError("bad frame header")
                frame_height = int.from_bytes(data[index + 3 : index + 5], "big")
                frame_width = int.from_bytes(data[index + 5 : index + 7], "big")
                if frame_width <= 0 or frame_height <= 0:
                    raise AppError(400, "corrupted_image", "The JPEG file has invalid dimensions.")
                if max_pixels is not None and frame_width * frame_height > max_pixels:
                    raise AppError(
                        400,
                        "image_too_large",
                        f"The image dimensions exceed the maximum allowed size ({max_pixels:,} pixels).",
                    )
                frames.append((frame_width, frame_height))
            index += segment_length
    except AppError:
        raise
    except (ValueError, IndexError) as exc:
        raise AppError(400, "corrupted_image", "The JPEG file is damaged or cannot be read.") from exc
    if not frames:
        raise AppError(400, "corrupted_image", "The JPEG file has invalid dimensions.")
    if len(frames) > 1:
        raise AppError(400, "corrupted_image", "JPEG files with multiple frame headers are not supported.")
    return frames[0]


def _validate_png(data: bytes, settings: Settings) -> None:
    width, height = read_png_dimensions(data)
    if width * height > settings.max_image_pixels:
        raise AppError(
            400,
            "image_too_large",
            f"The image dimensions exceed the maximum allowed size ({settings.max_image_pixels:,} pixels).",
        )
    if data.rfind(b"IEND") < 0:
        raise AppError(400, "corrupted_image", "The PNG file is incomplete or damaged.")


def _validate_jpeg(data: bytes, settings: Settings) -> None:
    """Check JPEG marker structure and enforce the pixel cap on every frame header."""
    read_jpeg_dimensions(data, max_pixels=settings.max_image_pixels)


def validate_upload(filename: str | None, data: bytes, settings: Settings) -> ValidationResult:
    """Validate an uploaded file and return trusted metadata. Raises AppError on failure."""
    original_name = _safe_original_name(filename)
    if not original_name:
        raise AppError(400, "invalid_filename", "A file name is required.")
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise AppError(
            400,
            "unsupported_file_type",
            "Only PDF, PNG and JPEG files are accepted.",
        )
    if len(data) == 0:
        raise AppError(400, "empty_file", "The uploaded file is empty.")
    if len(data) > settings.max_upload_bytes:
        limit_mb = settings.max_upload_bytes / (1024 * 1024)
        raise AppError(
            413,
            "file_too_large",
            f"The file is too large. The maximum size is {limit_mb:.1f} MB.",
        )

    signature = _detect_signature(data)
    if signature is None:
        raise AppError(
            400,
            "invalid_file_signature",
            "The file content is not a supported PDF, PNG or JPEG file.",
        )
    expected_group = {"pdf": "pdf", "png": "png", "jpg": "jpeg", "jpeg": "jpeg"}[extension.lstrip(".")]
    if signature != expected_group:
        raise AppError(
            400,
            "extension_mismatch",
            "The file content does not match the file extension.",
        )

    if signature == "pdf":
        page_count, first_text = _validate_pdf(data, settings)
        return ValidationResult(
            original_filename=original_name,
            extension=".pdf",
            media_type="application/pdf",
            page_count=page_count,
            first_page_text=first_text,
        )
    if signature == "png":
        _validate_png(data, settings)
        return ValidationResult(
            original_filename=original_name,
            extension=".png",
            media_type="image/png",
            page_count=None,
            first_page_text=None,
        )
    _validate_jpeg(data, settings)
    return ValidationResult(
        original_filename=original_name,
        extension=".jpg",
        media_type="image/jpeg",
        page_count=None,
        first_page_text=None,
    )
