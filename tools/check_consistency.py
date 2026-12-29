"""Consistency checker for the LedgerLens synthetic sample dataset.

Run from the project root:
    .venv/Scripts/python.exe tools/check_consistency.py

The checker distinguishes:
  * DEFECT: an unintended inconsistency (for example, a PDF total that does not
    equal the total recomputed from its lines and taxes, unless the ground truth
    declares an intentional arithmetic fault).
  * INTENTIONAL: a deliberate test discrepancy that the spec and ground truth
    declare. These are verified and reported, not repaired.

Exit code 0 means no defects. Exit code 1 means at least one defect.
"""

from __future__ import annotations

import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

try:
    import pymupdf
except ImportError:  # Older PyMuPDF releases use the module name "fitz".
    import fitz as pymupdf

from generate_samples import (
    DOC_KEYS,
    HELD_OUT_TXNS,
    SCENARIO_DESCRIPTIONS,
    SCENARIO_PLAN,
    TOTAL_SETS,
)
from sample_calc import (
    compute_document_totals,
    format_inr,
    is_valid_gstin_format,
    line_amount,
    line_tax,
    money_str,
    stated_from_correct,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _find_floats(value, path="root"):
    found = []
    if isinstance(value, float):
        found.append(path)
    elif isinstance(value, dict):
        for key, item in value.items():
            found.extend(_find_floats(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_find_floats(item, f"{path}[{index}]"))
    return found


def _totals_match(a: dict, b: dict) -> bool:
    if a.get("subtotal") != b.get("subtotal"):
        return False
    if a.get("total_tax") != b.get("total_tax"):
        return False
    if a.get("total") != b.get("total"):
        return False
    return a.get("taxes") == b.get("taxes")


def _expected_status(scenario: str, variant: str | None) -> str:
    if scenario == "missing_document":
        return "Incomplete"
    if scenario == "duplicate_invoice" and variant == "duplicate_copy":
        return "Needs review"
    if scenario == "incompatible_units":
        return "Needs review"
    if scenario in ("clean_match", "description_variation", "row_order_different", "duplicate_invoice"):
        return "Matched"
    return "Discrepancy"


def check_all(root=None) -> dict:
    root_path = Path(root) if root is not None else PROJECT_ROOT
    samples_dir = root_path / "samples"
    specs_dir = samples_dir / "specs"
    out_dir = samples_dir / "demo_clean"
    gt_dir = samples_dir / "ground_truth"

    defects: list[str] = []
    intentional: list[str] = []
    summary: dict = {}

    def defect(txn: str, message: str) -> None:
        defects.append(f"{txn}: {message}")

    expected_plan = {f"TXN-{n:04d}": (scenario, variant) for n, scenario, variant in SCENARIO_PLAN}

    # --- Load specs ---------------------------------------------------------
    spec_paths = sorted(specs_dir.glob("txn_*.json"))
    specs = {}
    if len(spec_paths) != TOTAL_SETS:
        defects.append(f"DATASET: expected {TOTAL_SETS} spec files, found {len(spec_paths)} in {specs_dir}")
    for path in spec_paths:
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            defects.append(f"{path.name}: invalid JSON: {exc}")
            continue
        txn_id = spec.get("transaction_id", path.stem)
        if txn_id in specs:
            defects.append(f"{txn_id}: duplicate transaction id in specs")
        specs[txn_id] = spec
        if path.name != f"{txn_id.lower().replace('-', '_')}.json":
            defect(txn_id, f"spec file name {path.name} does not match transaction id")
        floats = _find_floats(spec)
        if floats:
            defect(txn_id, f"floating-point values found in spec at: {', '.join(floats[:5])}")

    for txn_id in expected_plan:
        if txn_id not in specs:
            defects.append(f"{txn_id}: missing spec file")

    distribution_path = specs_dir / "distribution.json"
    distribution = None
    if distribution_path.exists():
        try:
            distribution = json.loads(distribution_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            defects.append(f"distribution.json: invalid JSON: {exc}")
    else:
        defects.append("DATASET: samples/specs/distribution.json is missing")

    # --- Scenario and structural checks -------------------------------------
    scenario_counts: dict[str, int] = {}
    pdf_expected: dict[str, list[str]] = {}
    intentional_arithmetic = []

    for txn_id in sorted(specs):
        spec = specs[txn_id]
        scenario = spec.get("scenario")
        variant = spec.get("scenario_variant")
        docs = spec.get("documents", {})

        if txn_id in expected_plan:
            want_scenario, want_variant = expected_plan[txn_id]
            if (scenario, variant) != (want_scenario, want_variant):
                defect(txn_id, f"scenario/variant is {scenario}/{variant}, expected {want_scenario}/{want_variant}")
        scenario_counts[scenario] = scenario_counts.get(scenario, 0) + 1

        txn_no = int(txn_id.split("-")[1])
        want_split = "test" if txn_no in HELD_OUT_TXNS else "train"
        if spec.get("dataset_split") != want_split:
            defect(txn_id, f"dataset_split is {spec.get('dataset_split')}, expected {want_split}")
        if distribution is not None and spec.get("seed") != distribution.get("seed"):
            defect(txn_id, "spec seed does not match distribution seed")

        # Party identifiers (fictional values, but format and checksum must be valid).
        for role in ("supplier", "buyer"):
            party = spec.get(role, {})
            gstin = party.get("gstin", "")
            if not is_valid_gstin_format(gstin):
                defect(txn_id, f"{role} GSTIN {gstin!r} fails format/checksum validation")
            elif gstin[:2] != party.get("state_code"):
                defect(txn_id, f"{role} GSTIN state code does not match party state code")
            if not party.get("name") or not party.get("address"):
                defect(txn_id, f"{role} name or address is missing")
        want_tax_mode = "cgst_sgst" if spec["supplier"]["state_code"] == spec["buyer"]["state_code"] else "igst"
        if spec.get("tax_mode") != want_tax_mode:
            defect(txn_id, f"tax_mode is {spec.get('tax_mode')}, expected {want_tax_mode}")

        # Presence pattern.
        present = {key: bool(docs.get(key, {}).get("present")) for key in DOC_KEYS}
        if not present["po"]:
            defect(txn_id, "PO must always be present")
        if scenario == "missing_document":
            missing_key = variant.replace("missing_", "")
            if missing_key not in DOC_KEYS:
                defect(txn_id, f"unknown missing_document variant {variant!r}")
            else:
                for key in DOC_KEYS:
                    if key == missing_key and present[key]:
                        defect(txn_id, f"{key} is marked present, expected it to be missing")
                    if key != missing_key and not present[key]:
                        defect(txn_id, f"{key} is missing, only {missing_key} should be missing")
        else:
            for key in DOC_KEYS:
                if not present[key]:
                    defect(txn_id, f"{key} is missing but scenario {scenario} needs all three documents")

        # Dates and cross references.
        def _parse_date(text: str):
            from datetime import datetime

            try:
                return datetime.strptime(text, "%d-%m-%Y").date()
            except (TypeError, ValueError):
                return None

        dates = {}
        for key in DOC_KEYS:
            if not present[key]:
                continue
            doc = docs[key]
            parsed = _parse_date(doc.get("date", ""))
            if parsed is None:
                defect(txn_id, f"{key} date {doc.get('date')!r} is not DD-MM-YYYY")
            else:
                dates[key] = parsed
            if doc.get("date_iso") != (parsed.isoformat() if parsed else None):
                defect(txn_id, f"{key} date_iso does not match date")
            if doc.get("template") not in ("A", "B", "C"):
                defect(txn_id, f"{key} has invalid template {doc.get('template')!r}")
        if "po" in dates and "grn" in dates and dates["grn"] < dates["po"]:
            defect(txn_id, "GRN date is before PO date")
        if "grn" in dates and "invoice" in dates and dates["invoice"] < dates["grn"]:
            defect(txn_id, "invoice date is before GRN date")
        if present["po"]:
            delivery = _parse_date(docs["po"].get("delivery_date", ""))
            if delivery is None or ("po" in dates and delivery < dates["po"]):
                defect(txn_id, "PO delivery date is invalid or before PO date")
        if present["grn"] and docs["grn"].get("po_reference") != docs["po"].get("number"):
            defect(txn_id, "GRN po_reference does not match the PO number")
        if present["invoice"]:
            if docs["invoice"].get("po_reference") != docs["po"].get("number"):
                defect(txn_id, "invoice po_reference does not match the PO number")
            want_grn_ref = docs["grn"].get("number") if present["grn"] else None
            if docs["invoice"].get("grn_reference") != want_grn_ref:
                defect(txn_id, "invoice grn_reference does not match the GRN state")

        # Document numbers are unique per document type across the dataset.
        # (Checked after the loop.)

        # --- Decimal recomputation from spec lines --------------------------
        recomputed: dict[str, dict] = {}
        for key in DOC_KEYS:
            if not present[key]:
                continue
            doc = docs[key]
            lines = doc.get("lines", [])
            if not isinstance(lines, list) or not lines:
                defect(txn_id, f"{key} has no line items")
                continue
            try:
                if key == "grn":
                    view = [
                        {"quantity": line["accepted_qty"], "unit_price": line["unit_price"], "tax_rate": line["tax_rate"]}
                        for line in lines
                    ]
                else:
                    view = [
                        {"quantity": line["quantity"], "unit_price": line["unit_price"], "tax_rate": line["tax_rate"]}
                        for line in lines
                    ]
                calc = compute_document_totals(view, spec["tax_mode"])
            except Exception as exc:  # malformed line data
                defect(txn_id, f"{key} line data cannot be computed: {exc}")
                continue
            recomputed[key] = calc
            if not _totals_match(calc, doc.get("correct_totals", {})):
                defect(txn_id, f"DEFECT: {key} correct_totals do not equal totals recomputed from its lines")
            fault = doc.get("totals_fault")
            declared_fault = any(
                f.get("type") == "invoice_total_arithmetic_error" and f.get("document") == key
                for f in spec.get("injected_faults", [])
            )
            if fault is None:
                if not _totals_match(calc, doc.get("stated_totals", {})):
                    defect(txn_id, f"DEFECT: {key} stated_totals differ from correct totals without a declared fault")
            else:
                if key != "invoice":
                    defect(txn_id, f"DEFECT: undeclared total fault on {key}; only invoice totals may be faulty")
                elif not declared_fault:
                    defect(txn_id, "DEFECT: invoice totals_fault exists but is not declared in injected_faults")
                else:
                    try:
                        expected_stated = stated_from_correct(calc, fault)
                    except Exception as exc:
                        defect(txn_id, f"invalid totals_fault: {exc}")
                        continue
                    if not _totals_match(expected_stated, doc.get("stated_totals", {})):
                        defect(txn_id, "DEFECT: invoice stated_totals do not equal correct totals plus the declared fault")
                    if fault.get("correct_value") != calc["total"]:
                        defect(txn_id, "DEFECT: declared fault correct_value does not equal the recomputed total")
                    if fault.get("field") != "stated_total":
                        defect(txn_id, "declared total fault must target stated_total")
                    try:
                        difference = Decimal(fault.get("difference", "0"))
                        stated_value = Decimal(fault.get("stated_value", "0"))
                        correct_value = Decimal(calc["total"])
                    except Exception as exc:
                        defect(txn_id, f"declared fault values are not decimals: {exc}")
                        continue
                    if difference == 0 or stated_value != correct_value + difference:
                        defect(txn_id, "DEFECT: declared total fault arithmetic does not hold")
                    else:
                        intentional_arithmetic.append(txn_id)

        # --- Ground truth ----------------------------------------------------
        gt_path = gt_dir / f"{txn_id.lower().replace('-', '_')}.json"
        if not gt_path.exists():
            defect(txn_id, f"ground truth file missing: {gt_path.name}")
            continue
        try:
            gt = json.loads(gt_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            defect(txn_id, f"ground truth JSON is invalid: {exc}")
            continue
        gt_floats = _find_floats(gt)
        if gt_floats:
            defect(txn_id, f"floating-point values found in ground truth at: {', '.join(gt_floats[:5])}")
        for field in ("transaction_id", "scenario", "scenario_variant", "dataset_split"):
            if gt.get(field) != spec.get(field):
                defect(txn_id, f"ground truth {field} does not match spec")
        if gt.get("injected_faults") != spec.get("injected_faults"):
            defect(txn_id, "ground truth injected_faults do not match spec")
        want_status = _expected_status(scenario, variant)
        if gt.get("expected_reconciliation_status") != want_status:
            defect(txn_id, f"expected_reconciliation_status is {gt.get('expected_reconciliation_status')!r}, expected {want_status!r}")

        expected_files = sorted(
            f"{txn_id.lower().replace('-', '_')}_{key}.pdf" for key in DOC_KEYS if present[key]
        )
        if sorted(gt.get("expected_files", [])) != expected_files:
            defect(txn_id, "ground truth expected_files do not match present documents")
        pdf_expected[txn_id] = expected_files

        gt_docs = gt.get("expected_documents", {})
        for key in DOC_KEYS:
            gt_doc = gt_docs.get(key, {})
            if bool(gt_doc.get("present")) != present[key]:
                defect(txn_id, f"ground truth expected_documents.{key}.present does not match spec")
                continue
            if not present[key]:
                continue
            doc = docs[key]
            want_file = f"{txn_id.lower().replace('-', '_')}_{key}.pdf"
            if gt_doc.get("file") != want_file:
                defect(txn_id, f"ground truth file name for {key} is wrong")
            if gt_doc.get("document_number") != doc.get("number"):
                defect(txn_id, f"ground truth document number for {key} does not match spec")
            if gt_doc.get("document_date") != doc.get("date"):
                defect(txn_id, f"ground truth document date for {key} does not match spec")
            if gt_doc.get("template") != doc.get("template"):
                defect(txn_id, f"ground truth template for {key} does not match spec")
            if gt_doc.get("stated_total") != doc.get("stated_totals", {}).get("total"):
                defect(txn_id, f"ground truth stated_total for {key} does not match spec")
            if gt_doc.get("correct_total") != doc.get("correct_totals", {}).get("total"):
                defect(txn_id, f"ground truth correct_total for {key} does not match spec")
            if bool(gt_doc.get("has_declared_total_fault")) != bool(doc.get("totals_fault")):
                defect(txn_id, f"ground truth has_declared_total_fault for {key} is wrong")

        # Header fields in ground truth vs spec.
        gt_headers = gt.get("expected_header_fields", {})
        for key in DOC_KEYS:
            if not present[key]:
                if gt_headers.get(key, {}).get("present") is not False:
                    defect(txn_id, f"ground truth header fields for missing {key} should be marked not present")
                continue
            doc = docs[key]
            headers = gt_headers.get(key, {})
            expected_headers = {
                "present": True,
                "document_number": doc["number"],
                "document_date": doc["date"],
                "document_date_iso": doc["date_iso"],
                "currency": "INR",
                "supplier_name": spec["supplier"]["name"],
                "supplier_gstin": spec["supplier"]["gstin"],
                "buyer_name": spec["buyer"]["name"],
                "buyer_gstin": spec["buyer"]["gstin"],
            }
            if key == "po":
                expected_headers["delivery_date"] = doc["delivery_date"]
            elif key == "grn":
                expected_headers["po_reference"] = doc["po_reference"]
                expected_headers["received_by"] = doc["received_by"]
            else:
                expected_headers["po_reference"] = doc["po_reference"]
                expected_headers["grn_reference"] = doc["grn_reference"]
                expected_headers["place_of_supply"] = f"{spec['buyer']['state']} ({spec['buyer']['state_code']})"
            if headers != expected_headers:
                defect(txn_id, f"ground truth header fields for {key} do not match spec")

        # Line items in ground truth vs spec, with Decimal amounts.
        gt_lines = gt.get("expected_line_items", {})
        for key in DOC_KEYS:
            if not present[key]:
                if gt_lines.get(key, []) != []:
                    defect(txn_id, f"ground truth line items for missing {key} should be empty")
                continue
            src_lines = docs[key]["lines"]
            got_lines = gt_lines.get(key, [])
            if len(got_lines) != len(src_lines):
                defect(txn_id, f"ground truth line count for {key} does not match spec")
                continue
            for index, (src, got) in enumerate(zip(src_lines, got_lines)):
                if got.get("row_index") != index:
                    defect(txn_id, f"ground truth row_index for {key} row {index} is wrong")
                if got.get("description") != src["description"]:
                    defect(txn_id, f"ground truth description mismatch for {key} row {index}")
                if got.get("sku") != src.get("sku"):
                    defect(txn_id, f"ground truth SKU mismatch for {key} row {index}")
                if key == "grn":
                    for qty_field in ("ordered_qty", "received_qty", "accepted_qty", "rejected_qty"):
                        if got.get(qty_field) != src[qty_field]:
                            defect(txn_id, f"ground truth {qty_field} mismatch for grn row {index}")
                    amount = line_amount(src["accepted_qty"], src["unit_price"])
                else:
                    if got.get("quantity") != src["quantity"]:
                        defect(txn_id, f"ground truth quantity mismatch for {key} row {index}")
                    amount = line_amount(src["quantity"], src["unit_price"])
                if got.get("line_amount") != money_str(amount):
                    defect(txn_id, f"ground truth line_amount mismatch for {key} row {index}")
                if got.get("line_tax") != money_str(line_tax(amount, src["tax_rate"])):
                    defect(txn_id, f"ground truth line_tax mismatch for {key} row {index}")
                if got.get("unit_price") != src["unit_price"] or got.get("unit") != src["unit"]:
                    defect(txn_id, f"ground truth unit/price mismatch for {key} row {index}")
                if key == "invoice" and got.get("canonical_product_key") != src.get("product_key"):
                    defect(txn_id, f"ground truth canonical_product_key mismatch for invoice row {index}")

        # Line matches.
        expected_matches = _check_line_matches(txn_id, spec, present, gt, defect)

        # Findings.
        _check_findings(txn_id, spec, present, gt, recomputed, intentional_arithmetic, defect, intentional)

    # --- Unique document numbers and duplicate pair -------------------------
    numbers: dict[str, dict[str, str]] = {key: {} for key in DOC_KEYS}
    for txn_id, spec in specs.items():
        for key in DOC_KEYS:
            doc = spec["documents"].get(key, {})
            if not doc.get("present"):
                continue
            number = doc.get("number")
            if key == "invoice":
                # Duplicate copies intentionally share an invoice number with their original.
                if spec.get("duplicate_of"):
                    continue
            if number in numbers[key]:
                defect(txn_id, f"duplicate {key} number {number!r} also used by {numbers[key][number]}")
            else:
                numbers[key][number] = txn_id

    for txn_id, spec in specs.items():
        if spec.get("scenario") != "duplicate_invoice":
            continue
        variant = spec.get("scenario_variant")
        docs = spec["documents"]
        if variant == "original":
            if spec.get("duplicate_of") is not None:
                defect(txn_id, "duplicate original must not have duplicate_of")
            if not docs["invoice"].get("present"):
                defect(txn_id, "duplicate original must have an invoice")
        elif variant == "duplicate_copy":
            original_id = spec.get("duplicate_of")
            if original_id not in specs:
                defect(txn_id, f"duplicate_of references unknown transaction {original_id!r}")
                continue
            original = specs[original_id]
            if original.get("scenario") != "duplicate_invoice" or original.get("scenario_variant") != "original":
                defect(txn_id, f"duplicate_of {original_id} is not a duplicate_invoice original")
                continue
            o_inv, c_inv = original["documents"]["invoice"], docs["invoice"]
            for field in ("number", "date", "stated_totals"):
                if c_inv.get(field) != o_inv.get(field):
                    defect(txn_id, f"duplicate copy invoice {field} does not match {original_id}")
            if original["supplier"] != spec["supplier"]:
                defect(txn_id, f"duplicate copy supplier does not match {original_id}")
            if original_id >= txn_id:
                defect(txn_id, "duplicate copy must refer to an earlier stored transaction")

    # --- PDF existence and text checks --------------------------------------
    expected_pdf_names = set()
    pdfs_checked = 0
    actual_pdfs = sorted(out_dir.glob("txn_*.pdf"))
    actual_pdf_names = {path.name for path in actual_pdfs}
    for txn_id, names in pdf_expected.items():
        expected_pdf_names.update(names)
        spec = specs[txn_id]
        gt_path = gt_dir / f"{txn_id.lower().replace('-', '_')}.json"
        gt = json.loads(gt_path.read_text(encoding="utf-8")) if gt_path.exists() else {}
        for name in names:
            path = out_dir / name
            if not path.exists():
                defect(txn_id, f"expected PDF is missing: {name}")
                continue
            pdfs_checked += 1
            doc_key = name.rsplit("_", 1)[1].replace(".pdf", "")
            doc = spec["documents"][doc_key]
            try:
                pdf = pymupdf.open(str(path))
            except Exception as exc:
                defect(txn_id, f"PDF cannot be opened: {name}: {exc}")
                continue
            try:
                if pdf.page_count != 1:
                    defect(txn_id, f"{name} has {pdf.page_count} pages, expected 1")
                text = _norm(pdf[0].get_text())
            finally:
                pdf.close()
            if len(text) < 200:
                defect(txn_id, f"{name} has too little selectable text ({len(text)} characters)")
            for required in ("SAMPLE", "DEMO DATA"):
                if required not in text:
                    defect(txn_id, f"{name} does not show required mark {required!r}")
            for label, value in (
                ("document number", doc["number"]),
                ("supplier name", spec["supplier"]["name"]),
                ("buyer name", spec["buyer"]["name"]),
            ):
                if value not in text:
                    defect(txn_id, f"{name} PDF text does not contain the {label} {value!r}")
            if "stated_totals" in doc:
                for label, value in (
                    ("stated total", doc["stated_totals"]["total"]),
                    ("taxable subtotal", doc["correct_totals"]["subtotal"]),
                ):
                    if format_inr(value) not in text:
                        defect(txn_id, f"{name} PDF text does not contain the {label} {format_inr(value)!r}")
            for line in doc.get("lines", []):
                if line.get("description") and line["description"] not in text:
                    defect(txn_id, f"{name} PDF text does not contain line description {line['description']!r}")
                if line.get("sku") and line["sku"] not in text:
                    defect(txn_id, f"{name} PDF text does not contain line SKU {line['sku']!r}")
    for extra in sorted(actual_pdf_names - expected_pdf_names):
        defects.append(f"DATASET: unexpected PDF file in samples/demo_clean: {extra}")
    for missing in sorted(expected_pdf_names - actual_pdf_names):
        if not any(missing in message for message in defects):
            defects.append(f"DATASET: expected PDF file is missing: {missing}")

    # --- Distribution file ---------------------------------------------------
    if distribution is not None:
        if distribution.get("total_sets") != len(specs):
            defects.append("distribution.json total_sets does not match the number of specs")
        if distribution.get("scenario_counts") != scenario_counts:
            defects.append("distribution.json scenario_counts do not match the specs")
        if distribution.get("pdf_count") != len(actual_pdfs):
            defects.append(f"distribution.json pdf_count is {distribution.get('pdf_count')}, found {len(actual_pdfs)} PDFs")
        train_count = sum(1 for spec in specs.values() if spec.get("dataset_split") == "train")
        test_count = sum(1 for spec in specs.values() if spec.get("dataset_split") == "test")
        if distribution.get("split_counts") != {"train": train_count, "test": test_count}:
            defects.append("distribution.json split_counts do not match the specs")
        held_out = sorted(txn_id for txn_id, spec in specs.items() if spec.get("dataset_split") == "test")
        if sorted(distribution.get("held_out_transaction_ids", [])) != held_out:
            defects.append("distribution.json held_out_transaction_ids do not match the specs")

    # --- Summary -------------------------------------------------------------
    missing_scenarios = [name for name in SCENARIO_DESCRIPTIONS if name not in scenario_counts]
    if missing_scenarios:
        defects.append(f"DATASET: required scenarios missing from plan: {', '.join(missing_scenarios)}")

    summary = {
        "specs_checked": len(specs),
        "pdfs_checked": pdfs_checked,
        "ground_truth_checked": len(list(gt_dir.glob("txn_*.json"))),
        "scenario_counts": scenario_counts,
        "intentional_faults_verified": len(intentional_arithmetic),
        "intentional_arithmetic_transactions": sorted(intentional_arithmetic),
        "defects": defects,
        "intentional_notes": intentional,
    }
    return summary


def _check_line_matches(txn_id, spec, present, gt, defect) -> list:
    scenario = spec["scenario"]
    variant = spec.get("scenario_variant")
    docs = spec["documents"]
    matches = gt.get("expected_line_matches", [])

    if not present["grn"] or not present["invoice"]:
        if matches != []:
            defect(txn_id, "expected_line_matches must be empty when GRN or invoice is missing")
        return matches

    po_lines = docs["po"]["lines"]
    grn_lines = docs["grn"]["lines"]
    inv_lines = docs["invoice"]["lines"]
    po_row = {line["sku"]: i for i, line in enumerate(po_lines)}
    grn_row = {line["sku"]: i for i, line in enumerate(grn_lines)}
    inv_by_key = {}
    extra_rows = []
    for i, line in enumerate(inv_lines):
        key = line.get("product_key")
        if key is None:
            extra_rows.append(i)
        else:
            inv_by_key[key] = (i, line)

    canonical_matches = [m for m in matches if m.get("product_key") is not None]
    extra_matches = [m for m in matches if m.get("product_key") is None]
    if len(canonical_matches) != len(po_lines):
        defect(txn_id, "expected_line_matches must contain one entry per PO line")
    if len(extra_matches) != len(extra_rows):
        defect(txn_id, "expected_line_matches extra-line entries do not match invoice extra lines")

    for match in canonical_matches:
        key = match["product_key"]
        if key not in po_row or key not in grn_row:
            defect(txn_id, f"expected_line_matches references unknown product {key!r}")
            continue
        if match.get("po_row") != po_row[key] or match.get("grn_row") != grn_row[key]:
            defect(txn_id, f"expected_line_matches row indices are wrong for {key}")
        if key in inv_by_key:
            inv_index, inv_line = inv_by_key[key]
            if match.get("invoice_row") != inv_index:
                defect(txn_id, f"expected_line_matches invoice_row is wrong for {key}")
            want_method = "fuzzy" if inv_line.get("sku") is None else "sku"
            if match.get("expected_method") != want_method:
                defect(txn_id, f"expected_method for {key} is {match.get('expected_method')!r}, expected {want_method!r}")
            if match.get("expected_status") != "auto":
                defect(txn_id, f"expected_status for matched {key} should be 'auto'")
        else:
            if match.get("invoice_row") is not None or match.get("expected_status") != "unmatched":
                defect(txn_id, f"missing invoice line for {key} is not marked unmatched")
            if search_missing_line_fault(spec, key) is None and scenario != "missing_document":
                defect(txn_id, f"{key} is missing from the invoice without a declared missing-line fault")

    for match in extra_matches:
        row = match.get("invoice_row")
        if row not in extra_rows:
            defect(txn_id, "extra invoice line match has wrong invoice_row")
        if match.get("expected_status") != "unmatched" or match.get("po_row") is not None or match.get("grn_row") is not None:
            defect(txn_id, "extra invoice line match must have only invoice_row and status unmatched")

    if scenario == "row_order_different":
        if [line["sku"] for line in grn_lines] != [line["sku"] for line in reversed(po_lines)]:
            defect(txn_id, "row_order_different: GRN rows are not reversed compared with PO")
        canonical_inv_keys = [line.get("product_key") for line in inv_lines]
        if canonical_inv_keys != [line["sku"] for line in reversed(po_lines)]:
            defect(txn_id, "row_order_different: invoice rows are not reversed compared with PO")
    if scenario == "description_variation":
        desc_lines = [line for line in inv_lines if line.get("sku") is None]
        if len(desc_lines) != 1:
            defect(txn_id, "description_variation: expected exactly one invoice line without a SKU")
    return matches


def search_missing_line_fault(spec, key):
    for fault in spec.get("injected_faults", []):
        if fault.get("type") == "missing_invoice_line" and fault.get("product_key") == key:
            return fault
    return None


def _find_finding(gt: dict, rule_id: str):
    return [f for f in gt.get("expected_findings", []) if f.get("rule_id") == rule_id]


def _check_findings(txn_id, spec, present, gt, recomputed, intentional_arithmetic, defect, intentional) -> None:
    scenario = spec["scenario"]
    variant = spec.get("scenario_variant")
    docs = spec["documents"]
    findings = gt.get("expected_findings", [])
    rules = sorted(f.get("rule_id") for f in findings)

    def one(rule_id: str):
        found = _find_finding(gt, rule_id)
        if len(found) != 1:
            defect(txn_id, f"expected exactly one {rule_id} finding, found {len(found)}")
            return None
        return found[0]

    def expect_no_findings():
        if findings:
            defect(txn_id, f"expected no findings, found {rules}")

    if scenario in ("clean_match", "description_variation", "row_order_different"):
        expect_no_findings()
        return

    if scenario == "duplicate_invoice":
        if variant == "original":
            expect_no_findings()
            return
        finding = one("potential_duplicate_invoice")
        if rules != ["potential_duplicate_invoice"]:
            defect(txn_id, f"unexpected rules for duplicate copy: {rules}")
        if finding:
            cv = finding.get("compared_values", {})
            if cv.get("duplicate_of_transaction") != spec.get("duplicate_of"):
                defect(txn_id, "duplicate finding references wrong original transaction")
            if finding.get("potentially_affected_amount") is not None:
                defect(txn_id, "duplicate alert must not carry a potentially affected amount")
            inv = docs["invoice"]
            if cv.get("invoice_number") != inv["number"] or cv.get("stated_total") != inv["stated_totals"]["total"]:
                defect(txn_id, "duplicate finding compared values do not match the invoice")
        return

    if scenario == "missing_document":
        finding = one("missing_document")
        if rules != ["missing_document"]:
            defect(txn_id, f"missing document must be the only finding, found {rules}")
        if finding:
            missing_key = variant.replace("missing_", "")
            cv = finding.get("compared_values", {})
            if cv.get("missing_document_type") != missing_key:
                defect(txn_id, "missing_document finding has wrong missing type")
            want_present = [key for key in DOC_KEYS if present[key]]
            if cv.get("present_document_types") != want_present:
                defect(txn_id, "missing_document finding present types are wrong")
            if finding.get("potentially_affected_amount") is not None:
                defect(txn_id, "missing document finding must not carry an amount")
        return

    if scenario == "incompatible_units":
        finding = one("incompatible_units")
        if rules != ["incompatible_units"]:
            defect(txn_id, f"unexpected rules for incompatible units: {rules}")
        if finding:
            refs = finding.get("line_refs", {})
            key = refs.get("product_key")
            po_lines = {line["sku"]: line for line in docs["po"]["lines"]}
            inv_lines = {line.get("product_key"): line for line in docs["invoice"]["lines"] if line.get("product_key")}
            if key not in po_lines or key not in inv_lines:
                defect(txn_id, "incompatible_units finding references unknown line")
            elif po_lines[key]["unit"] == inv_lines[key]["unit"]:
                defect(txn_id, "incompatible_units finding exists but units are equal")
            if finding.get("potentially_affected_amount") is not None:
                defect(txn_id, "incompatible_units finding must not carry an amount")
        return

    if scenario == "arithmetic_total_error":
        finding = one("invoice_total_arithmetic_error")
        if rules != ["invoice_total_arithmetic_error"]:
            defect(txn_id, f"unexpected rules for arithmetic error: {rules}")
        inv = docs["invoice"]
        fault = inv.get("totals_fault") or {}
        if finding and fault:
            cv = finding.get("compared_values", {})
            if cv.get("stated_total") != fault.get("stated_value") or cv.get("correct_total") != fault.get("correct_value"):
                defect(txn_id, "arithmetic finding compared values do not match the declared fault")
            if finding.get("potentially_affected_amount") != fault.get("difference"):
                defect(txn_id, "arithmetic finding affected amount does not equal the stated/correct difference")
            if "invoice" in recomputed and cv.get("correct_total") != recomputed["invoice"]["total"]:
                defect(txn_id, "arithmetic finding correct_total does not equal the recomputed invoice total")
            if txn_id in intentional_arithmetic:
                intentional.append(
                    f"{txn_id}: intentional invoice total error (stated {fault['stated_value']} vs correct {fault['correct_value']}, difference {fault['difference']})"
                )
        return

    if scenario == "missing_line_item":
        faults = [f for f in spec.get("injected_faults", []) if f.get("type") == "missing_invoice_line"]
        found = _find_finding(gt, "missing_invoice_line")
        if len(found) != len(faults) or len(found) != 1:
            defect(txn_id, "expected exactly one missing_invoice_line finding")
            return
        key = faults[0]["product_key"]
        po_line = next(line for line in docs["po"]["lines"] if line["sku"] == key)
        grn_line = next(line for line in docs["grn"]["lines"] if line["sku"] == key)
        inv_keys = {line.get("product_key") for line in docs["invoice"]["lines"]}
        if key in inv_keys:
            defect(txn_id, "missing-line fault product is still present on the invoice")
        finding = found[0]
        if finding.get("line_refs", {}).get("product_key") != key or finding.get("line_refs", {}).get("invoice_row") is not None:
            defect(txn_id, "missing_invoice_line finding line refs are wrong")
        cv = finding.get("compared_values", {})
        if cv.get("accepted_qty") != grn_line["accepted_qty"] or cv.get("ordered_qty") != po_line["quantity"]:
            defect(txn_id, "missing_invoice_line finding compared quantities are wrong")
        if finding.get("potentially_affected_amount") is not None:
            defect(txn_id, "missing_invoice_line finding must not carry an amount")
        return

    if scenario == "extra_invoice_line":
        extras = [line for line in docs["invoice"]["lines"] if line.get("product_key") is None]
        found = _find_finding(gt, "extra_invoice_line")
        if len(extras) != 1 or len(found) != 1:
            defect(txn_id, "expected exactly one extra_invoice_line finding and one extra line")
            return
        extra = extras[0]
        amount = line_amount(extra["quantity"], extra["unit_price"])
        finding = found[0]
        if finding.get("potentially_affected_amount") != money_str(amount):
            defect(txn_id, "extra_invoice_line affected amount does not equal the line taxable amount")
        if finding.get("compared_values", {}).get("line_amount") != money_str(amount):
            defect(txn_id, "extra_invoice_line compared line_amount is wrong")
        if finding.get("line_refs", {}).get("po_row") is not None or finding.get("line_refs", {}).get("grn_row") is not None:
            defect(txn_id, "extra_invoice_line must not reference PO or GRN rows")
        return

    # Quantity over received / ordered and unit price mismatch.
    fault = spec["injected_faults"][0]
    key = fault["product_key"]
    po_line = next(line for line in docs["po"]["lines"] if line["sku"] == key)
    grn_line = next(line for line in docs["grn"]["lines"] if line["sku"] == key)
    inv_line = next(line for line in docs["invoice"]["lines"] if line.get("product_key") == key)
    price = Decimal(po_line["unit_price"])

    if scenario == "quantity_over_received":
        finding = one("quantity_exceeds_received")
        if rules != ["quantity_exceeds_received"]:
            defect(txn_id, f"unexpected rules for quantity_over_received: {rules}")
        if finding:
            diff = int(inv_line["quantity"]) - int(grn_line["accepted_qty"])
            if diff <= 0:
                defect(txn_id, "quantity_over_received fault does not make invoice quantity exceed accepted receipt")
            if int(inv_line["quantity"]) > int(po_line["quantity"]):
                defect(txn_id, "quantity_over_received should not also exceed the ordered quantity")
            cv = finding.get("compared_values", {})
            if cv.get("difference") != str(diff):
                defect(txn_id, "quantity_exceeds_received difference is wrong")
            if finding.get("potentially_affected_amount") != money_str(Decimal(diff) * price):
                defect(txn_id, "quantity_exceeds_received affected amount is wrong")
        return

    if scenario == "quantity_over_ordered":
        finding = one("quantity_exceeds_ordered")
        if rules != ["quantity_exceeds_ordered"]:
            defect(txn_id, f"unexpected rules for quantity_over_ordered: {rules}")
        if finding:
            diff = int(inv_line["quantity"]) - int(po_line["quantity"])
            if diff <= 0:
                defect(txn_id, "quantity_over_ordered fault does not make invoice quantity exceed the order")
            if int(inv_line["quantity"]) != int(grn_line["accepted_qty"]):
                defect(txn_id, "quantity_over_ordered should not also exceed the accepted receipt")
            cv = finding.get("compared_values", {})
            if cv.get("difference") != str(diff):
                defect(txn_id, "quantity_exceeds_ordered difference is wrong")
            if finding.get("potentially_affected_amount") != money_str(Decimal(diff) * price):
                defect(txn_id, "quantity_exceeds_ordered affected amount is wrong")
        return

    if scenario == "unit_price_mismatch":
        finding = one("unit_price_mismatch")
        if rules != ["unit_price_mismatch"]:
            defect(txn_id, f"unexpected rules for unit_price_mismatch: {rules}")
        if finding:
            diff = Decimal(inv_line["unit_price"]) - price
            if diff <= 0:
                defect(txn_id, "unit_price_mismatch fault does not raise the invoice price")
            if finding.get("potentially_affected_amount") != money_str(diff * Decimal(inv_line["quantity"])):
                defect(txn_id, "unit_price_mismatch affected amount is wrong")
            cv = finding.get("compared_values", {})
            if cv.get("po_unit_price") != po_line["unit_price"] or cv.get("invoice_unit_price") != inv_line["unit_price"]:
                defect(txn_id, "unit_price_mismatch compared prices are wrong")
        return

    defect(txn_id, f"checker has no finding rules for scenario {scenario!r}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check LedgerLens synthetic sample consistency.")
    parser.add_argument("--root", default=None, help="Project root (defaults to the folder above tools/).")
    args = parser.parse_args(argv)
    result = check_all(root=args.root)
    print("LedgerLens sample consistency check")
    print(f"Specs checked: {result['specs_checked']}")
    print(f"PDFs checked: {result['pdfs_checked']}")
    print(f"Ground-truth files checked: {result['ground_truth_checked']}")
    print("Scenario distribution:")
    for scenario, count in sorted(result["scenario_counts"].items()):
        print(f"  {scenario}: {count}")
    print(f"Intentional arithmetic faults verified: {result['intentional_faults_verified']}")
    for note in result["intentional_notes"]:
        print(f"  INTENTIONAL: {note}")
    if result["defects"]:
        print(f"DEFECTS FOUND: {len(result['defects'])}")
        for message in result["defects"]:
            print(f"  DEFECT: {message}")
        return 1
    print("RESULT: no defects found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
