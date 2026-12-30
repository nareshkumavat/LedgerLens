"""Offline OCR service adapter backed by an isolated RapidOCR subprocess.

Why an isolated subprocess?
- Keeps OpenCV/ONNX Runtime peak RAM (~500 MB per document) completely out of
  the long-running FastAPI process; memory is reclaimed by the OS on exit.
- Keeps backend/requirements.txt lightweight and avoids loading native vision
  libraries unless a scanned PDF or image actually needs OCR.
- Guarantees zero external network access: RapidOCR uses bundled PP-OCRv4
  ONNX models stored inside .venv-ocr.

Coordinate rules:
- Scanned/mixed PDF pages are rendered at settings.ocr_dpi and OCR pixel boxes
  are mapped back into PDF points so EvidenceViewer overlays stay aligned.
- Uploaded images (PNG/JPEG) are extracted in a virtual A4-width coordinate
  space (~595 pt) so label/table geometry works, then every stored bbox is
  scaled back to original image pixels so EvidenceViewer aligns 1:1.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import pymupdf

from app.config import PROJECT_ROOT, Settings
from app.services.extract.native_pdf import PageText, Word

WORKER_SCRIPT = Path(__file__).resolve().with_name("ocr_worker.py")
# Reference page width (A4 points) used when normalizing uploaded image geometry
# for header/table extraction before scaling bboxes back to image pixels.
REFERENCE_PAGE_WIDTH_PT = 595.0
# Keep DB extractor_version safely within Document.extractor_version (String(32)).
MAX_EXTRACTOR_VERSION_LEN = 32


class OcrUnavailableError(RuntimeError):
    """Raised when offline OCR is disabled or the local OCR environment is missing."""

    def __init__(self, message: str, code: str = "ocr_unavailable") -> None:
        super().__init__(message)
        self.code = code


class OcrError(RuntimeError):
    """Raised when offline OCR fails during execution or returns invalid output."""

    def __init__(self, message: str, code: str = "ocr_failed") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class OcrItem:
    bbox: list[float] | None
    text: str
    score: float | None


@dataclass
class OcrPageResult:
    page: int
    width_px: int
    height_px: int
    items: list[OcrItem] = field(default_factory=list)


@dataclass
class OcrRunResult:
    engine: str
    version: str
    pages: list[OcrPageResult] = field(default_factory=list)


def default_ocr_python() -> Path:
    if os.name == "nt":
        return PROJECT_ROOT / ".venv-ocr" / "Scripts" / "python.exe"
    return PROJECT_ROOT / ".venv-ocr" / "bin" / "python"


def find_ocr_python(settings: Settings) -> Path | None:
    """Return the configured or auto-discovered OCR Python executable if present."""
    if not settings.ocr_enabled:
        return None
    if settings.ocr_python is not None:
        candidate = Path(settings.ocr_python)
        return candidate if candidate.is_file() else None
    candidate = default_ocr_python()
    return candidate if candidate.is_file() else None


def is_ocr_available(settings: Settings) -> bool:
    return find_ocr_python(settings) is not None


def format_extractor_version(base_version: str, ocr_engine: str, ocr_version: str, *, mixed: bool) -> str:
    tag = f"{ocr_engine}-{ocr_version}" if ocr_version and ocr_version != "unknown" else ocr_engine
    combined = f"{base_version}+{tag}" if mixed else tag
    return combined[:MAX_EXTRACTOR_VERSION_LEN]


def _minimal_subprocess_env() -> dict[str, str]:
    """Pass only OS variables needed for Python/ONNX DLL loading offline."""
    allowed = (
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATH",
        "PATHEXT",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "HOME",
        "LANG",
        "LC_ALL",
        "OMP_NUM_THREADS",
    )
    env = {key: value for key, value in os.environ.items() if key in allowed}
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _parse_worker_output(output_path: Path, returncode: int) -> OcrRunResult:
    try:
        payload = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise OcrError(
            "Offline OCR did not produce readable output.",
            code="ocr_bad_output",
        ) from exc

    if not isinstance(payload, dict):
        raise OcrError("Offline OCR returned an invalid response.", code="ocr_bad_output")

    if not payload.get("ok") or returncode != 0:
        code = str(payload.get("error_code") or "ocr_failed")
        message = str(payload.get("error") or "Offline OCR failed while reading the document.")
        if code == "ocr_unavailable":
            raise OcrUnavailableError(message, code=code)
        raise OcrError(message, code=code)

    engine = str(payload.get("engine") or "rapidocr")
    version = str(payload.get("version") or "unknown")
    raw_pages = payload.get("pages")
    if not isinstance(raw_pages, list):
        raise OcrError("Offline OCR returned invalid page data.", code="ocr_bad_output")

    pages: list[OcrPageResult] = []
    for raw_page in raw_pages:
        if not isinstance(raw_page, dict):
            raise OcrError("Offline OCR returned invalid page data.", code="ocr_bad_output")
        page_no = int(raw_page.get("page", 0))
        width_px = int(raw_page.get("width_px", 0))
        height_px = int(raw_page.get("height_px", 0))
        if page_no < 1 or width_px <= 0 or height_px <= 0:
            raise OcrError("Offline OCR returned invalid page dimensions.", code="ocr_bad_output")
        items: list[OcrItem] = []
        for raw_item in raw_page.get("items") or []:
            if not isinstance(raw_item, dict):
                continue
            text = str(raw_item.get("text") or "").strip()
            if not text:
                continue
            raw_bbox = raw_item.get("bbox")
            bbox: list[float] | None = None
            if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                try:
                    coords = [float(v) for v in raw_bbox]
                    if all(math.isfinite(v) for v in coords) and coords[2] > coords[0] and coords[3] > coords[1]:
                        bbox = [round(v, 2) for v in coords]
                except (TypeError, ValueError):
                    bbox = None
            raw_score = raw_item.get("score")
            score: float | None = None
            if isinstance(raw_score, (int, float)):
                val = float(raw_score)
                if math.isfinite(val):
                    score = round(max(0.0, min(1.0, val)), 4)
            items.append(OcrItem(bbox=bbox, text=text, score=score))
        pages.append(
            OcrPageResult(
                page=page_no,
                width_px=width_px,
                height_px=height_px,
                items=items,
            )
        )
    return OcrRunResult(engine=engine, version=version, pages=pages)


def run_ocr_on_images(
    image_entries: Sequence[tuple[int, Path]],
    settings: Settings,
    *,
    work_dir: Path | None = None,
) -> OcrRunResult:
    """Run the isolated OCR worker on [(page_number, image_path), ...]."""
    if not settings.ocr_enabled:
        raise OcrUnavailableError(
            "Offline OCR is disabled in the application configuration.",
            code="ocr_disabled",
        )
    python_exe = find_ocr_python(settings)
    if python_exe is None:
        raise OcrUnavailableError(
            "Offline OCR is not installed. Set up the local .venv-ocr environment to process scanned PDFs and images.",
            code="ocr_unavailable",
        )
    if not WORKER_SCRIPT.is_file():
        raise OcrUnavailableError(
            "The offline OCR worker script is missing.",
            code="ocr_unavailable",
        )
    if not image_entries:
        raise OcrError("No images were prepared for OCR.", code="ocr_empty_input")

    def _execute(tmp_root: Path) -> OcrRunResult:
        manifest_path = tmp_root / "manifest.json"
        output_path = tmp_root / "output.json"
        manifest = {
            "pages": [
                {
                    "page": int(page_no),
                    "path": str(img_path),
                    "max_pixels": int(settings.max_image_pixels),
                }
                for page_no, img_path in image_entries
            ]
        }
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        cmd = [
            str(python_exe),
            str(WORKER_SCRIPT),
            "--manifest",
            str(manifest_path),
            "--output",
            str(output_path),
        ]
        try:
            completed = subprocess.run(
                cmd,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=settings.ocr_timeout_seconds,
                env=_minimal_subprocess_env(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OcrError(
                "Offline OCR timed out while processing this document. Try again with fewer or smaller pages.",
                code="ocr_timeout",
            ) from exc
        except OSError as exc:
            raise OcrUnavailableError(
                "The offline OCR process could not be started.",
                code="ocr_unavailable",
            ) from exc

        if not output_path.is_file():
            raise OcrError(
                "Offline OCR stopped unexpectedly before producing results.",
                code="ocr_crashed",
            )
        return _parse_worker_output(output_path, completed.returncode)

    if work_dir is not None:
        return _execute(work_dir)
    with tempfile.TemporaryDirectory(prefix="ledgerlens_ocr_") as temp_dir:
        return _execute(Path(temp_dir))


def ocr_result_to_page_text(
    ocr_page: OcrPageResult,
    *,
    target_width: float,
    target_height: float,
    coord_scale_x: float = 1.0,
    coord_scale_y: float = 1.0,
) -> PageText:
    """Convert OCR pixel items into a PageText compatible with native extractors.

    Items are grouped into horizontal line bands so reading order is predictable
    and every word carries its genuine RapidOCR recognition score. Items whose
    polygon bbox could not be parsed are kept in page.unmapped_texts/flags so
    they are never silently lost.
    """
    sx = float(target_width) / float(ocr_page.width_px)
    sy = float(target_height) / float(ocr_page.height_px)

    mapped_items: list[tuple[list[float], OcrItem]] = []
    unmapped_texts: list[str] = []
    unmapped_scores: list[float] = []
    for item in ocr_page.items:
        if item.bbox is None:
            unmapped_texts.append(item.text)
            if item.score is not None:
                unmapped_scores.append(item.score)
            continue
        x0, y0, x1, y1 = item.bbox
        mapped_items.append(
            (
                [round(x0 * sx, 2), round(y0 * sy, 2), round(x1 * sx, 2), round(y1 * sy, 2)],
                item,
            )
        )

    # Sort top-to-bottom, left-to-right, and cluster nearby vertical items into lines.
    mapped_items.sort(key=lambda entry: (entry[0][1], entry[0][0]))
    line_groups: list[list[tuple[list[float], OcrItem]]] = []
    for entry in mapped_items:
        y_mid = (entry[0][1] + entry[0][3]) / 2.0
        if line_groups:
            ref_y0, _, _, ref_y1 = line_groups[-1][0][0]
            ref_mid = (ref_y0 + ref_y1) / 2.0
            ref_h = max(6.0, ref_y1 - ref_y0)
            if abs(y_mid - ref_mid) <= ref_h * 0.6:
                line_groups[-1].append(entry)
                continue
        line_groups.append([entry])

    words: list[Word] = []
    text_lines: list[str] = []
    for line_no, group in enumerate(line_groups):
        group.sort(key=lambda entry: entry[0][0])
        line_texts: list[str] = []
        for word_no, (box, item) in enumerate(group):
            words.append(
                Word(
                    x0=box[0],
                    y0=box[1],
                    x1=box[2],
                    y1=box[3],
                    text=item.text,
                    block_no=line_no,
                    line_no=word_no,
                    word_no=0,
                    confidence=item.score,
                )
            )
            line_texts.append(item.text)
        text_lines.append(" ".join(line_texts))

    if unmapped_texts:
        text_lines.extend(unmapped_texts)

    return PageText(
        number=ocr_page.page,
        width=round(float(target_width), 2),
        height=round(float(target_height), 2),
        text="\n".join(text_lines),
        words=words,
        method="ocr",
        coord_scale_x=coord_scale_x,
        coord_scale_y=coord_scale_y,
        has_unmapped_ocr=bool(unmapped_texts),
    )


def run_ocr_for_pdf_pages(
    pdf_bytes: bytes,
    page_numbers: Sequence[int],
    settings: Settings,
) -> tuple[dict[int, PageText], OcrRunResult]:
    """Render selected PDF pages to temp PNGs, run OCR, and map boxes to PDF points."""
    if not page_numbers:
        return {}, OcrRunResult(engine="rapidocr", version="unknown", pages=[])

    # Check availability before rendering large bitmaps.
    if not settings.ocr_enabled:
        raise OcrUnavailableError(
            "Offline OCR is disabled in the application configuration.",
            code="ocr_disabled",
        )
    if find_ocr_python(settings) is None:
        raise OcrUnavailableError(
            "Offline OCR is not installed. Set up the local .venv-ocr environment to process scanned PDFs and images.",
            code="ocr_unavailable",
        )

    scale = float(settings.ocr_dpi) / 72.0
    page_rects: dict[int, tuple[float, float]] = {}

    with tempfile.TemporaryDirectory(prefix="ledgerlens_ocr_") as temp_dir:
        tmp_root = Path(temp_dir)
        image_entries: list[tuple[int, Path]] = []

        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:
            raise OcrError("The PDF file is damaged or cannot be read.", code="corrupted_pdf") from exc
        try:
            if getattr(doc, "needs_pass", False):
                raise OcrError("Password-protected PDF files are not supported.", code="encrypted_pdf")
            if doc.page_count > settings.max_pdf_pages:
                raise OcrError(
                    f"The PDF has {doc.page_count} pages. The maximum is {settings.max_pdf_pages}.",
                    code="too_many_pages",
                )
            for page_no in page_numbers:
                if page_no < 1 or page_no > doc.page_count:
                    continue
                page = doc[page_no - 1]
                rect = page.rect
                if (
                    not math.isfinite(rect.width)
                    or not math.isfinite(rect.height)
                    or rect.width <= 0
                    or rect.height <= 0
                ):
                    raise OcrError("The PDF contains a page with invalid dimensions.", code="corrupted_pdf")
                if rect.width > settings.max_pdf_page_points or rect.height > settings.max_pdf_page_points:
                    raise OcrError(
                        "The PDF contains a page whose dimensions exceed the maximum supported size.",
                        code="pdf_page_too_large",
                    )
                est_w = int(rect.width * scale) + 1
                est_h = int(rect.height * scale) + 1
                if est_w * est_h > settings.max_image_pixels:
                    # Clamp scale down so large valid PDFs remain within the pixel cap.
                    factor = math.sqrt(settings.max_image_pixels / float(est_w * est_h)) * 0.98
                    page_scale = max(0.5, scale * factor)
                else:
                    page_scale = scale
                pix = page.get_pixmap(matrix=pymupdf.Matrix(page_scale, page_scale), alpha=False)
                if pix.width * pix.height > settings.max_image_pixels:
                    raise OcrError(
                        "The rendered PDF page exceeds the maximum supported pixel limit.",
                        code="image_too_large",
                    )
                img_path = tmp_root / f"page_{page_no:04d}.png"
                pix.save(str(img_path))
                page_rects[page_no] = (float(rect.width), float(rect.height))
                image_entries.append((page_no, img_path))
        finally:
            doc.close()

        ocr_result = run_ocr_on_images(image_entries, settings, work_dir=tmp_root)

    converted: dict[int, PageText] = {}
    for ocr_page in ocr_result.pages:
        rect_w, rect_h = page_rects[ocr_page.page]
        converted[ocr_page.page] = ocr_result_to_page_text(
            ocr_page,
            target_width=rect_w,
            target_height=rect_h,
            coord_scale_x=1.0,
            coord_scale_y=1.0,
        )
    return converted, ocr_result


def run_ocr_for_image(
    image_bytes: bytes,
    media_type: str,
    settings: Settings,
) -> tuple[PageText, OcrRunResult]:
    """Run offline OCR on a single uploaded PNG/JPEG image.

    Returns a PageText scaled to REFERENCE_PAGE_WIDTH_PT for geometry-based
    header/table extraction, with coord_scale_x/y set so callers map stored
    evidence bboxes back into exact original image pixels.
    """
    from app.services.validate import read_jpeg_dimensions, read_png_dimensions

    if media_type == "image/png":
        header_w, header_h = read_png_dimensions(image_bytes)
        ext = ".png"
    elif media_type in ("image/jpeg", "image/jpg"):
        header_w, header_h = read_jpeg_dimensions(image_bytes, max_pixels=settings.max_image_pixels)
        ext = ".jpg"
    else:
        raise OcrError("Only PNG and JPEG images are supported.", code="unsupported_file_type")

    if header_w * header_h > settings.max_image_pixels:
        raise OcrError(
            "The image dimensions exceed the maximum allowed size.",
            code="image_too_large",
        )

    if not settings.ocr_enabled:
        raise OcrUnavailableError(
            "Offline OCR is disabled in the application configuration.",
            code="ocr_disabled",
        )
    if find_ocr_python(settings) is None:
        raise OcrUnavailableError(
            "Offline OCR is not installed. Set up the local .venv-ocr environment to process scanned PDFs and images.",
            code="ocr_unavailable",
        )

    with tempfile.TemporaryDirectory(prefix="ledgerlens_ocr_") as temp_dir:
        tmp_root = Path(temp_dir)
        img_path = tmp_root / f"upload{ext}"
        img_path.write_bytes(image_bytes)
        ocr_result = run_ocr_on_images([(1, img_path)], settings, work_dir=tmp_root)

    if not ocr_result.pages:
        raise OcrError("Offline OCR returned no page results.", code="ocr_bad_output")

    ocr_page = ocr_result.pages[0]
    ref_width = REFERENCE_PAGE_WIDTH_PT
    ref_height = REFERENCE_PAGE_WIDTH_PT * (float(ocr_page.height_px) / float(ocr_page.width_px))
    page_text = ocr_result_to_page_text(
        ocr_page,
        target_width=ref_width,
        target_height=ref_height,
        coord_scale_x=float(ocr_page.width_px) / ref_width,
        coord_scale_y=float(ocr_page.height_px) / ref_height,
    )
    return page_text, ocr_result


def scale_bbox(bbox: list[float] | None, scale_x: float, scale_y: float) -> list[float] | None:
    if not bbox or len(bbox) != 4:
        return None
    if scale_x == 1.0 and scale_y == 1.0:
        return [round(float(v), 2) for v in bbox]
    return [
        round(float(bbox[0]) * scale_x, 2),
        round(float(bbox[1]) * scale_y, 2),
        round(float(bbox[2]) * scale_x, 2),
        round(float(bbox[3]) * scale_y, 2),
    ]
