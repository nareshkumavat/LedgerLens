"""Isolated offline OCR worker process (runs inside .venv-ocr).

Uses ONLY Python stdlib, Pillow, and rapidocr_onnxruntime. No backend imports,
no network calls, no database access. Returns structured JSON containing text,
pixel bounding boxes, and genuine RapidOCR recognition scores.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import sys
from pathlib import Path


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _fail(output_path: Path, error_code: str, message: str, exit_code: int = 1) -> int:
    try:
        _write_json(
            output_path,
            {"ok": False, "error_code": error_code, "error": message},
        )
    except OSError:
        pass
    return exit_code


def _extract_bbox(raw_box) -> list[float] | None:
    """Convert a 4-point OCR polygon into an axis-aligned [x0, y0, x1, y1] box."""
    try:
        if not raw_box or len(raw_box) < 2:
            return None
        xs: list[float] = []
        ys: list[float] = []
        for point in raw_box:
            x = float(point[0])
            y = float(point[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                return None
            xs.append(x)
            ys.append(y)
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 <= x0 or y1 <= y0:
            return None
        return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]
    except (TypeError, ValueError, IndexError):
        return None


def _run_worker(manifest_path: Path, output_path: Path) -> int:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("pages")
        if not isinstance(entries, list) or not entries:
            return _fail(output_path, "invalid_manifest", "No pages were supplied for OCR.")
    except Exception:
        return _fail(output_path, "invalid_manifest", "The OCR request could not be read.")

    try:
        from PIL import Image, ImageOps
    except Exception:
        return _fail(
            output_path,
            "ocr_unavailable",
            "The offline OCR environment is missing image-reading support.",
            exit_code=2,
        )

    try:
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return _fail(
            output_path,
            "ocr_unavailable",
            "The offline OCR engine is not installed in the configured OCR environment.",
            exit_code=2,
        )

    try:
        version = importlib.metadata.version("rapidocr-onnxruntime")
    except Exception:
        version = "unknown"

    try:
        engine = RapidOCR()
    except Exception:
        return _fail(
            output_path,
            "ocr_init_failed",
            "The offline OCR engine could not be initialized.",
        )

    pages_out: list[dict] = []
    for entry in entries:
        try:
            page_no = int(entry["page"])
            image_path = Path(entry["path"])
            max_pixels = int(entry.get("max_pixels", 40_000_000))
        except Exception:
            return _fail(output_path, "invalid_manifest", "An OCR page request was invalid.")

        if page_no < 1 or max_pixels < 1:
            return _fail(output_path, "invalid_manifest", "An OCR page request was invalid.")

        try:
            Image.MAX_IMAGE_PIXELS = max_pixels
            with Image.open(image_path) as im:
                width, height = im.size
                if width <= 0 or height <= 0:
                    return _fail(output_path, "invalid_image", "The page image has invalid dimensions.")
                if width * height > max_pixels:
                    return _fail(
                        output_path,
                        "image_too_large",
                        "The page image exceeds the maximum supported pixel limit.",
                    )
                oriented = ImageOps.exif_transpose(im)
                rgb = oriented.convert("RGB")
                width, height = rgb.size
                array = np.asarray(rgb)
        except Exception:
            return _fail(
                output_path,
                "invalid_image",
                "The page image could not be opened for OCR.",
            )

        try:
            raw_output = engine(array)
            raw_items = raw_output[0] if isinstance(raw_output, tuple) else raw_output
        except Exception:
            return _fail(
                output_path,
                "ocr_processing_failed",
                "Offline OCR failed while reading a page.",
            )

        items_out: list[dict] = []
        if raw_items:
            for raw_item in raw_items:
                if not isinstance(raw_item, (list, tuple)) or len(raw_item) < 2:
                    continue
                raw_text = raw_item[1]
                if not isinstance(raw_text, str):
                    continue
                text = raw_text.strip()
                if not text:
                    continue
                bbox = _extract_bbox(raw_item[0])
                score: float | None = None
                if len(raw_item) >= 3 and isinstance(raw_item[2], (int, float)):
                    val = float(raw_item[2])
                    if math.isfinite(val):
                        score = round(max(0.0, min(1.0, val)), 4)
                items_out.append({"bbox": bbox, "text": text, "score": score})

        pages_out.append(
            {
                "page": page_no,
                "width_px": int(width),
                "height_px": int(height),
                "items": items_out,
            }
        )

    _write_json(
        output_path,
        {
            "ok": True,
            "engine": "rapidocr",
            "version": version,
            "pages": pages_out,
        },
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LedgerLens isolated offline OCR worker.")
    parser.add_argument("--manifest", required=True, help="Input JSON manifest path.")
    parser.add_argument("--output", required=True, help="Output JSON result path.")
    args = parser.parse_args(argv)
    return _run_worker(Path(args.manifest), Path(args.output))


if __name__ == "__main__":
    raise SystemExit(main())
