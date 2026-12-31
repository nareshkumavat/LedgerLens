"""Evaluate LedgerLens extraction pipeline against the Phase 3.3/3.3.1 evaluation corpus.

Measures (separately for dev and held_out splits, never hiding weak fields):
  - Document-level: classification accuracy, success/review/failure counts, method counts
  - Header-field: applicable expected count, exact normalized match, exact raw match,
    whitespace-only diff (kept visible), content/character error, expected_missing,
    explicitly_absent (and hallucinated count), and not_applicable count
  - Line-item: row detection (detected / missing / extra) separated from complete row
    correctness (complete_exact, complete_ws_collapsed, complete_financial), plus
    per-property metrics across ALL applicable expected rows (missed rows count as missing)
  - Evidence: in_bounds_bbox_coverage (bounds check only — NOT coordinate accuracy proof!)
    kept separate from visually_verified_alignment (actually inspected Chrome screenshots)
  - OCR confidence vs correctness: includes both header fields and line-item rows

Usage:
  .venv-backend\\Scripts\\python.exe tools\\evaluate_extraction.py --corpus <dir> --report <out.json> [--split all|dev|held_out] [--no-ocr]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.config import Settings
from app.services.classify import classify_text
from app.services.evidence import image_page_info
from app.services.extract.native_pdf import MIN_USABLE_TEXT_CHARS, extract_native_pdf
from app.services.extract.ocr import (
    OcrError,
    OcrUnavailableError,
    run_ocr_for_image,
    run_ocr_for_pdf_pages,
)
from app.services.ingest import extract_structured

MONEY_KEYS = frozenset(
    {"taxable_subtotal", "cgst", "sgst", "igst", "stated_total", "other_charges", "discounts", "unit_price", "line_amount"}
)
QTY_KEYS = frozenset({"quantity", "ordered_qty", "received_qty", "accepted_qty", "rejected_qty"})
UPPER_KEYS = frozenset({"supplier_gstin", "buyer_gstin", "sku", "unit", "currency"})
FINANCIAL_LINE_KEYS = frozenset(
    {"sku", "quantity", "ordered_qty", "received_qty", "accepted_qty", "rejected_qty", "unit", "unit_price", "tax_rate", "line_amount"}
)
ALL_LINE_KEYS = (
    "sku", "description", "quantity", "ordered_qty", "received_qty",
    "accepted_qty", "rejected_qty", "unit", "unit_price", "tax_rate", "line_amount",
)

# Documents/fields actually inspected visually in Chrome screenshots during Phase 3.2/3.3.
# In-bounds bbox checks alone are NEVER treated as proof of coordinate alignment.
VISUALLY_VERIFIED_ALIGNMENT = {
    "D1_gst_boxed_invoice__native_pdf": {
        "fields": ["document_number"],
        "screenshot": "p33_d1_evidence_1440.png",
        "result": "visually_aligned",
    },
}


def _norm_cmp(key: str, val: str | None) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if key in MONEY_KEYS:
        try:
            return f"{Decimal(s.replace(',', '')):.2f}"
        except Exception:
            return s
    if key in QTY_KEYS:
        try:
            txt = format(Decimal(s.replace(",", "")).normalize(), "f")
            return "0" if txt in ("-0", "") else txt
        except Exception:
            return s
    if key == "tax_rate":
        try:
            raw = s[:-1].strip() if s.endswith("%") else s
            dec = Decimal(raw) / (Decimal("100") if s.endswith("%") else Decimal("1"))
            return format(dec.normalize(), "f")
        except Exception:
            return s
    if key in UPPER_KEYS:
        return " ".join(s.upper().split())
    return " ".join(s.lower().split())


def _squash(val: str | None) -> str:
    return "".join(str(val or "").lower().split())


def _classify_match(key: str, expected: str, actual_norm: str | None, actual_raw: str | None) -> str:
    """Return one of: exact_match | ws_only_diff | content_error | expected_missing."""
    if actual_norm is None and actual_raw is None:
        return "expected_missing"
    candidate = actual_norm if actual_norm is not None else actual_raw
    exp_n = _norm_cmp(key, expected)
    act_n = _norm_cmp(key, candidate)
    if exp_n == act_n:
        return "exact_match"
    if _squash(exp_n) == _squash(act_n):
        return "ws_only_diff"
    return "content_error"


def _match_line_items(
    expected_rows: list[dict[str, Any]],
    expected_meta: list[dict[str, str]],
    actual_rows: list[Any],
) -> tuple[list[tuple[dict, dict, Any]], list[tuple[dict, dict]], list[Any]]:
    used_act: set[int] = set()
    pairs: list[tuple[dict, dict, Any]] = []
    missed: list[tuple[dict, dict]] = []

    def _desc_similar(exp_desc: str, act_desc: str | None) -> bool:
        if not act_desc:
            return False
        a = _squash(exp_desc)
        b = _squash(act_desc)
        return a == b or (len(a) >= 12 and (a[:16] in b or b[:16] in a))

    for exp, meta in zip(expected_rows, expected_meta):
        found = None
        exp_sku = _norm_cmp("sku", exp.get("sku")) if meta.get("sku") == "expected_present" else None
        for idx, act in enumerate(actual_rows):
            if idx in used_act:
                continue
            act_sku = _norm_cmp("sku", act.norm.get("sku") or act.raw.get("sku"))
            if exp_sku and act_sku and exp_sku == act_sku:
                found = idx
                break
        if found is None:
            for idx, act in enumerate(actual_rows):
                if idx in used_act:
                    continue
                if _desc_similar(exp["description"], act.norm.get("description") or act.raw.get("description")):
                    found = idx
                    break
        if found is not None:
            used_act.add(found)
            pairs.append((exp, meta, actual_rows[found]))
        else:
            missed.append((exp, meta))
    extra = [act for idx, act in enumerate(actual_rows) if idx not in used_act]
    return pairs, missed, extra


def _bbox_in_bounds(bbox: list[float] | None, page_w: float, page_h: float) -> bool:
    if not bbox or len(bbox) != 4:
        return False
    x0, y0, x1, y1 = bbox
    return 0.0 <= x0 < x1 <= page_w + 1.0 and 0.0 <= y0 < y1 <= page_h + 1.0


def evaluate_document(entry: dict[str, Any], corpus_dir: Path, settings: Settings) -> dict[str, Any]:
    file_path = corpus_dir / "documents" / entry["file"]
    gt = json.loads((corpus_dir / "ground_truth" / entry["gt_file"]).read_text(encoding="utf-8"))
    data = file_path.read_bytes()
    media_type = entry["media_type"]

    pages = []
    method = "none"
    page_dims: dict[int, tuple[float, float]] = {}
    failed_error = None

    try:
        if media_type != "application/pdf":
            info = image_page_info(data, media_type, 1, max_pixels=settings.max_image_pixels)
            page_dims[1] = (float(info["page_width"]), float(info["page_height"]))
            ocr_page, _res = run_ocr_for_image(data, media_type, settings)
            pages = [ocr_page]
            method = "ocr"
        else:
            native = extract_native_pdf(data)
            for p in native.pages:
                page_dims[p.number] = (float(p.width), float(p.height))
            ocr_nums = [p.number for p in native.pages if len("".join(p.text.split())) < MIN_USABLE_TEXT_CHARS]
            if not ocr_nums:
                pages = native.pages
                method = "native"
            else:
                ocr_map, _res = run_ocr_for_pdf_pages(data, ocr_nums, settings)
                pages = [ocr_map.get(p.number, p) for p in native.pages]
                method = "mixed" if len(ocr_nums) < len(native.pages) else "ocr"
    except (OcrUnavailableError, OcrError) as exc:
        failed_error = str(exc)
    except Exception as exc:
        failed_error = f"{type(exc).__name__}: {exc}"

    field_meta: dict[str, str] = gt["field_expectations"]
    line_meta_list: list[dict[str, str]] = gt["line_expectations"]

    if failed_error is not None:
        return {
            "doc_id": entry["doc_id"],
            "split": entry["split"],
            "layout_family": entry["layout_family"],
            "variant": entry["variant"],
            "expected_doc_type": gt["expected_doc_type"],
            "predicted_doc_type": "error",
            "method": method,
            "failed": True,
            "error": failed_error,
            "field_results": {},
            "line_summary": {
                "expected_rows": len(gt["expected_line_items"]),
                "detected_rows": 0,
                "missing_rows": len(gt["expected_line_items"]),
                "extra_rows": 0,
                "complete_exact_rows": 0,
                "complete_ws_collapsed_rows": 0,
                "complete_financial_rows": 0,
                "props": {},
            },
            "evidence": {"checked": 0, "in_bounds": 0, "visually_verified": VISUALLY_VERIFIED_ALIGNMENT.get(entry["doc_id"])},
            "ocr_conf_buckets": {},
            "needs_review": True,
            "warnings": [],
        }

    cls_res = classify_text(pages[0].text if pages else "")
    ext = extract_structured(pages, cls_res.document_type)
    pred_type = cls_res.document_type if cls_res.document_type != "unknown" else ext.effective_doc_type
    by_field = {f.field_name: f for f in ext.fields}

    field_results: dict[str, dict[str, Any]] = {}
    ev_checked = 0
    ev_in_bounds = 0
    conf_buckets: dict[str, dict[str, int]] = defaultdict(
        lambda: {"exact_match": 0, "ws_only_diff": 0, "content_error": 0, "expected_missing": 0}
    )

    for fname, state in field_meta.items():
        actual_obj = by_field.get(fname)
        if state == "not_applicable":
            field_results[fname] = {"expectation": "not_applicable", "outcome": "not_applicable"}
            continue
        if state == "explicitly_absent":
            present = actual_obj is not None and (actual_obj.normalised_value is not None or actual_obj.raw_value is not None)
            field_results[fname] = {
                "expectation": "explicitly_absent",
                "outcome": "absent_hallucinated" if present else "absent_ok",
                "actual": actual_obj.normalised_value if present else None,
            }
            continue

        # expected_present
        exp_val = gt["expected_fields"][fname]
        if actual_obj is None or (actual_obj.normalised_value is None and actual_obj.raw_value is None):
            field_results[fname] = {
                "expectation": "expected_present",
                "outcome": "expected_missing",
                "expected": exp_val,
                "actual": None,
                "raw": None,
                "exact_raw_match": False,
                "confidence": None,
                "in_bounds": False,
            }
            continue

        outcome = _classify_match(fname, exp_val, actual_obj.normalised_value, actual_obj.raw_value)
        exact_raw = actual_obj.raw_value is not None and actual_obj.raw_value.strip() == str(exp_val).strip()
        pw, ph = page_dims.get(actual_obj.page, (595.0, 842.0))
        ev_checked += 1
        in_b = _bbox_in_bounds(actual_obj.bbox, pw, ph)
        if in_b:
            ev_in_bounds += 1
        if actual_obj.method == "ocr" and actual_obj.confidence is not None:
            bucket = "high>=0.85" if actual_obj.confidence >= 0.85 else "low<0.85"
            conf_buckets[bucket][outcome] += 1
        field_results[fname] = {
            "expectation": "expected_present",
            "outcome": outcome,
            "expected": exp_val,
            "actual": actual_obj.normalised_value,
            "raw": actual_obj.raw_value,
            "exact_raw_match": exact_raw,
            "confidence": actual_obj.confidence,
            "method": actual_obj.method,
            "in_bounds": in_b,
        }

    # Line items: count ALL applicable expected properties (including on missed rows!).
    pairs, missed_rows, extra_rows = _match_line_items(gt["expected_line_items"], line_meta_list, ext.line_items)
    prop_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "applicable": 0,
            "exact_match": 0,
            "ws_only_diff": 0,
            "content_error": 0,
            "expected_missing": 0,
            "exact_raw_match": 0,
            "explicitly_absent": 0,
            "absent_hallucinated": 0,
            "not_applicable": 0,
        }
    )

    complete_exact = 0
    complete_ws = 0
    complete_fin = 0

    for exp_row, meta, act_row in pairs:
        pw, ph = page_dims.get(act_row.page, (595.0, 842.0))
        ev_checked += 1
        if _bbox_in_bounds(act_row.bbox, pw, ph):
            ev_in_bounds += 1

        row_all_exact = True
        row_all_ws = True
        row_all_fin = True
        row_outcomes_ocr: list[str] = []

        for k in ALL_LINE_KEYS:
            st = meta[k]
            if st == "not_applicable":
                prop_counts[k]["not_applicable"] += 1
                continue
            if st == "explicitly_absent":
                prop_counts[k]["explicitly_absent"] += 1
                val = act_row.norm.get(k) if act_row.norm.get(k) is not None else act_row.raw.get(k)
                if val is not None:
                    prop_counts[k]["absent_hallucinated"] += 1
                continue

            # expected_present
            prop_counts[k]["applicable"] += 1
            exp_v = exp_row[k]
            act_n = act_row.norm.get(k)
            act_r = act_row.raw.get(k)
            outcome = _classify_match(k, exp_v, act_n, act_r)
            prop_counts[k][outcome] += 1
            if act_r is not None and act_r.strip() == str(exp_v).strip():
                prop_counts[k]["exact_raw_match"] += 1

            if outcome != "exact_match":
                row_all_exact = False
            if outcome not in ("exact_match", "ws_only_diff"):
                row_all_ws = False
            if k in FINANCIAL_LINE_KEYS and outcome != "exact_match":
                row_all_fin = False
            if act_row.method == "ocr" and act_row.confidence is not None:
                row_outcomes_ocr.append(outcome)

        if row_all_exact:
            complete_exact += 1
        if row_all_ws:
            complete_ws += 1
        if row_all_fin:
            complete_fin += 1
        if act_row.method == "ocr" and act_row.confidence is not None and row_outcomes_ocr:
            bucket = "high>=0.85" if act_row.confidence >= 0.85 else "low<0.85"
            for oc in row_outcomes_ocr:
                conf_buckets[bucket][oc] += 1

    # Properties of completely missed rows MUST count in applicable & expected_missing.
    for _exp_row, meta in missed_rows:
        for k in ALL_LINE_KEYS:
            st = meta[k]
            if st == "not_applicable":
                prop_counts[k]["not_applicable"] += 1
            elif st == "explicitly_absent":
                prop_counts[k]["explicitly_absent"] += 1
            else:
                prop_counts[k]["applicable"] += 1
                prop_counts[k]["expected_missing"] += 1

    needs_review = (
        bool(ext.warnings)
        or any(bool(f.validation_flags) for f in ext.fields)
        or any(bool(r.validation_flags) for r in ext.line_items)
    )
    return {
        "doc_id": entry["doc_id"],
        "split": entry["split"],
        "layout_family": entry["layout_family"],
        "variant": entry["variant"],
        "expected_doc_type": gt["expected_doc_type"],
        "predicted_doc_type": pred_type,
        "method": method,
        "failed": False,
        "error": None,
        "field_results": field_results,
        "line_summary": {
            "expected_rows": len(gt["expected_line_items"]),
            "detected_rows": len(pairs),
            "missing_rows": len(missed_rows),
            "extra_rows": len(extra_rows),
            "complete_exact_rows": complete_exact,
            "complete_ws_collapsed_rows": complete_ws,
            "complete_financial_rows": complete_fin,
            "props": {k: dict(v) for k, v in prop_counts.items()},
        },
        "evidence": {
            "checked": ev_checked,
            "in_bounds": ev_in_bounds,
            "visually_verified": VISUALLY_VERIFIED_ALIGNMENT.get(entry["doc_id"]),
        },
        "ocr_conf_buckets": {k: dict(v) for k, v in conf_buckets.items()},
        "needs_review": needs_review,
        "warnings": ext.warnings,
    }


def summarize_split(docs: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(docs)
    if n == 0:
        return {}
    cls_ok = sum(1 for d in docs if d["predicted_doc_type"] == d["expected_doc_type"])
    failed = sum(1 for d in docs if d["failed"])
    review = sum(1 for d in docs if d["needs_review"])
    methods: dict[str, int] = defaultdict(int)
    for d in docs:
        methods[d["method"]] += 1

    hdr_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "applicable": 0,
            "exact_match": 0,
            "ws_only_diff": 0,
            "content_error": 0,
            "expected_missing": 0,
            "exact_raw_match": 0,
            "explicitly_absent": 0,
            "absent_hallucinated": 0,
            "not_applicable": 0,
        }
    )
    prop_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "applicable": 0,
            "exact_match": 0,
            "ws_only_diff": 0,
            "content_error": 0,
            "expected_missing": 0,
            "exact_raw_match": 0,
            "explicitly_absent": 0,
            "absent_hallucinated": 0,
            "not_applicable": 0,
        }
    )
    conf_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"exact_match": 0, "ws_only_diff": 0, "content_error": 0, "expected_missing": 0}
    )
    ls_tot = {
        "expected_rows": 0,
        "detected_rows": 0,
        "missing_rows": 0,
        "extra_rows": 0,
        "complete_exact_rows": 0,
        "complete_ws_collapsed_rows": 0,
        "complete_financial_rows": 0,
    }
    ev_checked = ev_in_bounds = ev_visually_inspected = 0

    for d in docs:
        for fn, fr in d["field_results"].items():
            exp_st = fr["expectation"]
            if exp_st == "not_applicable":
                hdr_stats[fn]["not_applicable"] += 1
            elif exp_st == "explicitly_absent":
                hdr_stats[fn]["explicitly_absent"] += 1
                if fr["outcome"] == "absent_hallucinated":
                    hdr_stats[fn]["absent_hallucinated"] += 1
            else:
                hdr_stats[fn]["applicable"] += 1
                hdr_stats[fn][fr["outcome"]] += 1
                if fr.get("exact_raw_match"):
                    hdr_stats[fn]["exact_raw_match"] += 1
        ls = d["line_summary"]
        for key in ls_tot:
            ls_tot[key] += ls[key]
        for k, v in ls["props"].items():
            for sk in prop_stats[k]:
                prop_stats[k][sk] += v.get(sk, 0)
        ev_checked += d["evidence"]["checked"]
        ev_in_bounds += d["evidence"]["in_bounds"]
        if d["evidence"]["visually_verified"]:
            ev_visually_inspected += 1
        for bk, bv in d["ocr_conf_buckets"].items():
            for sk in conf_stats[bk]:
                conf_stats[bk][sk] += bv.get(sk, 0)

    return {
        "documents": n,
        "classification_correct": cls_ok,
        "extraction_failed": failed,
        "needs_review": review,
        "methods": dict(methods),
        "header_fields": {k: dict(v) for k, v in sorted(hdr_stats.items())},
        "lines": ls_tot,
        "line_props_all_expected_rows": {k: dict(v) for k, v in sorted(prop_stats.items())},
        "evidence": {
            "in_bounds_bbox_coverage": {"in_bounds": ev_in_bounds, "checked": ev_checked},
            "visually_verified_alignment_docs": ev_visually_inspected,
            "not_visually_inspected_docs": n - ev_visually_inspected,
        },
        "ocr_confidence_vs_correctness": {k: dict(v) for k, v in sorted(conf_stats.items())},
    }


def _print_summary(label: str, s: dict[str, Any]) -> None:
    if not s:
        return
    ln = s["lines"]
    ev = s["evidence"]["in_bounds_bbox_coverage"]
    print(f"\n=== {label} ({s['documents']} docs) ===")
    print(f"  Classification: {s['classification_correct']}/{s['documents']} | Failed: {s['extraction_failed']} | Needs review: {s['needs_review']} | Methods: {s['methods']}")
    print(
        f"  Lines detection: detected {ln['detected_rows']}/{ln['expected_rows']}, missing {ln['missing_rows']}, extra {ln['extra_rows']} | "
        f"complete_exact={ln['complete_exact_rows']}/{ln['expected_rows']}, "
        f"complete_ws_collapsed={ln['complete_ws_collapsed_rows']}/{ln['expected_rows']}, "
        f"complete_financial={ln['complete_financial_rows']}/{ln['expected_rows']}"
    )
    print(
        f"  Evidence in_bounds_bbox_coverage: {ev['in_bounds']}/{ev['checked']} "
        f"(NOT coordinate accuracy proof) | visually_verified_docs: {s['evidence']['visually_verified_alignment_docs']}/{s['documents']}"
    )
    print("  Header fields (exact/applicable | raw_exact | ws_diff | content_err | miss | abs_ok(halluc) | n/a):")
    for k, v in s["header_fields"].items():
        if v["applicable"] == 0 and v["absent_hallucinated"] == 0:
            continue
        abs_ok = v["explicitly_absent"] - v["absent_hallucinated"]
        print(
            f"    {k:18s}: {v['exact_match']:2d}/{v['applicable']:2d} | raw={v['exact_raw_match']:2d} | "
            f"ws={v['ws_only_diff']:2d} | err={v['content_error']:2d} | miss={v['expected_missing']:2d} | "
            f"abs={abs_ok}({v['absent_hallucinated']}) | n/a={v['not_applicable']}"
        )
    print("  Line properties across ALL expected rows (exact/applicable | raw_exact | ws_diff | content_err | miss | abs_ok(halluc) | n/a):")
    for k, v in s["line_props_all_expected_rows"].items():
        abs_ok = v["explicitly_absent"] - v["absent_hallucinated"]
        print(
            f"    {k:18s}: {v['exact_match']:2d}/{v['applicable']:2d} | raw={v['exact_raw_match']:2d} | "
            f"ws={v['ws_only_diff']:2d} | err={v['content_error']:2d} | miss={v['expected_missing']:2d} | "
            f"abs={abs_ok}({v['absent_hallucinated']}) | n/a={v['not_applicable']}"
        )
    if s["ocr_confidence_vs_correctness"]:
        print(f"  OCR confidence vs correctness (headers + line props): {s['ocr_confidence_vs_correctness']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate LedgerLens extraction on Phase 3.3/3.3.1 corpus.")
    parser.add_argument("--corpus", required=True, help="Corpus directory from eval_corpus_gen.py")
    parser.add_argument("--report", required=True, help="JSON report output path")
    parser.add_argument("--split", default="all", choices=("all", "dev", "held_out"))
    parser.add_argument("--no-ocr", action="store_true")
    args = parser.parse_args(argv)

    corpus_dir = Path(args.corpus)
    manifest = json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = manifest["entries"]
    if args.split != "all":
        entries = [e for e in entries if e["split"] == args.split]

    settings = Settings(ocr_enabled=not args.no_ocr)
    results = []
    for entry in entries:
        print(f"Evaluating {entry['doc_id']}...", flush=True)
        results.append(evaluate_document(entry, corpus_dir, settings))

    dev_docs = [r for r in results if r["split"] == "dev"]
    held_docs = [r for r in results if r["split"] == "held_out"]
    report = {
        "corpus_version": manifest["corpus_version"],
        "source_note": manifest["source_note"],
        "metrics_note": (
            "in_bounds_bbox_coverage checks only whether bbox coordinates fall inside page bounds; "
            "it is NOT proof of visual alignment. Only visually_verified_alignment_docs were inspected in Chrome."
        ),
        "summary_dev": summarize_split(dev_docs),
        "summary_held_out": summarize_split(held_docs),
        "documents": results,
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    _print_summary("DEV", report["summary_dev"])
    _print_summary("HELD_OUT", report["summary_held_out"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
