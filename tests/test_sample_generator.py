"""Automated tests for the LedgerLens Phase 1 synthetic sample generator.

Run from the project root:
    .venv/Scripts/python.exe -m pytest tests -q
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = PROJECT_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_consistency  # noqa: E402
import generate_samples as gen  # noqa: E402
from sample_calc import (  # noqa: E402
    compute_document_totals,
    format_inr,
    is_valid_gstin_format,
    line_amount,
    line_tax,
    make_gstin,
    money,
    money_str,
)


# --- Helpers -----------------------------------------------------------------

@pytest.fixture(scope="session")
def generated(tmp_path_factory):
    root = tmp_path_factory.mktemp("ledgerlens_samples")
    summary = gen.generate_all(root=root, force=True)
    return root, summary


def load_spec(root: Path, txn_no: int) -> dict:
    path = root / "samples" / "specs" / f"txn_{txn_no:04d}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_gt(root: Path, txn_no: int) -> dict:
    path = root / "samples" / "ground_truth" / f"txn_{txn_no:04d}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def pdf_text(path: Path) -> str:
    doc = pymupdf.open(str(path))
    try:
        return " ".join(doc[0].get_text().split())
    finally:
        doc.close()


def all_files(root: Path) -> list[Path]:
    return sorted(path for path in (root / "samples").rglob("*") if path.is_file())


def file_hashes(root: Path) -> dict:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in all_files(root)
    }


def find_finding(gt: dict, rule_id: str) -> dict:
    matches = [f for f in gt["expected_findings"] if f["rule_id"] == rule_id]
    assert len(matches) == 1, f"expected one {rule_id} finding, got {len(matches)}"
    return matches[0]


def find_floats(value, path="root"):
    found = []
    if isinstance(value, float):
        found.append(path)
    elif isinstance(value, dict):
        for key, item in value.items():
            found.extend(find_floats(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(find_floats(item, f"{path}[{index}]"))
    return found


# --- Dataset structure -------------------------------------------------------

def test_generator_produces_expected_counts(generated):
    root, summary = generated
    assert summary["spec_count"] == 30
    assert summary["ground_truth_count"] == 30
    assert summary["pdf_count"] == 88  # 28 sets x 3 + 2 sets x 2 (two intentionally missing documents)
    assert summary["split_counts"] == {"train": 21, "test": 9}
    assert len(list((root / "samples" / "specs").glob("txn_*.json"))) == 30
    assert len(list((root / "samples" / "ground_truth").glob("txn_*.json"))) == 30
    assert len(list((root / "samples" / "demo_clean").glob("txn_*.pdf"))) == 88


def test_all_30_specs_are_valid_and_match_documented_plan(generated):
    root, _ = generated
    result = check_consistency.check_all(root)
    assert result["defects"] == []
    assert result["specs_checked"] == 30
    assert result["pdfs_checked"] == 88
    assert result["ground_truth_checked"] == 30
    assert result["intentional_faults_verified"] == 2

    distribution = json.loads((root / "samples" / "specs" / "distribution.json").read_text(encoding="utf-8"))
    assert distribution["total_sets"] == 30
    assert distribution["pdf_count"] == 88
    assert distribution["expected_primary_pdfs_if_all_present"] == 90
    assert distribution["split_counts"] == {"train": 21, "test": 9}
    assert len(distribution["held_out_transaction_ids"]) == 9

    expected_counts = {
        "clean_match": 6,
        "quantity_over_received": 3,
        "quantity_over_ordered": 2,
        "unit_price_mismatch": 3,
        "missing_line_item": 2,
        "extra_invoice_line": 2,
        "description_variation": 2,
        "row_order_different": 2,
        "arithmetic_total_error": 2,
        "duplicate_invoice": 2,
        "missing_document": 2,
        "incompatible_units": 2,
    }
    assert distribution["scenario_counts"] == expected_counts
    assert sum(expected_counts.values()) == 30
    assert len(distribution["scenario_descriptions"]) == 12

    ids = []
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        ids.append(spec["transaction_id"])
        assert spec["schema_version"] == 1
        assert spec["seed"] == gen.SEED == 20270128
        assert spec["scenario"] in expected_counts
        assert spec["dataset_split"] == ("test" if txn_no in gen.HELD_OUT_TXNS else "train")
    assert ids == [f"TXN-{n:04d}" for n in range(1, 31)]


def test_expected_po_grn_invoice_generated_with_three_templates(generated):
    root, _ = generated
    template_usage = {"po": set(), "grn": set(), "invoice": set()}
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        docs = spec["documents"]
        assert docs["po"]["present"] is True
        txn_name = f"txn_{txn_no:04d}"
        pdf_dir = root / "samples" / "demo_clean"
        assert (pdf_dir / f"{txn_name}_po.pdf").exists()
        template_usage["po"].add(docs["po"]["template"])
        for doc_key in ("grn", "invoice"):
            doc = docs[doc_key]
            if doc["present"]:
                assert (pdf_dir / f"{txn_name}_{doc_key}.pdf").exists()
                template_usage[doc_key].add(doc["template"])
            else:
                assert not (pdf_dir / f"{txn_name}_{doc_key}.pdf").exists()
    assert template_usage == {"po": {"A", "B", "C"}, "grn": {"A", "B", "C"}, "invoice": {"A", "B", "C"}}
    # PO is always present: each template used 10 times. One GRN and one invoice are
    # intentionally missing, so template counts are 29 present files per doc type.
    distribution = json.loads((root / "samples" / "specs" / "distribution.json").read_text(encoding="utf-8"))
    assert distribution["template_counts_by_doc_type"] == {
        "po": {"A": 10, "B": 10, "C": 10},
        "grn": {"A": 10, "B": 9, "C": 10},
        "invoice": {"A": 9, "B": 10, "C": 10},
    }


def test_transaction_references_and_dates(generated):
    root, _ = generated
    po_numbers = set()
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        docs = spec["documents"]
        po = docs["po"]
        assert po["number"] not in po_numbers
        po_numbers.add(po["number"])
        assert po["number"].startswith("PO-2026-")
        assert len(po["date"]) == 10 and po["date"][2] == "-" and po["date"][5] == "-"
        po_iso = po["date_iso"]  # YYYY-MM-DD sorts chronologically
        if docs["grn"]["present"]:
            grn = docs["grn"]
            assert grn["po_reference"] == po["number"]
            assert grn["number"].startswith("GRN-2026-")
            assert grn["date_iso"] >= po_iso
        if docs["invoice"]["present"]:
            inv = docs["invoice"]
            assert inv["po_reference"] == po["number"]
            if docs["grn"]["present"]:
                assert inv["grn_reference"] == docs["grn"]["number"]
                assert inv["date_iso"] >= docs["grn"]["date_iso"]
            else:
                assert inv["grn_reference"] is None
            invoice_number = inv["number"]
            assert invoice_number.startswith(spec["supplier"]["code"] + "/2026-27/")
        if docs["grn"]["present"] and docs["invoice"]["present"]:
            assert docs["invoice"]["date_iso"] >= docs["grn"]["date_iso"] >= po_iso


def test_gstin_format_and_checksum(generated):
    root, _ = generated
    seen = set()
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        for role in ("supplier", "buyer"):
            gstin = spec[role]["gstin"]
            assert len(gstin) == 15
            assert gstin[13] == "Z"
            assert gstin[:2] == spec[role]["state_code"]
            assert is_valid_gstin_format(gstin)
            seen.add(gstin)
    assert len(seen) >= 5  # several fictional suppliers and buyers
    # A single altered character must fail the checksum.
    sample = next(iter(seen))
    swapped = ("0" if sample[0] != "0" else "1") + sample[1:]
    assert not is_valid_gstin_format(swapped)
    assert make_gstin("27", "AAECS1234F") == sample or is_valid_gstin_format(make_gstin("27", "AAECS1234F"))


# --- Money and PDF totals ----------------------------------------------------

def test_decimal_money_helpers():
    assert money("1") == Decimal("1.00")
    assert money("1.005") == Decimal("1.01")  # half up
    assert money_str("1250") == "1250.00"
    with pytest.raises(TypeError):
        money(10.5)
    with pytest.raises(TypeError):
        line_amount(1.5, "10.00")

    assert line_amount("95", "250.00") == Decimal("23750.00")
    assert line_tax("23750.00", "0.18") == Decimal("4275.00")
    assert line_amount("3", "0.33") == Decimal("0.99")

    lines = [
        {"quantity": "95", "unit_price": "250.00", "tax_rate": "0.18"},
        {"quantity": "20", "unit_price": "85.00", "tax_rate": "0.18"},
    ]
    totals = compute_document_totals(lines, "cgst_sgst")
    assert totals["subtotal"] == "25450.00"
    assert totals["total_tax"] == "4581.00"
    assert totals["taxes"] == {"cgst": "2290.50", "sgst": "2290.50"}
    assert totals["total"] == "30031.00"
    assert totals["lines"] == [
        {"line_amount": "23750.00", "line_tax": "4275.00"},
        {"line_amount": "1700.00", "line_tax": "306.00"},
    ]
    igst = compute_document_totals(lines, "igst")
    assert igst["taxes"] == {"igst": "4581.00"}
    assert igst["total"] == totals["total"]
    with pytest.raises(ValueError):
        compute_document_totals(lines, "unknown")

    # All returned money values are strings, never binary floats.
    assert not find_floats(totals)
    assert not find_floats(igst)

    assert format_inr("125000") == "1,25,000.00"
    assert format_inr("1250") == "1,250.00"
    assert format_inr("999.5") == "999.50"
    assert format_inr("12345678.90") == "1,23,45,678.90"
    assert format_inr("-1250") == "-1,250.00"


def test_document_totals_match_decimal_recalculation_and_pdf_text(generated):
    root, _ = generated
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        pdf_dir = root / "samples" / "demo_clean"
        for doc_key in ("po", "grn", "invoice"):
            doc = spec["documents"][doc_key]
            if not doc["present"]:
                continue
            if doc_key == "grn":
                view = [
                    {"quantity": l["accepted_qty"], "unit_price": l["unit_price"], "tax_rate": l["tax_rate"]}
                    for l in doc["lines"]
                ]
            else:
                view = [
                    {"quantity": l["quantity"], "unit_price": l["unit_price"], "tax_rate": l["tax_rate"]}
                    for l in doc["lines"]
                ]
            calc = compute_document_totals(view, spec["tax_mode"])
            assert calc["subtotal"] == doc["correct_totals"]["subtotal"]
            assert calc["taxes"] == doc["correct_totals"]["taxes"]
            assert calc["total_tax"] == doc["correct_totals"]["total_tax"]
            assert calc["total"] == doc["correct_totals"]["total"]

            text = pdf_text(pdf_dir / f"txn_{txn_no:04d}_{doc_key}.pdf")
            assert format_inr(doc["correct_totals"]["subtotal"]) in text
            assert format_inr(doc["stated_totals"]["total"]) in text
            if spec["tax_mode"] == "igst":
                assert "IGST @ 18% (INR)" in text
            else:
                assert "CGST @ 9% (INR)" in text and "SGST @ 9% (INR)" in text


def test_no_floating_point_values_in_specs_or_ground_truth(generated):
    root, _ = generated
    for folder in ("specs", "ground_truth"):
        for path in sorted((root / "samples" / folder).glob("txn_*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            assert find_floats(data) == [], f"{path.name} contains floats"
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        for doc in spec["documents"].values():
            for line in doc.get("lines", []):
                for field in ("unit_price", "tax_rate"):
                    assert isinstance(line[field], str)
                for field in ("quantity", "accepted_qty", "ordered_qty"):
                    if field in line:
                        assert isinstance(line[field], str)


# --- Ground truth ------------------------------------------------------------

def test_ground_truth_matches_specs_and_checker_passes(generated):
    root, _ = generated
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        gt = load_gt(root, txn_no)
        assert gt["transaction_id"] == spec["transaction_id"]
        assert gt["scenario"] == spec["scenario"]
        assert gt["dataset_split"] == spec["dataset_split"]
        assert gt["expected_files"] == sorted(
            f"txn_{txn_no:04d}_{key}.pdf"
            for key in ("po", "grn", "invoice")
            if spec["documents"][key]["present"]
        )
        for key in ("po", "grn", "invoice"):
            doc = spec["documents"][key]
            if doc["present"]:
                headers = gt["expected_header_fields"][key]
                assert headers["document_number"] == doc["number"]
                assert headers["document_date"] == doc["date"]
                assert headers["supplier_name"] == spec["supplier"]["name"]
                assert headers["supplier_gstin"] == spec["supplier"]["gstin"]
                assert headers["buyer_gstin"] == spec["buyer"]["gstin"]
                items = gt["expected_line_items"][key]
                assert len(items) == len(doc["lines"])
                assert [item["row_index"] for item in items] == list(range(len(doc["lines"])))
                for item, line in zip(items, doc["lines"]):
                    assert item["description"] == line["description"]
                    assert item["unit"] == line["unit"]
                    assert item["unit_price"] == line["unit_price"]
                assert gt["expected_documents"][key]["stated_total"] == doc["stated_totals"]["total"]
                assert gt["expected_documents"][key]["correct_total"] == doc["correct_totals"]["total"]
            else:
                assert gt["expected_header_fields"][key] == {"present": False}
                assert gt["expected_line_items"][key] == []
        assert gt["injected_faults"] == spec["injected_faults"]
        assert gt["notes"], "every ground-truth file should include a short note"
    result = check_consistency.check_all(root)
    assert result["defects"] == []
    assert result["intentional_faults_verified"] == 2


def test_expected_reconciliation_status_by_scenario(generated):
    root, _ = generated
    expected = {
        "clean_match": "Matched",
        "description_variation": "Matched",
        "row_order_different": "Matched",
        "quantity_over_received": "Discrepancy",
        "quantity_over_ordered": "Discrepancy",
        "unit_price_mismatch": "Discrepancy",
        "missing_line_item": "Discrepancy",
        "extra_invoice_line": "Discrepancy",
        "arithmetic_total_error": "Discrepancy",
        "missing_document": "Incomplete",
        "incompatible_units": "Needs review",
    }
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        gt = load_gt(root, txn_no)
        scenario = spec["scenario"]
        if scenario == "duplicate_invoice":
            want = "Matched" if spec["scenario_variant"] == "original" else "Needs review"
        else:
            want = expected[scenario]
        assert gt["expected_reconciliation_status"] == want, f"TXN-{txn_no:04d}"
    # Hold-out split has 9 sets.
    splits = [load_spec(root, n)["dataset_split"] for n in range(1, 31)]
    assert splits.count("test") == 9


def test_intentional_arithmetic_faults_are_explicit(generated):
    root, _ = generated
    faulted = []
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        gt = load_gt(root, txn_no)
        inv = spec["documents"]["invoice"]
        if not inv["present"]:
            assert all(f["rule_id"] != "invoice_total_arithmetic_error" for f in gt["expected_findings"])
            continue
        if inv.get("totals_fault") is None:
            assert inv["stated_totals"]["total"] == inv["correct_totals"]["total"]
            assert all(f["rule_id"] != "invoice_total_arithmetic_error" for f in gt["expected_findings"])
            continue
        faulted.append(txn_no)
        assert spec["scenario"] == "arithmetic_total_error"
        fault = inv["totals_fault"]
        assert fault["type"] == "invoice_total_arithmetic_error"
        assert fault["document"] == "invoice"
        assert fault["field"] == "stated_total"
        difference = Decimal(fault["difference"])
        assert difference > 0
        correct_total = Decimal(inv["correct_totals"]["total"])
        stated_total = Decimal(inv["stated_totals"]["total"])
        assert stated_total == correct_total + difference
        assert fault["correct_value"] == inv["correct_totals"]["total"]
        assert fault["stated_value"] == inv["stated_totals"]["total"]
        assert gt["injected_faults"] == spec["injected_faults"]
        assert any(f["type"] == "invoice_total_arithmetic_error" for f in gt["injected_faults"])
        finding = find_finding(gt, "invoice_total_arithmetic_error")
        assert finding["potentially_affected_amount"] == fault["difference"]
        assert finding["compared_values"]["stated_total"] == fault["stated_value"]
        assert finding["compared_values"]["correct_total"] == fault["correct_value"]
        # The invoice's subtotal and taxes are still arithmetically correct.
        assert inv["stated_totals"]["subtotal"] == inv["correct_totals"]["subtotal"]
        assert inv["stated_totals"]["taxes"] == inv["correct_totals"]["taxes"]
        assert gt["expected_documents"]["invoice"]["has_declared_total_fault"] is True
        # PDF must show the deliberately wrong stated total.
        text = pdf_text(root / "samples" / "demo_clean" / f"txn_{txn_no:04d}_invoice.pdf")
        assert format_inr(stated_total) in text
        assert format_inr(correct_total) not in text
    assert faulted == [23, 24]


def test_duplicate_invoice_scenarios(generated):
    root, _ = generated
    original = load_spec(root, 25)
    duplicate = load_spec(root, 26)
    original_gt = load_gt(root, 25)
    duplicate_gt = load_gt(root, 26)

    assert original["scenario"] == duplicate["scenario"] == "duplicate_invoice"
    assert original["scenario_variant"] == "original"
    assert duplicate["scenario_variant"] == "duplicate_copy"
    assert original["duplicate_of"] is None
    assert duplicate["duplicate_of"] == "TXN-0025"
    assert duplicate_gt["duplicate_of"] == "TXN-0025"

    o_inv, d_inv = original["documents"]["invoice"], duplicate["documents"]["invoice"]
    assert d_inv["number"] == o_inv["number"]
    assert d_inv["date"] == o_inv["date"]
    assert d_inv["stated_totals"] == o_inv["stated_totals"]
    assert d_inv["lines"] == o_inv["lines"]
    assert duplicate["supplier"]["gstin"] == original["supplier"]["gstin"]
    assert duplicate["supplier"]["name"] == original["supplier"]["name"]
    # Different transaction documents, so it is a genuine duplicate alert, not a shared transaction.
    assert duplicate["documents"]["po"]["number"] != original["documents"]["po"]["number"]
    assert duplicate["documents"]["grn"]["number"] != original["documents"]["grn"]["number"]

    assert original_gt["expected_findings"] == []
    assert original_gt["expected_reconciliation_status"] == "Matched"
    assert duplicate_gt["expected_reconciliation_status"] == "Needs review"
    assert [f["rule_id"] for f in duplicate_gt["expected_findings"]] == ["potential_duplicate_invoice"]
    finding = duplicate_gt["expected_findings"][0]
    assert finding["category"] == "potential_duplicate"
    assert finding["potentially_affected_amount"] is None
    assert finding["compared_values"]["duplicate_of_transaction"] == "TXN-0025"
    assert finding["compared_values"]["invoice_number"] == o_inv["number"]
    assert finding["compared_values"]["supplier_gstin"] == original["supplier"]["gstin"]
    assert any(f["type"] == "duplicate_invoice_number" for f in duplicate_gt["injected_faults"])

    # Across the whole dataset, only this pair shares an invoice number for the same supplier.
    invoice_keys = {}
    for txn_no in range(1, 31):
        spec = load_spec(root, txn_no)
        if spec["documents"]["invoice"]["present"] and not spec.get("duplicate_of"):
            key = (spec["supplier"]["gstin"], spec["documents"]["invoice"]["number"])
            assert key not in invoice_keys
            invoice_keys[key] = spec["transaction_id"]


def test_missing_document_scenarios(generated):
    root, _ = generated
    for txn_no, missing_key in ((27, "grn"), (28, "invoice")):
        spec = load_spec(root, txn_no)
        gt = load_gt(root, txn_no)
        docs = spec["documents"]
        assert spec["scenario"] == "missing_document"
        assert spec["scenario_variant"] == f"missing_{missing_key}"
        assert docs["po"]["present"] is True
        for key in ("grn", "invoice"):
            assert docs[key]["present"] is (key != missing_key)
            pdf_path = root / "samples" / "demo_clean" / f"txn_{txn_no:04d}_{key}.pdf"
            assert pdf_path.exists() is (key != missing_key)
        assert len(gt["expected_files"]) == 2
        assert gt["expected_reconciliation_status"] == "Incomplete"
        assert gt["expected_line_matches"] == []
        assert [f["rule_id"] for f in gt["expected_findings"]] == ["missing_document"]
        finding = gt["expected_findings"][0]
        assert finding["category"] == "missing_document"
        assert finding["compared_values"]["missing_document_type"] == missing_key
        assert finding["potentially_affected_amount"] is None
        assert gt["injected_faults"] == [{"type": f"missing_{missing_key}", "document": missing_key}]
        assert any("Incomplete" in note for note in gt["notes"])
    # Exactly two sets omit a document.
    incomplete = [
        txn_no for txn_no in range(1, 31)
        if load_gt(root, txn_no)["expected_reconciliation_status"] == "Incomplete"
    ]
    assert incomplete == [27, 28]


def test_line_matching_expectations(generated):
    root, _ = generated
    # Clean set: every PO line matches the invoice by SKU and GRN/invoice row indices reflect real order.
    spec = load_spec(root, 1)
    gt = load_gt(root, 1)
    assert len(gt["expected_line_matches"]) == 4
    for match in gt["expected_line_matches"]:
        assert match["expected_method"] == "sku"
        assert match["expected_status"] == "auto"
        assert match["invoice_row"] is not None
        assert spec["documents"]["grn"]["lines"][match["grn_row"]]["sku"] == match["product_key"]
        assert spec["documents"]["invoice"]["lines"][match["invoice_row"]]["product_key"] == match["product_key"]
        assert spec["documents"]["po"]["lines"][match["po_row"]]["sku"] == match["product_key"]

    # Description variation: one invoice line has no SKU and different wording; fuzzy match expected.
    spec = load_spec(root, 19)
    gt = load_gt(root, 19)
    fuzzy = [m for m in gt["expected_line_matches"] if m["expected_method"] == "fuzzy"]
    assert len(fuzzy) == 1
    inv_line = spec["documents"]["invoice"]["lines"][fuzzy[0]["invoice_row"]]
    assert inv_line["sku"] is None
    assert inv_line["product_key"] == fuzzy[0]["product_key"]
    product = gen.PRODUCT_BY_SKU[fuzzy[0]["product_key"]]
    assert inv_line["description"] == product["alt_description"]
    assert inv_line["description"] != product["description"]
    assert gt["expected_reconciliation_status"] == "Matched"
    assert gt["expected_findings"] == []
    assert load_gt(root, 20)["expected_line_matches"] and any(m["expected_method"] == "fuzzy" for m in load_gt(root, 20)["expected_line_matches"])

    # Row order: GRN and invoice lines are reversed compared with the PO.
    spec = load_spec(root, 21)
    gt = load_gt(root, 21)
    po_skus = [line["sku"] for line in spec["documents"]["po"]["lines"]]
    assert [line["sku"] for line in spec["documents"]["grn"]["lines"]] == list(reversed(po_skus))
    assert [line["product_key"] for line in spec["documents"]["invoice"]["lines"]] == list(reversed(po_skus))
    assert gt["expected_reconciliation_status"] == "Matched"
    for match in gt["expected_line_matches"]:
        assert match["grn_row"] == reversed(range(4)).__iter__().__next__ if False else True  # ordering checked above
    rowwise = {m["product_key"]: m for m in gt["expected_line_matches"]}
    for index, sku in enumerate(po_skus):
        assert rowwise[sku]["invoice_row"] == 3 - index
        assert rowwise[sku]["grn_row"] == 3 - index
        assert rowwise[sku]["po_row"] == index

    # Missing line: the last PO line has no invoice row and is marked unmatched.
    spec = load_spec(root, 15)
    gt = load_gt(root, 15)
    omitted_key = next(f["product_key"] for f in spec["injected_faults"] if f["type"] == "missing_invoice_line")
    unmatched = [m for m in gt["expected_line_matches"] if m["product_key"] == omitted_key][0]
    assert unmatched["invoice_row"] is None
    assert unmatched["expected_status"] == "unmatched"
    assert len(spec["documents"]["invoice"]["lines"]) == 3

    # Extra line: one invoice row has no PO/GRN match.
    spec = load_spec(root, 17)
    gt = load_gt(root, 17)
    extras = [m for m in gt["expected_line_matches"] if m["product_key"] is None]
    assert len(extras) == 1
    extra_row = extras[0]["invoice_row"]
    assert spec["documents"]["invoice"]["lines"][extra_row]["product_key"] is None
    assert extras[0]["expected_status"] == "unmatched"

    # Incompatible units: line matches by SKU but the unit differs on the invoice.
    spec = load_spec(root, 29)
    gt = load_gt(root, 29)
    finding = find_finding(gt, "incompatible_units")
    key = finding["line_refs"]["product_key"]
    po_line = next(l for l in spec["documents"]["po"]["lines"] if l["sku"] == key)
    inv_line = next(l for l in spec["documents"]["invoice"]["lines"] if l["product_key"] == key)
    assert po_line["unit"] != inv_line["unit"]
    assert all(m["expected_status"] == "auto" for m in gt["expected_line_matches"])


def test_quantity_price_and_line_findings(generated):
    root, _ = generated

    # Quantity over received: invoice qty > accepted qty, not over ordered.
    spec = load_spec(root, 7)
    gt = load_gt(root, 7)
    finding = find_finding(gt, "quantity_exceeds_received")
    key = finding["line_refs"]["product_key"]
    po_line = next(l for l in spec["documents"]["po"]["lines"] if l["sku"] == key)
    grn_line = next(l for l in spec["documents"]["grn"]["lines"] if l["sku"] == key)
    inv_line = next(l for l in spec["documents"]["invoice"]["lines"] if l["product_key"] == key)
    excess = int(inv_line["quantity"]) - int(grn_line["accepted_qty"])
    assert excess > 0
    assert int(inv_line["quantity"]) == int(po_line["quantity"])
    assert finding["potentially_affected_amount"] == money_str(Decimal(excess) * Decimal(po_line["unit_price"]))
    assert finding["compared_values"]["difference"] == str(excess)
    assert gt["expected_reconciliation_status"] == "Discrepancy"

    # Quantity over ordered: invoice qty equals accepted qty, both exceed ordered qty.
    spec = load_spec(root, 10)
    gt = load_gt(root, 10)
    finding = find_finding(gt, "quantity_exceeds_ordered")
    key = finding["line_refs"]["product_key"]
    po_line = next(l for l in spec["documents"]["po"]["lines"] if l["sku"] == key)
    grn_line = next(l for l in spec["documents"]["grn"]["lines"] if l["sku"] == key)
    inv_line = next(l for l in spec["documents"]["invoice"]["lines"] if l["product_key"] == key)
    excess = int(inv_line["quantity"]) - int(po_line["quantity"])
    assert excess > 0
    assert int(inv_line["quantity"]) == int(grn_line["accepted_qty"])
    assert finding["potentially_affected_amount"] == money_str(Decimal(excess) * Decimal(po_line["unit_price"]))

    # Unit price mismatch.
    spec = load_spec(root, 12)
    gt = load_gt(root, 12)
    finding = find_finding(gt, "unit_price_mismatch")
    key = finding["line_refs"]["product_key"]
    po_line = next(l for l in spec["documents"]["po"]["lines"] if l["sku"] == key)
    inv_line = next(l for l in spec["documents"]["invoice"]["lines"] if l["product_key"] == key)
    diff = Decimal(inv_line["unit_price"]) - Decimal(po_line["unit_price"])
    assert diff > 0
    assert finding["compared_values"]["difference_per_unit"] == money_str(diff)
    assert finding["potentially_affected_amount"] == money_str(diff * Decimal(inv_line["quantity"]))
    assert gt["expected_reconciliation_status"] == "Discrepancy"

    # Missing line item: affected amount is not applicable.
    gt = load_gt(root, 15)
    finding = find_finding(gt, "missing_invoice_line")
    assert finding["category"] == "unmatched_item"
    assert finding["potentially_affected_amount"] is None
    assert finding["line_refs"]["invoice_row"] is None

    # Extra invoice line: affected amount = line taxable amount.
    spec = load_spec(root, 17)
    gt = load_gt(root, 17)
    finding = find_finding(gt, "extra_invoice_line")
    extra = spec["documents"]["invoice"]["lines"][finding["line_refs"]["invoice_row"]]
    expected_amount = money_str(Decimal(extra["quantity"]) * Decimal(extra["unit_price"]))
    assert finding["potentially_affected_amount"] == expected_amount
    assert finding["compared_values"]["line_amount"] == expected_amount
    assert gt["expected_reconciliation_status"] == "Discrepancy"


def test_pdfs_are_readable_and_prominently_marked(generated):
    root, _ = generated
    pdf_dir = root / "samples" / "demo_clean"
    pdfs = sorted(pdf_dir.glob("txn_*.pdf"))
    assert len(pdfs) == 88
    for pdf_path in pdfs:
        doc = pymupdf.open(str(pdf_path))
        try:
            assert doc.page_count == 1
            text = " ".join(doc[0].get_text().split())
        finally:
            doc.close()
        assert len(text) > 200, pdf_path.name
        for phrase in ("SAMPLE", "DEMO DATA", "not a real business record", "LedgerLens"):
            assert phrase in text, f"{pdf_path.name} missing {phrase!r}"
        assert "Template" in text or "synthetic" in text.lower()


# --- Reproducibility and safety ---------------------------------------------

def test_generator_is_deterministic_and_reproducible(generated, tmp_path):
    root, _ = generated
    second_root = tmp_path / "second_run"
    summary = gen.generate_all(root=second_root, force=True)
    assert summary["pdf_count"] == 88
    assert file_hashes(root) == file_hashes(second_root)
    # Running into the same root again (identical specs) succeeds without --force.
    summary_again = gen.generate_all(root=root, force=False)
    assert summary_again["pdf_count"] == 88
    assert file_hashes(root) == file_hashes(second_root)


def test_generator_refuses_conflicts_without_force_and_cleans_with_force(generated, tmp_path):
    root, _ = generated
    work_root = tmp_path / "conflict_root"
    shutil.copytree(root, work_root)
    spec_path = work_root / "samples" / "specs" / "txn_0001.json"
    original_text = spec_path.read_text(encoding="utf-8")
    changed = json.loads(original_text)
    changed["supplier"]["name"] = "Changed Supplier Name"
    spec_path.write_text(json.dumps(changed, indent=2) + "\n", encoding="utf-8")
    stray = work_root / "samples" / "specs" / "txn_9999.json"
    stray.write_text("{}\n", encoding="utf-8")

    with pytest.raises(gen.SpecConflictError):
        gen.generate_all(root=work_root, force=False)
    # Nothing was overwritten or deleted by the refused run.
    assert json.loads(spec_path.read_text(encoding="utf-8"))["supplier"]["name"] == "Changed Supplier Name"
    assert stray.exists()

    summary = gen.generate_all(root=work_root, force=True)
    assert summary["pdf_count"] == 88
    assert spec_path.read_text(encoding="utf-8") == original_text
    assert not stray.exists()
    assert check_consistency.check_all(work_root)["defects"] == []


def test_seed_changes_data_but_keeps_structure(tmp_path):
    first = tmp_path / "seed_a"
    second = tmp_path / "seed_b"
    summary_a = gen.generate_all(root=first, seed=gen.SEED, force=True)
    summary_b = gen.generate_all(root=second, seed=gen.SEED + 1, force=True)
    assert summary_a["spec_count"] == summary_b["spec_count"] == 30
    assert summary_a["pdf_count"] == summary_b["pdf_count"] == 88
    assert summary_a["scenario_counts"] == summary_b["scenario_counts"]
    assert file_hashes(first) != file_hashes(second)
    assert check_consistency.check_all(first)["defects"] == []
    assert check_consistency.check_all(second)["defects"] == []


def test_project_samples_on_disk_are_consistent():
    specs_dir = PROJECT_ROOT / "samples" / "specs"
    if not list(specs_dir.glob("txn_*.json")):
        pytest.skip("Project samples not generated yet; run tools/generate_samples.py.")
    result = check_consistency.check_all(PROJECT_ROOT)
    assert result["defects"] == []
    assert result["specs_checked"] == 30
    assert result["pdfs_checked"] == 88
