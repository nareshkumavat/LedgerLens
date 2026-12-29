"""Phase 1 OCR feasibility probe (investigation tool, not an application module).

The probe measures RapidOCR on five synthetic sample pages that were rendered to
images with a light "scan" effect. Tesseract and PaddleOCR are not handled here.

Three steps, using two isolated environments:

  1. Prepare images (main .venv with pymupdf and Pillow):
       .venv/Scripts/python.exe tools/ocr_probe.py prepare --dir <temp_dir>

  2. Run RapidOCR (.venv-ocr with rapidocr_onnxruntime only):
       .venv-ocr/Scripts/python.exe tools/ocr_probe.py run --dir <temp_dir>

  3. Evaluate against native PDF text and expected fields (main .venv):
       .venv/Scripts/python.exe tools/ocr_probe.py evaluate --dir <temp_dir>

Everything is written to <temp_dir>. The sample PDFs themselves are not changed.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# (transaction number, document key): covers all three templates and all doc types.
PROBE_PAGES = [
    (1, "invoice"),   # Template A, clean invoice
    (2, "po"),        # Template C, PO
    (3, "grn"),       # Template B, GRN
    (15, "invoice"),  # Template C, missing-line invoice
    (12, "po"),       # Template A, price-mismatch PO
]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _squash(text: str) -> str:
    """Remove all whitespace so word-spacing differences do not hide real reads."""
    return re.sub(r"\s+", "", text)


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _expected_checks(spec: dict, gt: dict, doc_key: str) -> list[dict]:
    """Key values a reader should recover from this page (labels + exact strings)."""
    from sample_calc import format_inr

    doc = spec["documents"][doc_key]
    checks = [
        {"label": "document_number", "value": doc["number"]},
        {"label": "supplier_name", "value": spec["supplier"]["name"]},
        {"label": "supplier_gstin", "value": spec["supplier"]["gstin"]},
        {"label": "buyer_name", "value": spec["buyer"]["name"]},
        {"label": "buyer_gstin", "value": spec["buyer"]["gstin"]},
        {"label": "stated_total", "value": format_inr(doc["stated_totals"]["total"])},
        {"label": "taxable_subtotal", "value": format_inr(doc["correct_totals"]["subtotal"])},
    ]
    for index, line in enumerate(gt["expected_line_items"][doc_key]):
        if line.get("sku"):
            checks.append({"label": f"line{index}_sku", "value": line["sku"]})
        checks.append({"label": f"line{index}_description", "value": line["description"]})
        checks.append({"label": f"line{index}_amount", "value": format_inr(line["line_amount"])})
    return checks


def cmd_prepare(args) -> int:
    import pymupdf
    from PIL import Image

    out_dir = Path(args.dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    samples_dir = PROJECT_ROOT / "samples"
    manifest = {"pages": []}

    for txn_no, doc_key in PROBE_PAGES:
        spec = _load_json(samples_dir / "specs" / f"txn_{txn_no:04d}.json")
        gt = _load_json(samples_dir / "ground_truth" / f"txn_{txn_no:04d}.json")
        pdf_path = samples_dir / "demo_clean" / f"txn_{txn_no:04d}_{doc_key}.pdf"
        page_id = f"txn_{txn_no:04d}_{doc_key}"

        pdf = pymupdf.open(str(pdf_path))
        try:
            page = pdf[0]
            reference_text = _norm(page.get_text())
            pix = page.get_pixmap(dpi=150)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        finally:
            pdf.close()

        # Light scan simulation: small rotation and JPEG compression.
        image = image.rotate(0.6, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
        image_name = f"{page_id}.jpg"
        image.save(out_dir / image_name, "JPEG", quality=70)

        manifest["pages"].append(
            {
                "page_id": page_id,
                "transaction_id": spec["transaction_id"],
                "doc_key": doc_key,
                "template": spec["documents"][doc_key]["template"],
                "source_pdf": str(pdf_path.relative_to(PROJECT_ROOT)),
                "image": image_name,
                "image_size_px": [image.width, image.height],
                "reference_text": reference_text,
                "checks": _expected_checks(spec, gt, doc_key),
            }
        )
        print(f"Prepared {image_name} ({image.width}x{image.height}) from template {spec['documents'][doc_key]['template']}")

    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_dir / 'manifest.json'}")
    return 0


def cmd_run(args) -> int:
    from rapidocr_onnxruntime import RapidOCR

    out_dir = Path(args.dir)
    manifest = _load_json(out_dir / "manifest.json")

    start = time.perf_counter()
    engine = RapidOCR()
    init_seconds = time.perf_counter() - start

    results = []
    for page in manifest["pages"]:
        image_path = out_dir / page["image"]
        page_start = time.perf_counter()
        output = engine(str(image_path))
        wall_seconds = time.perf_counter() - page_start
        items = output[0] if isinstance(output, tuple) else output
        texts = []
        scores = []
        if items:
            for item in items:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    text = item[1]
                    score = item[2] if len(item) >= 3 else None
                    if isinstance(text, str):
                        texts.append(text)
                    if isinstance(score, (int, float)):
                        scores.append(float(score))
        ocr_text = _norm(" ".join(texts))
        mean_score = statistics.mean(scores) if scores else None
        results.append(
            {
                "page_id": page["page_id"],
                "wall_seconds": round(wall_seconds, 3),
                "detected_text_items": len(texts),
                "mean_recognition_score": round(mean_score, 4) if mean_score is not None else None,
                "ocr_text": ocr_text,
            }
        )
        print(f"{page['page_id']}: {wall_seconds:.3f} s, {len(texts)} text items")

    payload = {
        "engine": "rapidocr_onnxruntime",
        "init_seconds": round(init_seconds, 3),
        "pages": results,
    }
    (out_dir / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Engine init: {init_seconds:.3f} s")
    print(f"Wrote {out_dir / 'results.json'}")
    return 0


def cmd_evaluate(args) -> int:
    out_dir = Path(args.dir)
    manifest = _load_json(out_dir / "manifest.json")
    results = _load_json(out_dir / "results.json")
    by_id = {page["page_id"]: page for page in results["pages"]}

    report_pages = []
    total_checks = 0
    total_passed = 0
    for page in manifest["pages"]:
        result = by_id[page["page_id"]]
        ocr_text = result["ocr_text"]
        squashed_ocr = _squash(ocr_text)
        squashed_reference = _squash(page["reference_text"])
        similarity = difflib.SequenceMatcher(None, squashed_reference, squashed_ocr).ratio()
        passed = []
        missed = []
        for check in page["checks"]:
            if _squash(check["value"]) in squashed_ocr:
                passed.append(check)
            else:
                missed.append(check)
        total_checks += len(page["checks"])
        total_passed += len(passed)
        report_pages.append(
            {
                "page_id": page["page_id"],
                "template": page["template"],
                "wall_seconds": result["wall_seconds"],
                "mean_recognition_score": result["mean_recognition_score"],
                "text_similarity_to_native_pdf_text_ignoring_spaces": round(similarity, 4),
                "checks_passed": len(passed),
                "checks_total": len(page["checks"]),
                "missed_checks": [f"{c['label']}={c['value']}" for c in missed],
            }
        )

    times = [page["wall_seconds"] for page in results["pages"]]
    report = {
        "engine": results["engine"],
        "engine_init_seconds": results["init_seconds"],
        "pages_measured": len(report_pages),
        "median_seconds_per_page": round(statistics.median(times), 3),
        "mean_seconds_per_page": round(statistics.mean(times), 3),
        "min_seconds_per_page": min(times),
        "max_seconds_per_page": max(times),
        "exact_key_value_checks_passed": total_passed,
        "exact_key_value_checks_total": total_checks,
        "pages": report_pages,
        "note": "Measurements on synthetic scanned pages only. Not a real-world accuracy claim.",
    }
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"Engine: {report['engine']} (init {report['engine_init_seconds']} s)")
    print(f"Median seconds/page: {report['median_seconds_per_page']} (mean {report['mean_seconds_per_page']})")
    print(f"Exact key-value checks: {total_passed}/{total_checks}")
    for page in report_pages:
        print(
            f"  {page['page_id']} (template {page['template']}): {page['wall_seconds']} s, "
            f"similarity {page['text_similarity_to_native_pdf_text_ignoring_spaces']}, "
            f"checks {page['checks_passed']}/{page['checks_total']}"
        )
        for missed in page["missed_checks"][:6]:
            print(f"    missed: {missed}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="LedgerLens Phase 1 OCR feasibility probe.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "run", "evaluate"):
        sub.add_parser(name).add_argument("--dir", required=True, help="Working folder for probe images and results.")
    args = parser.parse_args(argv)
    if args.command == "prepare":
        return cmd_prepare(args)
    if args.command == "run":
        return cmd_run(args)
    return cmd_evaluate(args)


if __name__ == "__main__":
    raise SystemExit(main())
