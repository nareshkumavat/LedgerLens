"""Generate the LedgerLens Phase 1 synthetic transaction sets.

Run from the project root:
    .venv/Scripts/python.exe tools/generate_samples.py

What it creates:
    samples/specs/txn_0001.json ... txn_0030.json   (transaction specifications)
    samples/specs/distribution.json                 (documented scenario counts)
    samples/demo_clean/txn_NNNN_po.pdf              (selectable-text PDFs)
    samples/demo_clean/txn_NNNN_grn.pdf
    samples/demo_clean/txn_NNNN_invoice.pdf
    samples/ground_truth/txn_0001.json ...          (expected extraction + findings)

The output is deterministic for a fixed seed. All money arithmetic uses
decimal.Decimal through tools/sample_calc.py. No real people or businesses
are represented. Every PDF is marked SAMPLE and DEMO DATA.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from sample_calc import (
    DEFAULT_TAX_RATE,
    compute_document_totals,
    format_inr,
    line_amount,
    line_tax,
    make_gstin,
    money,
    money_str,
    stated_from_correct,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

SEED = 20270128
TOTAL_SETS = 30
DATE_START = date(2026, 11, 2)

# Exactly 30% of sets (9 of 30) are marked as held-out test data.
HELD_OUT_TXNS = {3, 6, 9, 12, 15, 18, 21, 24, 27}

SCENARIO_DESCRIPTIONS = {
    "clean_match": "Clean three-way match. No findings expected.",
    "quantity_over_received": "Invoice quantity exceeds the accepted quantity in the GRN. Invoice quantity does not exceed the ordered quantity.",
    "quantity_over_ordered": "Invoice quantity exceeds the PO ordered quantity. Goods received and accepted exceed the order; the invoice matches the receipt.",
    "unit_price_mismatch": "Invoice unit price is higher than the agreed PO unit price.",
    "missing_line_item": "One PO/GRN line item is missing from the invoice.",
    "extra_invoice_line": "Invoice has one extra line with no PO or GRN line.",
    "description_variation": "Invoice describes one item with different wording and has no SKU on that line. The product matches by description.",
    "row_order_different": "GRN and invoice rows are in reverse order compared with the PO.",
    "arithmetic_total_error": "Invoice stated total is intentionally higher than the total recomputed from its lines and taxes.",
    "duplicate_invoice": "Invoice number, supplier, date and total repeat an earlier stored invoice (a pair: original and potential duplicate).",
    "missing_document": "GRN or invoice is intentionally absent. Only two documents exist for the transaction.",
    "incompatible_units": "Invoice line uses a unit of measure that is not compatible with the PO/GRN unit.",
}

# Fixed scenario plan. Order and variants are intentional and reproducible.
SCENARIO_PLAN = (
    [(n, "clean_match", "clean") for n in range(1, 7)]
    + [(7, "quantity_over_received", "standard"), (8, "quantity_over_received", "standard"), (9, "quantity_over_received", "standard")]
    + [(10, "quantity_over_ordered", "standard"), (11, "quantity_over_ordered", "standard")]
    + [(12, "unit_price_mismatch", "standard"), (13, "unit_price_mismatch", "standard"), (14, "unit_price_mismatch", "standard")]
    + [(15, "missing_line_item", "standard"), (16, "missing_line_item", "standard")]
    + [(17, "extra_invoice_line", "standard"), (18, "extra_invoice_line", "standard")]
    + [(19, "description_variation", "standard"), (20, "description_variation", "standard")]
    + [(21, "row_order_different", "standard"), (22, "row_order_different", "standard")]
    + [(23, "arithmetic_total_error", "standard"), (24, "arithmetic_total_error", "standard")]
    + [(25, "duplicate_invoice", "original"), (26, "duplicate_invoice", "duplicate_copy")]
    + [(27, "missing_document", "missing_grn"), (28, "missing_document", "missing_invoice")]
    + [(29, "incompatible_units", "standard"), (30, "incompatible_units", "standard")]
)

assert len(SCENARIO_PLAN) == TOTAL_SETS
assert [row[0] for row in SCENARIO_PLAN] == list(range(1, TOTAL_SETS + 1))

# --- Fictional master data ---------------------------------------------------

CATALOG = [
    {"sku": "SR-12MM", "description": "Stainless Steel Rod 12 mm", "alt_description": "SS Rod 12mm", "unit": "KG", "hsn": "7218", "unit_price": "250.00"},
    {"sku": "CW-25SQ", "description": "Copper Wire 2.5 sq mm", "alt_description": "Cu Wire 2.5 sqmm", "unit": "MTR", "hsn": "8544", "unit_price": "85.00"},
    {"sku": "AS-03MM", "description": "Aluminium Sheet 3 mm", "alt_description": "Alu Sheet 3mm", "unit": "KG", "hsn": "7606", "unit_price": "310.00"},
    {"sku": "HB-M10X40", "description": "Hex Bolt M10 x 40 mm", "alt_description": "Hex Bolt M10 40mm", "unit": "NOS", "hsn": "7318", "unit_price": "12.00"},
    {"sku": "BR-6205ZZ", "description": "Ball Bearing 6205 ZZ", "alt_description": "Bearing 6205ZZ", "unit": "NOS", "hsn": "8482", "unit_price": "145.00"},
    {"sku": "GV-1INCH", "description": "Gate Valve 1 inch", "alt_description": "Gate Valve 25 mm", "unit": "NOS", "hsn": "8481", "unit_price": "640.00"},
    {"sku": "PP-04IN", "description": "PVC Pipe 4 inch", "alt_description": "PVC Pipe 100 mm", "unit": "MTR", "hsn": "3917", "unit_price": "210.00"},
    {"sku": "GR-CART", "description": "Lubricant Grease Cartridge", "alt_description": "Grease Cartridge 500 g", "unit": "BOX", "hsn": "3403", "unit_price": "480.00"},
    {"sku": "SG-SET", "description": "Safety Goggles Set", "alt_description": "Safety Goggles", "unit": "SET", "hsn": "9004", "unit_price": "195.00"},
    {"sku": "CB-10MM", "description": "Copper Busbar 10 mm", "alt_description": "Cu Busbar 10mm", "unit": "KG", "hsn": "7407", "unit_price": "820.00"},
    {"sku": "MA-50MM", "description": "MS Angle 50 x 50 x 5 mm", "alt_description": "MS Angle 50mm", "unit": "KG", "hsn": "7216", "unit_price": "68.00"},
    {"sku": "WS-M10", "description": "SS Washer M10", "alt_description": "Washer M10 SS", "unit": "NOS", "hsn": "7318", "unit_price": "9.00"},
]
PRODUCT_BY_SKU = {item["sku"]: item for item in CATALOG}

QTY_RANGES = {
    "KG": (30, 120),
    "MTR": (25, 110),
    "NOS": (20, 100),
    "SET": (5, 25),
    "BOX": (4, 20),
}

_SUPPLIER_SEED = [
    ("SDM", "Sahyadri Demo Metals Pvt. Ltd.", ["Plot 14, MIDC Test Estate", "Pune, Maharashtra 411001"], "Maharashtra", "27", "AAECS1234F"),
    ("NSF", "Narmada Sample Fasteners LLP", ["Survey 22, Demo Industrial Park", "Vadodara, Gujarat 390001"], "Gujarat", "24", "AABFN5678K"),
    ("KTP", "Krishna Test Polymers Pvt. Ltd.", ["Block C, Synthetic Estate", "Surat, Gujarat 395003"], "Gujarat", "24", "AAGCK9012M"),
    ("CDH", "Cauvery Demo Hardware Distributors", ["18, Sample Market Road", "Coimbatore, Tamil Nadu 641001"], "Tamil Nadu", "33", "AAHFC3456P"),
    ("GSB", "Ganga Synthetic Bearings Ltd.", ["Unit 7, Demo Udyog Nagar", "Raipur, Chhattisgarh 492001"], "Chhattisgarh", "22", "AALCG7890T"),
]

_BUYER_SEED = [
    ("Vardhman Demo Industries", ["Phase 2, Demo GIDC Estate", "Ahmedabad, Gujarat 382445"], "Gujarat", "24", "AAACV2345B"),
    ("Deccan Sample Engineering Works", ["Plot 9, Synthetic MIDC Area", "Nashik, Maharashtra 422007"], "Maharashtra", "27", "AABCD6789R"),
    ("Kaveri Synthetic Fabricators", ["SF 45, Demo Industrial Layout", "Coimbatore, Tamil Nadu 641021"], "Tamil Nadu", "33", "AAFCK1234H"),
    ("Tapti Demo Auto Components", ["Sector E, Sample Industrial Area", "Indore, Madhya Pradesh 452015"], "Madhya Pradesh", "23", "AAGCT5678L"),
]


def _make_suppliers():
    out = []
    for code, name, address, state, state_code, pan in _SUPPLIER_SEED:
        out.append(
            {
                "code": code,
                "name": name,
                "address": list(address),
                "state": state,
                "state_code": state_code,
                "gstin": make_gstin(state_code, pan),
            }
        )
    return out


def _make_buyers():
    out = []
    for name, address, state, state_code, pan in _BUYER_SEED:
        out.append(
            {
                "name": name,
                "address": list(address),
                "state": state,
                "state_code": state_code,
                "gstin": make_gstin(state_code, pan),
            }
        )
    return out


SUPPLIERS = _make_suppliers()
BUYERS = _make_buyers()

# --- Labels and layout tables ------------------------------------------------

LABELS = {
    "A": {
        "po": {"title": "PURCHASE ORDER", "number": "PO Number", "date": "PO Date", "delivery": "Expected Delivery", "supplier": "SUPPLIER", "buyer": "BUYER"},
        "grn": {"title": "GOODS RECEIVED NOTE", "number": "GRN Number", "date": "Receipt Date", "po_ref": "PO Reference", "received_by": "Received By", "supplier": "SUPPLIER", "buyer": "BUYER"},
        "invoice": {"title": "TAX INVOICE", "number": "Invoice No.", "date": "Invoice Date", "po_ref": "PO Reference", "grn_ref": "GRN Reference", "supplier": "SUPPLIER", "buyer": "BUYER"},
    },
    "B": {
        "po": {"title": "Purchase Order", "number": "Order Ref", "date": "Order Date", "delivery": "Required By", "supplier": "VENDOR / SUPPLIER", "buyer": "BUYER / CUSTOMER"},
        "grn": {"title": "Goods Receipt Note (GRN)", "number": "GRN Ref", "date": "Received On", "po_ref": "Against PO", "received_by": "Goods Received By", "supplier": "VENDOR / SUPPLIER", "buyer": "BUYER / CUSTOMER"},
        "invoice": {"title": "Tax Invoice", "number": "Invoice Number", "date": "Bill Date", "po_ref": "Customer PO", "grn_ref": "Against GRN", "supplier": "VENDOR / SUPPLIER", "buyer": "BUYER / CUSTOMER"},
    },
    "C": {
        "po": {"title": "Purchase Order (Demo)", "number": "PO No.", "date": "Issued On", "delivery": "Delivery Due", "supplier": "SELLER DETAILS", "buyer": "BUYER DETAILS"},
        "grn": {"title": "Goods Received Note", "number": "Receipt No.", "date": "GRN Date", "po_ref": "PO Ref.", "received_by": "Received By", "supplier": "SELLER DETAILS", "buyer": "BUYER DETAILS"},
        "invoice": {"title": "Supplier Tax Invoice", "number": "Bill No.", "date": "Dated", "po_ref": "PO Ref.", "grn_ref": "GRN Ref.", "supplier": "SELLER DETAILS", "buyer": "BUYER DETAILS"},
    },
}

# Each column tuple is (header, width, align, value_key). Widths sum to 500 pt.
COLUMN_DEFS = {
    ("A", "po"): [("Item Code", 64, "L", "sku"), ("Description", 200, "L", "description"), ("Qty", 40, "R", "quantity"), ("Unit", 36, "C", "unit"), ("Rate (INR)", 70, "R", "unit_price"), ("Amount (INR)", 90, "R", "line_amount")],
    ("A", "grn"): [("Item Code", 60, "L", "sku"), ("Description", 122, "L", "description"), ("Received Qty", 58, "R", "received_qty"), ("Accepted Qty", 58, "R", "accepted_qty"), ("Rejected", 46, "R", "rejected_qty"), ("Unit", 32, "C", "unit"), ("Rate (INR)", 56, "R", "unit_price"), ("Amount (INR)", 68, "R", "line_amount")],
    ("A", "invoice"): [("Item Code", 64, "L", "sku"), ("Description", 184, "L", "description"), ("Qty", 36, "R", "quantity"), ("Unit", 34, "C", "unit"), ("Rate (INR)", 66, "R", "unit_price"), ("GST %", 40, "R", "tax_rate"), ("Amount (INR)", 76, "R", "line_amount")],
    ("B", "po"): [("Code", 56, "L", "sku"), ("Description", 202, "L", "description"), ("UOM", 34, "C", "unit"), ("Unit Price (INR)", 76, "R", "unit_price"), ("Qty", 36, "R", "quantity"), ("Line Value (INR)", 96, "R", "line_amount")],
    ("B", "grn"): [("Code", 52, "L", "sku"), ("Description", 124, "L", "description"), ("Ordered Qty", 52, "R", "ordered_qty"), ("Accepted Qty", 54, "R", "accepted_qty"), ("Rejected", 44, "R", "rejected_qty"), ("UOM", 30, "C", "unit"), ("Rate (INR)", 62, "R", "unit_price"), ("Value (INR)", 82, "R", "line_amount")],
    ("B", "invoice"): [("Code", 54, "L", "sku"), ("Description", 186, "L", "description"), ("UOM", 32, "C", "unit"), ("Qty", 34, "R", "quantity"), ("Unit Price (INR)", 76, "R", "unit_price"), ("GST %", 38, "R", "tax_rate"), ("Line Total (INR)", 80, "R", "line_amount")],
    ("C", "po"): [("Description", 200, "L", "description"), ("Item Code", 62, "L", "sku"), ("Quantity", 44, "R", "quantity"), ("Unit", 38, "C", "unit"), ("Unit Rate (INR)", 72, "R", "unit_price"), ("Amount (INR)", 84, "R", "line_amount")],
    ("C", "grn"): [("Description", 128, "L", "description"), ("Item Code", 58, "L", "sku"), ("Received", 50, "R", "received_qty"), ("Accepted", 50, "R", "accepted_qty"), ("Rejected", 46, "R", "rejected_qty"), ("Unit", 32, "C", "unit"), ("Rate (INR)", 62, "R", "unit_price"), ("Amount (INR)", 74, "R", "line_amount")],
    ("C", "invoice"): [("Description", 190, "L", "description"), ("Item Code", 58, "L", "sku"), ("Qty", 40, "R", "quantity"), ("Unit", 34, "C", "unit"), ("Rate (INR)", 64, "R", "unit_price"), ("GST %", 40, "R", "tax_rate"), ("Amount (INR)", 74, "R", "line_amount")],
}

for _cols in COLUMN_DEFS.values():
    assert sum(col[1] for col in _cols) == 500, _cols

# --- Colours -----------------------------------------------------------------

NAVY = HexColor("#1F3864")
TEAL = HexColor("#0F5E63")
RED = HexColor("#B00020")
GOLD = HexColor("#FFD966")
LIGHT = HexColor("#EEF2F7")
PALE_BLUE = HexColor("#DCE6F1")
ZEBRA = HexColor("#F4F7FA")
GREY = HexColor("#5A6570")
BORDER = HexColor("#8C9BAE")
BLACK = black
WHITE = white

PAGE_W, PAGE_H = A4  # A4 is 595.27 x 841.89 pt
LEFT = 40.0
RIGHT = 555.0


# --- Spec construction -------------------------------------------------------

def _date_display(value: date) -> str:
    return value.strftime("%d-%m-%Y")


def _template_for(doc_key: str, txn_no: int) -> str:
    offset = {"po": 0, "grn": 1, "invoice": 2}[doc_key]
    return "ABC"[(txn_no + offset) % 3]


def _split_for(txn_no: int) -> str:
    return "test" if txn_no in HELD_OUT_TXNS else "train"


def _canonical_line(product: dict, quantity: int, unit_price: str) -> dict:
    return {
        "product_key": product["sku"],
        "sku": product["sku"],
        "description": product["description"],
        "hsn": product["hsn"],
        "quantity": str(quantity),
        "unit": product["unit"],
        "unit_price": money_str(unit_price),
        "tax_rate": str(DEFAULT_TAX_RATE),
    }


def _po_line(canonical: dict) -> dict:
    return {
        "sku": canonical["sku"],
        "description": canonical["description"],
        "hsn": canonical["hsn"],
        "quantity": canonical["quantity"],
        "unit": canonical["unit"],
        "unit_price": canonical["unit_price"],
        "tax_rate": canonical["tax_rate"],
    }


def _grn_line(canonical: dict) -> dict:
    return {
        "sku": canonical["sku"],
        "description": canonical["description"],
        "hsn": canonical["hsn"],
        "ordered_qty": canonical["quantity"],
        "received_qty": canonical["quantity"],
        "accepted_qty": canonical["quantity"],
        "rejected_qty": "0",
        "unit": canonical["unit"],
        "unit_price": canonical["unit_price"],
        "tax_rate": canonical["tax_rate"],
    }


def _invoice_line(canonical: dict, product_key) -> dict:
    return {
        "product_key": product_key,
        "sku": canonical["sku"],
        "description": canonical["description"],
        "hsn": canonical["hsn"],
        "quantity": canonical["quantity"],
        "unit": canonical["unit"],
        "unit_price": canonical["unit_price"],
        "tax_rate": canonical["tax_rate"],
    }


def _totals_only(totals: dict) -> dict:
    return {
        "subtotal": totals["subtotal"],
        "taxes": dict(totals["taxes"]),
        "total_tax": totals["total_tax"],
        "total": totals["total"],
    }


def _grn_money_view(lines: list[dict]) -> list[dict]:
    return [
        {"quantity": line["accepted_qty"], "unit_price": line["unit_price"], "tax_rate": line["tax_rate"]}
        for line in lines
    ]


def _base_spec(txn_no: int, scenario: str, variant: str) -> dict:
    return {
        "schema_version": 1,
        "seed": SEED,
        "transaction_id": f"TXN-{txn_no:04d}",
        "scenario": scenario,
        "scenario_variant": variant,
        "scenario_description": SCENARIO_DESCRIPTIONS[scenario],
        "dataset_split": _split_for(txn_no),
        "buyer": {},
        "supplier": {},
        "tax_mode": "cgst_sgst",
        "duplicate_of": None,
        "injected_faults": [],
        "documents": {},
    }


def _build_standard_spec(txn_no: int, scenario: str, variant: str, rng: random.Random) -> dict:
    spec = _base_spec(txn_no, scenario, variant)
    buyer = rng.choice(BUYERS)
    supplier = rng.choice(SUPPLIERS)
    spec["buyer"] = copy.deepcopy(buyer)
    spec["supplier"] = copy.deepcopy(supplier)
    spec["tax_mode"] = "cgst_sgst" if buyer["state_code"] == supplier["state_code"] else "igst"

    po_date = DATE_START + timedelta(days=rng.randint(0, 30))
    grn_date = po_date + timedelta(days=rng.randint(2, 6))
    inv_date = grn_date + timedelta(days=rng.randint(0, 4))
    delivery_date = po_date + timedelta(days=rng.randint(7, 14))

    chosen = rng.sample(CATALOG, 4)
    chosen_skus = {p["sku"] for p in chosen}
    canonical = []
    for product in chosen:
        low, high = QTY_RANGES[product["unit"]]
        canonical.append(_canonical_line(product, rng.randint(low, high), product["unit_price"]))

    po_lines = [_po_line(c) for c in canonical]
    grn_lines = [_grn_line(c) for c in canonical]
    inv_entries = [(c["product_key"], _invoice_line(c, c["product_key"])) for c in canonical]

    po_number = f"PO-2026-{1000 + txn_no:04d}"
    grn_number = f"GRN-2026-{2000 + txn_no:04d}"
    invoice_number = f"{supplier['code']}/2026-27/{txn_no:03d}"

    grn_present = True
    invoice_present = True
    grn_reference = grn_number
    first_key = canonical[0]["sku"]
    first_product = PRODUCT_BY_SKU[first_key]

    total_fault = None
    extra_invoice_row = None
    omitted_key = None
    raised_price = None
    incompatible_invoice_unit = None
    ordered_qty_change = None
    accepted_qty_change = None

    if scenario == "quantity_over_received":
        qty = int(canonical[0]["quantity"])
        delta = max(2, qty // 20)
        accepted = qty - delta
        grn_lines[0]["received_qty"] = str(accepted)
        grn_lines[0]["accepted_qty"] = str(accepted)
        accepted_qty_change = accepted
    elif scenario == "quantity_over_ordered":
        qty = int(canonical[0]["quantity"])
        delta = max(2, qty // 10)
        accepted = qty + delta
        grn_lines[0]["ordered_qty"] = str(qty)
        grn_lines[0]["received_qty"] = str(accepted)
        grn_lines[0]["accepted_qty"] = str(accepted)
        inv_entries[0][1]["quantity"] = str(accepted)
        ordered_qty_change = qty
        accepted_qty_change = accepted
    elif scenario == "unit_price_mismatch":
        price = Decimal(canonical[0]["unit_price"])
        delta = max(Decimal("2"), (price * Decimal("0.08")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        raised_price = money_str(price + delta)
        inv_entries[0][1]["unit_price"] = raised_price
    elif scenario == "missing_line_item":
        omitted_key = canonical[-1]["sku"]
        inv_entries = inv_entries[:-1]
    elif scenario == "extra_invoice_line":
        extra_product = next(p for p in CATALOG if p["sku"] not in chosen_skus)
        low, high = QTY_RANGES[extra_product["unit"]]
        extra_qty = rng.randint(low, high)
        extra_line = _invoice_line(_canonical_line(extra_product, extra_qty, extra_product["unit_price"]), None)
        inv_entries.append((None, extra_line))
    elif scenario == "description_variation":
        inv_entries[0][1]["sku"] = None
        inv_entries[0][1]["description"] = first_product["alt_description"]
    elif scenario == "row_order_different":
        pass
    elif scenario == "arithmetic_total_error":
        total_fault = None  # filled after totals are computed
    elif scenario == "duplicate_invoice":
        pass  # original is clean; copy is built separately
    elif scenario == "missing_document":
        if variant == "missing_grn":
            grn_present = False
            grn_reference = None
        elif variant == "missing_invoice":
            invoice_present = False
        else:
            raise ValueError(f"Unknown missing_document variant: {variant}")
    elif scenario == "incompatible_units":
        unit = canonical[0]["unit"]
        incompatible_invoice_unit = next(u for u in ("BOX", "SET", "NOS") if u != unit)
        inv_entries[0][1]["unit"] = incompatible_invoice_unit
    elif scenario == "clean_match":
        pass
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    # Row order: PO stays in canonical order; GRN and invoice are reordered.
    po_entries = [(c["sku"], po_lines[i]) for i, c in enumerate(canonical)]
    grn_entries = [(line["sku"], line) for line in grn_lines]
    if scenario == "row_order_different":
        grn_order = list(reversed(range(len(grn_entries))))
        inv_order = list(reversed(range(len(inv_entries))))
    else:
        grn_order = list(range(len(grn_entries)))
        inv_order = list(range(len(inv_entries)))
        rng.shuffle(grn_order)
        rng.shuffle(inv_order)
    grn_entries = [grn_entries[i] for i in grn_order]
    inv_entries = [inv_entries[i] for i in inv_order]

    rows = {
        "po": {key: i for i, (key, _) in enumerate(po_entries)},
        "grn": {key: i for i, (key, _) in enumerate(grn_entries)},
        "invoice": {key: i for i, (key, _) in enumerate(inv_entries) if key is not None},
    }
    extra_invoice_row = next((i for i, (key, _) in enumerate(inv_entries) if key is None), None)

    po_final = [line for _, line in po_entries]
    grn_final = [line for _, line in grn_entries]
    inv_final = [line for _, line in inv_entries]

    po_correct = _totals_only(compute_document_totals(po_final, spec["tax_mode"]))
    grn_correct = _totals_only(compute_document_totals(_grn_money_view(grn_final), spec["tax_mode"]))
    inv_correct = _totals_only(compute_document_totals(inv_final, spec["tax_mode"]))

    if scenario == "arithmetic_total_error":
        error = rng.choice([Decimal("250.00"), Decimal("500.00"), Decimal("750.00"), Decimal("1000.00")])
        total_fault = {
            "type": "invoice_total_arithmetic_error",
            "document": "invoice",
            "field": "stated_total",
            "stated_value": money_str(Decimal(inv_correct["total"]) + error),
            "correct_value": inv_correct["total"],
            "difference": money_str(error),
        }
        inv_stated = stated_from_correct(inv_correct, total_fault)
    else:
        inv_stated = stated_from_correct(inv_correct, None)

    def _row_ref(key: str) -> dict:
        return {
            "product_key": key,
            "po_row": rows["po"][key],
            "grn_row": rows["grn"][key] if key in rows["grn"] else None,
            "invoice_row": rows["invoice"].get(key),
        }

    injected = []
    if scenario == "quantity_over_received":
        grn_line = grn_final[rows["grn"][first_key]]
        inv_line = inv_final[rows["invoice"][first_key]]
        injected.append(
            {
                "type": "quantity_over_received",
                "document": "invoice",
                "product_key": first_key,
                "ordered_qty": next(c["quantity"] for c in canonical if c["sku"] == first_key),
                "grn_accepted_qty": grn_line["accepted_qty"],
                "invoiced_qty": inv_line["quantity"],
                "excess_qty": str(int(inv_line["quantity"]) - int(grn_line["accepted_qty"])),
            }
        )
    elif scenario == "quantity_over_ordered":
        inv_line = inv_final[rows["invoice"][first_key]]
        injected.append(
            {
                "type": "quantity_over_ordered",
                "document": "invoice",
                "product_key": first_key,
                "po_ordered_qty": str(ordered_qty_change),
                "grn_accepted_qty": str(accepted_qty_change),
                "invoiced_qty": inv_line["quantity"],
                "excess_qty": str(int(inv_line["quantity"]) - int(ordered_qty_change)),
            }
        )
    elif scenario == "unit_price_mismatch":
        injected.append(
            {
                "type": "unit_price_mismatch",
                "document": "invoice",
                "product_key": first_key,
                "po_unit_price": first_product["unit_price"],
                "invoice_unit_price": raised_price,
            }
        )
    elif scenario == "missing_line_item":
        injected.append({"type": "missing_invoice_line", "document": "invoice", "product_key": omitted_key})
    elif scenario == "extra_invoice_line":
        extra_line = inv_final[extra_invoice_row]
        injected.append(
            {
                "type": "extra_invoice_line",
                "document": "invoice",
                "product_key": None,
                "invoice_row": extra_invoice_row,
                "sku": extra_line["sku"],
                "description": extra_line["description"],
                "quantity": extra_line["quantity"],
            }
        )
    elif scenario == "description_variation":
        injected.append(
            {
                "type": "description_variation",
                "document": "invoice",
                "product_key": first_key,
                "invoice_sku": None,
                "invoice_description": first_product["alt_description"],
            }
        )
    elif scenario == "row_order_different":
        injected.append({"type": "row_order_different", "documents": ["grn", "invoice"]})
    elif scenario == "arithmetic_total_error":
        injected.append(copy.deepcopy(total_fault))
    elif scenario == "missing_document":
        injected.append({"type": variant, "document": variant.replace("missing_", "")})
    elif scenario == "incompatible_units":
        injected.append(
            {
                "type": "incompatible_units",
                "document": "invoice",
                "product_key": first_key,
                "po_unit": canonical[0]["unit"],
                "invoice_unit": incompatible_invoice_unit,
            }
        )

    spec["injected_faults"] = injected

    po_doc = {
        "doc_type": "po",
        "present": True,
        "template": _template_for("po", txn_no),
        "number": po_number,
        "date": _date_display(po_date),
        "date_iso": po_date.isoformat(),
        "delivery_date": _date_display(delivery_date),
        "currency": "INR",
        "lines": po_final,
        "correct_totals": po_correct,
        "stated_totals": _totals_only(po_correct),
        "totals_fault": None,
    }

    if grn_present:
        grn_doc = {
            "doc_type": "grn",
            "present": True,
            "template": _template_for("grn", txn_no),
            "number": grn_number,
            "date": _date_display(grn_date),
            "date_iso": grn_date.isoformat(),
            "po_reference": po_number,
            "received_by": "Stores (Demo)",
            "currency": "INR",
            "lines": grn_final,
            "correct_totals": grn_correct,
            "stated_totals": _totals_only(grn_correct),
            "totals_fault": None,
        }
    else:
        grn_doc = {"doc_type": "grn", "present": False, "template": _template_for("grn", txn_no), "number": grn_number}

    if invoice_present:
        invoice_doc = {
            "doc_type": "invoice",
            "present": True,
            "template": _template_for("invoice", txn_no),
            "number": invoice_number,
            "date": _date_display(inv_date),
            "date_iso": inv_date.isoformat(),
            "po_reference": po_number,
            "grn_reference": grn_reference,
            "currency": "INR",
            "lines": inv_final,
            "correct_totals": inv_correct,
            "stated_totals": inv_stated,
            "totals_fault": copy.deepcopy(total_fault),
        }
    else:
        invoice_doc = {"doc_type": "invoice", "present": False, "template": _template_for("invoice", txn_no), "number": invoice_number}

    spec["documents"] = {"po": po_doc, "grn": grn_doc, "invoice": invoice_doc}
    return spec


def _build_duplicate_copy(original: dict, txn_no: int) -> dict:
    """Build a second transaction that repeats the original invoice header and lines."""
    spec = copy.deepcopy(original)
    spec["transaction_id"] = f"TXN-{txn_no:04d}"
    spec["scenario"] = "duplicate_invoice"
    spec["scenario_variant"] = "duplicate_copy"
    spec["scenario_description"] = SCENARIO_DESCRIPTIONS["duplicate_invoice"]
    spec["dataset_split"] = _split_for(txn_no)
    spec["duplicate_of"] = original["transaction_id"]

    docs = spec["documents"]
    docs["po"]["number"] = f"PO-2026-{1000 + txn_no:04d}"
    docs["po"]["template"] = _template_for("po", txn_no)
    docs["grn"]["number"] = f"GRN-2026-{2000 + txn_no:04d}"
    docs["grn"]["po_reference"] = docs["po"]["number"]
    docs["grn"]["template"] = _template_for("grn", txn_no)
    docs["invoice"]["po_reference"] = docs["po"]["number"]
    docs["invoice"]["grn_reference"] = docs["grn"]["number"]
    docs["invoice"]["template"] = _template_for("invoice", txn_no)
    # Invoice number, date, supplier, lines and total are kept the same on purpose.

    spec["injected_faults"] = [
        {
            "type": "duplicate_invoice_number",
            "document": "invoice",
            "invoice_number": docs["invoice"]["number"],
            "duplicate_of_transaction": original["transaction_id"],
        }
    ]
    return spec


def build_specs(seed: int = SEED) -> list[dict]:
    """Build all 30 deterministic specifications."""
    rng = random.Random(seed)
    specs = []
    duplicate_original = None
    for txn_no, scenario, variant in SCENARIO_PLAN:
        if scenario == "duplicate_invoice" and variant == "duplicate_copy":
            spec = _build_duplicate_copy(duplicate_original, txn_no)
        else:
            spec = _build_standard_spec(txn_no, scenario, variant, rng)
        if scenario == "duplicate_invoice" and variant == "original":
            duplicate_original = spec
        spec["seed"] = seed
        specs.append(spec)
    return specs


# --- Rendering helpers -------------------------------------------------------

def _fit(text: str, width: float, font: str = "Helvetica", size: float = 8) -> str:
    text = str(text)
    if stringWidth(text, font, size) <= width:
        return text
    cut = text
    while cut and stringWidth(cut + "..", font, size) > width:
        cut = cut[:-1]
    return cut + ".."


def _watermark(c, x=297.0, y=400.0, text="SAMPLE", size=66, angle=32, alpha=0.09):
    c.saveState()
    try:
        c.setFillAlpha(alpha)
    except Exception:
        pass
    c.setFillColor(GREY)
    c.setFont("Helvetica-Bold", size)
    c.translate(x, y)
    c.rotate(angle)
    c.drawCentredString(0, 0, text)
    c.restoreState()


def _draw_party_block(c, x, y_top, width, label, party):
    c.setFillColor(GREY)
    c.setFont("Helvetica-Bold", 7.8)
    c.drawString(x, y_top, label)
    c.setFillColor(BLACK)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(x, y_top - 12, _fit(party["name"], width, "Helvetica-Bold", 9.5))
    c.setFont("Helvetica", 8)
    y = y_top - 23
    for line in party["address"]:
        c.drawString(x, y, _fit(line, width, "Helvetica", 8))
        y -= 9.5
    c.drawString(x, y, _fit(f"GSTIN: {party['gstin']}", width, "Helvetica", 8))
    y -= 9.5
    c.drawString(x, y, _fit(f"State: {party['state']} ({party['state_code']})", width, "Helvetica", 8))
    return y - 4


def _meta_pairs(spec: dict, doc_key: str, doc: dict, labels: dict) -> list[tuple[str, str]]:
    if doc_key == "po":
        return [
            (labels["number"], doc["number"]),
            (labels["date"], doc["date"]),
            (labels["delivery"], doc["delivery_date"]),
            ("Currency", "INR"),
        ]
    if doc_key == "grn":
        return [
            (labels["number"], doc["number"]),
            (labels["date"], doc["date"]),
            (labels["po_ref"], doc["po_reference"]),
            (labels["received_by"], doc["received_by"]),
        ]
    return [
        (labels["number"], doc["number"]),
        (labels["date"], doc["date"]),
        (labels["po_ref"], doc.get("po_reference") or "Not available"),
        (labels["grn_ref"], doc.get("grn_reference") or "Not available"),
    ]


def _draw_meta_pair(c, x, y, label, value, max_width, label_size=7.5, value_size=7.8):
    text = f"{label}:"
    c.setFillColor(GREY)
    c.setFont("Helvetica-Bold", label_size)
    c.drawString(x, y, text)
    lw = stringWidth(text, "Helvetica-Bold", label_size)
    c.setFillColor(BLACK)
    c.setFont("Helvetica", value_size)
    c.drawString(x + lw + 3, y, _fit(str(value), max(20, max_width - lw - 3), "Helvetica", value_size))


def _draw_table(
    c,
    x,
    top,
    columns,
    rows,
    *,
    header_bg=None,
    header_color=BLACK,
    header_border_color=None,
    grid_color=None,
    zebra=None,
    font_size=7.4,
    header_size=7.2,
    header_height=16,
    row_height=15,
    pad=3,
):
    total_w = sum(col[1] for col in columns)

    if header_bg is not None:
        c.setFillColor(header_bg)
        c.rect(x, top - header_height, total_w, header_height, stroke=0, fill=1)
    c.setFont("Helvetica-Bold", header_size)
    c.setFillColor(header_color)
    tx = x
    for header, width, align, _ in columns:
        text = _fit(header, width - 2 * pad, "Helvetica-Bold", header_size)
        if align == "R":
            c.drawRightString(tx + width - pad, top - header_height + 4.6, text)
        elif align == "C":
            c.drawCentredString(tx + width / 2, top - header_height + 4.6, text)
        else:
            c.drawString(tx + pad, top - header_height + 4.6, text)
        tx += width
    if header_border_color is not None:
        c.setStrokeColor(header_border_color)
        c.setLineWidth(0.8)
        c.line(x, top - header_height, x + total_w, top - header_height)

    y = top - header_height
    for row_index, row in enumerate(rows):
        if zebra is not None and row_index % 2 == 1:
            c.setFillColor(zebra)
            c.rect(x, y - row_height, total_w, row_height, stroke=0, fill=1)
        if grid_color is not None:
            c.setStrokeColor(grid_color)
            c.setLineWidth(0.4)
            cx = x
            for _, width, _, _ in columns:
                c.rect(cx, y - row_height, width, row_height, stroke=1, fill=0)
                cx += width
        c.setFillColor(BLACK)
        c.setFont("Helvetica", font_size)
        tx = x
        for (header, width, align, _), value in zip(columns, row):
            text = _fit(str(value), width - 2 * pad, "Helvetica", font_size)
            baseline = y - row_height + 4.6
            if align == "R":
                c.drawRightString(tx + width - pad, baseline, text)
            elif align == "C":
                c.drawCentredString(tx + width / 2, baseline, text)
            else:
                c.drawString(tx + pad, baseline, text)
            tx += width
        y -= row_height
    return y


def _totals_rows(totals: dict, tax_mode: str) -> list[tuple[str, str]]:
    rows = [("Taxable Subtotal (INR)", format_inr(totals["subtotal"]))]
    if tax_mode == "igst":
        rows.append(("IGST @ 18% (INR)", format_inr(totals["taxes"]["igst"])))
    else:
        rows.append(("CGST @ 9% (INR)", format_inr(totals["taxes"]["cgst"])))
        rows.append(("SGST @ 9% (INR)", format_inr(totals["taxes"]["sgst"])))
    rows.append(("Total (INR)", format_inr(totals["total"])))
    return rows


def _draw_totals(c, x_right, top, rows, *, width=230, row_height=13.5, font_size=8, box_fill=None, box_stroke=None):
    height = len(rows) * row_height + 4
    if box_fill is not None or box_stroke is not None:
        if box_fill is not None:
            c.setFillColor(box_fill)
        if box_stroke is not None:
            c.setStrokeColor(box_stroke)
        c.setLineWidth(0.7)
        c.rect(x_right - width, top - height, width, height, stroke=1 if box_stroke is not None else 0, fill=1 if box_fill is not None else 0)
    y = top - 3
    for index, (label, value) in enumerate(rows):
        is_last = index == len(rows) - 1
        baseline = y - row_height + 4
        if is_last:
            c.setStrokeColor(NAVY)
            c.setLineWidth(0.6)
            c.line(x_right - width + 4, y, x_right - 4, y)
        c.setFillColor(BLACK)
        c.setFont("Helvetica-Bold" if is_last else "Helvetica", font_size + (0.5 if is_last else 0))
        c.drawString(x_right - width + 6, baseline, label)
        c.drawRightString(x_right - 6, baseline, value)
        y -= row_height
    return top - height


def _getters() -> dict:
    return {
        "sku": lambda l: l.get("sku") or "",
        "description": lambda l: l["description"],
        "quantity": lambda l: l["quantity"],
        "unit": lambda l: l["unit"],
        "unit_price": lambda l: l["unit_price_fmt"],
        "line_amount": lambda l: l["line_amount_fmt"],
        "tax_rate": lambda l: l["tax_display"],
        "ordered_qty": lambda l: l["ordered_qty"],
        "received_qty": lambda l: l["received_qty"],
        "accepted_qty": lambda l: l["accepted_qty"],
        "rejected_qty": lambda l: l["rejected_qty"],
    }


def _columns_with_widths(template: str, doc_key: str) -> list[tuple]:
    return list(COLUMN_DEFS[(template, doc_key)])


def _render_template_a(c, spec: dict, doc_key: str, doc: dict):
    labels = LABELS["A"][doc_key]
    tax_mode = spec["tax_mode"]
    _watermark(c, x=300, y=390)

    # Header band
    c.setFillColor(NAVY)
    c.rect(0, 752, PAGE_W, 90, stroke=0, fill=1)
    c.setFillColor(WHITE)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(LEFT, 808, labels["title"])
    c.setFont("Helvetica-Bold", 10)
    c.setFillColor(GOLD)
    c.drawRightString(RIGHT, 808, "SAMPLE - DEMO DATA")
    c.setFillColor(WHITE)
    c.setFont("Helvetica", 8)
    c.drawString(LEFT, 786, "Synthetic demonstration document - not a real business record.")
    c.drawRightString(RIGHT, 786, "Template A  |  Currency: INR")
    c.setStrokeColor(GOLD)
    c.setLineWidth(2.5)
    c.line(0, 752, PAGE_W, 752)

    # Party blocks: supplier left, buyer right
    _draw_party_block(c, LEFT, 724, 240, labels["supplier"], spec["supplier"])
    _draw_party_block(c, 305, 724, 250, labels["buyer"], spec["buyer"])

    # Meta box
    c.setFillColor(LIGHT)
    c.setStrokeColor(NAVY)
    c.setLineWidth(0.6)
    c.rect(LEFT, 614, RIGHT - LEFT, 40, stroke=1, fill=1)
    pairs = _meta_pairs(spec, doc_key, doc, labels)
    positions = [(48, 638, 235), (305, 638, 242), (48, 622, 235), (305, 622, 242)]
    for (label, value), (x, y, w) in zip(pairs, positions):
        _draw_meta_pair(c, x, y, label, value, w)

    # Table
    columns = _columns_with_widths("A", doc_key)
    getters = _getters()
    rows = [[getters[key](line) for (_, _, _, key) in columns] for line in _enriched(doc_key, doc)]
    table_bottom = _draw_table(
        c, LEFT, 602, columns, rows,
        header_bg=NAVY, header_color=WHITE, zebra=ZEBRA,
        font_size=7.4, header_size=7.2, header_height=16, row_height=15,
    )

    # Totals
    totals = doc["stated_totals"]
    _draw_totals(
        c, RIGHT, table_bottom - 14, _totals_rows(totals, tax_mode),
        width=230, box_fill=LIGHT, box_stroke=NAVY,
    )

    # Footer
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.5)
    c.line(LEFT, 56, RIGHT, 56)
    c.setFillColor(GREY)
    c.setFont("Helvetica", 7)
    c.drawCentredString(
        PAGE_W / 2, 44,
        f"{doc['number']}  |  Page 1 of 1  |  SAMPLE - DEMO DATA  |  LedgerLens synthetic sample  |  Not a real business record",
    )


def _render_template_b(c, spec: dict, doc_key: str, doc: dict):
    labels = LABELS["B"][doc_key]
    tax_mode = spec["tax_mode"]
    _watermark(c, x=300, y=410)

    # Left sidebar strip
    c.setFillColor(TEAL)
    c.rect(0, 0, 26, PAGE_H, stroke=0, fill=1)
    c.saveState()
    c.translate(9, 60)
    c.rotate(90)
    c.setFillColor(WHITE)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(0, 0, "DEMO DATA  |  SAMPLE  |  DEMO DATA  |  SAMPLE  |  DEMO DATA  |  SAMPLE  |  DEMO DATA  |  SAMPLE")
    c.restoreState()

    # Title and SAMPLE box
    x0 = 54
    c.setFillColor(TEAL)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(x0, 800, labels["title"])
    c.setFillColor(GREY)
    c.setFont("Helvetica", 8)
    c.drawString(x0, 786, "Synthetic sample - not a real business record  |  Currency: INR")
    c.setStrokeColor(RED)
    c.setLineWidth(1.6)
    c.setFillColor(WHITE)
    c.rect(438, 778, 117, 40, stroke=1, fill=1)
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(496.5, 800, "SAMPLE")
    c.setFont("Helvetica-Bold", 7.5)
    c.drawCentredString(496.5, 786, "DEMO DATA")

    # Party blocks: supplier on the right, buyer on the left
    _draw_party_block(c, 330, 754, 225, labels["supplier"], spec["supplier"])
    _draw_party_block(c, x0, 754, 250, labels["buyer"], spec["buyer"])

    # Meta box
    c.setFillColor(HexColor("#F2F7F7"))
    c.setStrokeColor(TEAL)
    c.setLineWidth(0.6)
    c.rect(x0, 646, 501, 40, stroke=1, fill=1)
    pairs = _meta_pairs(spec, doc_key, doc, labels)
    positions = [(62, 670, 238), (312, 670, 238), (62, 655, 238), (312, 655, 238)]
    for (label, value), (x, y, w) in zip(pairs, positions):
        _draw_meta_pair(c, x, y, label, value, w)

    # Table
    columns = _columns_with_widths("B", doc_key)
    enriched = _enriched(doc_key, doc)
    getters = _getters()
    rows = [[getters[key](line) for (_, _, _, key) in columns] for line in enriched]
    table_bottom = _draw_table(
        c, x0, 636, columns, rows,
        header_bg=None, header_color=TEAL, header_border_color=TEAL, zebra=HexColor("#F3F8F8"),
        font_size=7.4, header_size=7.2, header_height=16, row_height=15,
    )

    # Totals: plain rows with rules
    totals_top = table_bottom - 14
    rows_totals = _totals_rows(doc["stated_totals"], tax_mode)
    box_height = len(rows_totals) * 13.5 + 4
    c.setStrokeColor(TEAL)
    c.setLineWidth(0.8)
    c.line(320, totals_top, RIGHT, totals_top)
    c.line(320, totals_top - box_height, RIGHT, totals_top - box_height)
    _draw_totals(c, RIGHT, totals_top, rows_totals, width=235, box_fill=None, box_stroke=None)

    # Footer
    c.setFillColor(GREY)
    c.setFont("Helvetica", 7)
    c.drawCentredString(PAGE_W / 2 + 13, 38, "DEMO DATA  |  LedgerLens synthetic sample  |  Not a real business record  |  Page 1 of 1")


def _render_template_c(c, spec: dict, doc_key: str, doc: dict):
    labels = LABELS["C"][doc_key]
    tax_mode = spec["tax_mode"]
    _watermark(c, x=300, y=360, size=62, angle=30, alpha=0.10)

    # Double border
    c.setStrokeColor(NAVY)
    c.setLineWidth(1.4)
    c.rect(30, 30, 535, 782, stroke=1, fill=0)
    c.setLineWidth(0.5)
    c.rect(35, 35, 525, 772, stroke=1, fill=0)

    # Title band
    c.setFillColor(PALE_BLUE)
    c.setStrokeColor(NAVY)
    c.setLineWidth(0.6)
    c.rect(40, 764, 515, 38, stroke=1, fill=1)
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(297.5, 780, labels["title"])
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(297.5, 752, "SAMPLE - DEMO DATA  |  Synthetic document, not a real business record")

    # Party boxes: buyer on the left, supplier on the right
    c.setFillColor(WHITE)
    c.setStrokeColor(NAVY)
    c.setLineWidth(0.8)
    c.rect(44, 670, 250, 72, stroke=1, fill=1)
    c.rect(301, 670, 250, 72, stroke=1, fill=1)
    _draw_party_block(c, 52, 731, 234, labels["buyer"], spec["buyer"])
    _draw_party_block(c, 309, 731, 234, labels["supplier"], spec["supplier"])

    # Meta grid (2 x 2 cells)
    pairs = _meta_pairs(spec, doc_key, doc, labels)
    cells = [(44, 641, 253.5), (297.5, 641, 253.5), (44, 622, 253.5), (297.5, 622, 253.5)]
    for (label, value), (x, y, w) in zip(pairs, cells):
        c.setFillColor(WHITE)
        c.setStrokeColor(NAVY)
        c.setLineWidth(0.4)
        c.rect(x, y, w, 19, stroke=1, fill=1)
        _draw_meta_pair(c, x + 5, y + 6, label, value, w - 10, label_size=7.3, value_size=7.5)

    # Table
    columns = _columns_with_widths("C", doc_key)
    enriched = _enriched(doc_key, doc)
    getters = _getters()
    rows = [[getters[key](line) for (_, _, _, key) in columns] for line in enriched]
    table_bottom = _draw_table(
        c, 44, 612, columns, rows,
        header_bg=NAVY, header_color=WHITE, grid_color=NAVY, zebra=None,
        font_size=7.4, header_size=7.2, header_height=16, row_height=15,
    )

    # Totals box
    _draw_totals(
        c, 551, table_bottom - 14, _totals_rows(doc["stated_totals"], tax_mode),
        width=230, box_fill=LIGHT, box_stroke=NAVY,
    )

    # Footer
    c.setFillColor(GREY)
    c.setFont("Helvetica", 7)
    c.drawCentredString(
        297.5, 44,
        f"SAMPLE  |  LedgerLens synthetic sample for demonstration  |  {doc['number']}  |  Not a real business record  |  Page 1 of 1",
    )


def _enriched(doc_key: str, doc: dict) -> list[dict]:
    out = []
    for line in doc["lines"]:
        item = dict(line)
        amount = line_amount(line["accepted_qty"], line["unit_price"]) if doc_key == "grn" else line_amount(line["quantity"], line["unit_price"])
        item["line_amount"] = money_str(amount)
        item["unit_price_fmt"] = format_inr(line["unit_price"])
        item["line_amount_fmt"] = format_inr(amount)
        item["tax_display"] = f"{int(Decimal(line['tax_rate']) * 100)}%"
        out.append(item)
    return out


_RENDERERS = {"A": _render_template_a, "B": _render_template_b, "C": _render_template_c}


def render_document_pdf(spec: dict, doc_key: str, path: Path) -> bool:
    """Render one present document to a PDF. Returns False if the document is absent."""
    doc = spec["documents"][doc_key]
    if not doc.get("present"):
        return False
    template = doc["template"]
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(f"{LABELS[template][doc_key]['title']} {doc['number']} - SAMPLE - DEMO DATA")
    c.setAuthor("LedgerLens synthetic sample generator")
    c.setSubject("Synthetic demonstration document - not a real business record")
    c.setCreator("LedgerLens sample generator")
    _RENDERERS[template](c, spec, doc_key, doc)
    c.showPage()
    c.save()
    return True


# --- Ground truth ------------------------------------------------------------

DOC_TYPE_NAMES = {
    "po": "purchase_order",
    "grn": "goods_received_note",
    "invoice": "supplier_tax_invoice",
}

DOC_KEYS = ("po", "grn", "invoice")


def _pdf_name(txn_id: str, doc_key: str) -> str:
    return f"{txn_id.lower().replace('-', '_')}_{doc_key}.pdf"


def _expected_status(spec: dict) -> str:
    scenario = spec["scenario"]
    variant = spec.get("scenario_variant")
    if scenario == "missing_document":
        return "Incomplete"
    if scenario == "duplicate_invoice" and variant == "duplicate_copy":
        return "Needs review"
    if scenario == "incompatible_units":
        return "Needs review"
    if scenario in ("clean_match", "description_variation", "row_order_different", "duplicate_invoice"):
        return "Matched"
    return "Discrepancy"


def _expected_header_fields(spec: dict) -> dict:
    out = {}
    for doc_key in DOC_KEYS:
        doc = spec["documents"][doc_key]
        if not doc.get("present"):
            out[doc_key] = {"present": False}
            continue
        fields = {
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
        if doc_key == "po":
            fields["delivery_date"] = doc["delivery_date"]
        elif doc_key == "grn":
            fields["po_reference"] = doc["po_reference"]
            fields["received_by"] = doc["received_by"]
        else:
            fields["po_reference"] = doc["po_reference"]
            fields["grn_reference"] = doc["grn_reference"]
            fields["place_of_supply"] = f"{spec['buyer']['state']} ({spec['buyer']['state_code']})"
        out[doc_key] = fields
    return out


def _expected_line_items(spec: dict) -> dict:
    docs = spec["documents"]
    out = {"po": [], "grn": [], "invoice": []}

    if docs["po"].get("present"):
        for index, line in enumerate(docs["po"]["lines"]):
            amount = line_amount(line["quantity"], line["unit_price"])
            tax = line_tax(amount, line["tax_rate"])
            out["po"].append(
                {
                    "row_index": index,
                    "sku": line["sku"],
                    "description": line["description"],
                    "hsn": line["hsn"],
                    "quantity": line["quantity"],
                    "unit": line["unit"],
                    "unit_price": line["unit_price"],
                    "tax_rate": line["tax_rate"],
                    "line_amount": money_str(amount),
                    "line_tax": money_str(tax),
                }
            )

    if docs["grn"].get("present"):
        for index, line in enumerate(docs["grn"]["lines"]):
            amount = line_amount(line["accepted_qty"], line["unit_price"])
            tax = line_tax(amount, line["tax_rate"])
            out["grn"].append(
                {
                    "row_index": index,
                    "sku": line["sku"],
                    "description": line["description"],
                    "hsn": line["hsn"],
                    "ordered_qty": line["ordered_qty"],
                    "received_qty": line["received_qty"],
                    "accepted_qty": line["accepted_qty"],
                    "rejected_qty": line["rejected_qty"],
                    "unit": line["unit"],
                    "unit_price": line["unit_price"],
                    "tax_rate": line["tax_rate"],
                    "line_amount": money_str(amount),
                    "line_tax": money_str(tax),
                }
            )

    if docs["invoice"].get("present"):
        for index, line in enumerate(docs["invoice"]["lines"]):
            amount = line_amount(line["quantity"], line["unit_price"])
            tax = line_tax(amount, line["tax_rate"])
            out["invoice"].append(
                {
                    "row_index": index,
                    "sku": line.get("sku"),
                    "canonical_product_key": line.get("product_key"),
                    "description": line["description"],
                    "hsn": line["hsn"],
                    "quantity": line["quantity"],
                    "unit": line["unit"],
                    "unit_price": line["unit_price"],
                    "tax_rate": line["tax_rate"],
                    "line_amount": money_str(amount),
                    "line_tax": money_str(tax),
                }
            )

    return out


def _expected_line_matches(spec: dict) -> list[dict]:
    docs = spec["documents"]
    if not docs["grn"].get("present") or not docs["invoice"].get("present"):
        return []
    po_lines = docs["po"]["lines"]
    grn_lines = docs["grn"]["lines"]
    inv_lines = docs["invoice"]["lines"]
    po_row = {line["sku"]: index for index, line in enumerate(po_lines)}
    grn_row = {line["sku"]: index for index, line in enumerate(grn_lines)}
    inv_index = {}
    extra_rows = []
    for index, line in enumerate(inv_lines):
        key = line.get("product_key")
        if key is None:
            extra_rows.append(index)
        else:
            inv_index[key] = (index, line)

    matches = []
    for line in po_lines:
        key = line["sku"]
        found = inv_index.get(key)
        if found is None:
            matches.append(
                {
                    "product_key": key,
                    "po_row": po_row[key],
                    "grn_row": grn_row.get(key),
                    "invoice_row": None,
                    "expected_method": None,
                    "expected_status": "unmatched",
                }
            )
        else:
            index, inv_line = found
            matches.append(
                {
                    "product_key": key,
                    "po_row": po_row[key],
                    "grn_row": grn_row.get(key),
                    "invoice_row": index,
                    "expected_method": "fuzzy" if inv_line.get("sku") is None else "sku",
                    "expected_status": "auto",
                }
            )
    for index in extra_rows:
        matches.append(
            {
                "product_key": None,
                "po_row": None,
                "grn_row": None,
                "invoice_row": index,
                "expected_method": None,
                "expected_status": "unmatched",
            }
        )
    return matches


def _finding(rule_id, category, line_refs=None, compared_values=None, affected_amount=None, note=""):
    return {
        "rule_id": rule_id,
        "category": category,
        "ruleset_version": "v1",
        "line_refs": line_refs or {},
        "compared_values": compared_values or {},
        "potentially_affected_amount": affected_amount,
        "amount_note": note,
        "expected_review_status": "open",
    }


def _build_findings(spec: dict) -> list[dict]:
    scenario = spec["scenario"]
    docs = spec["documents"]
    findings = []

    if scenario in ("clean_match", "description_variation", "row_order_different"):
        return findings

    if scenario == "duplicate_invoice":
        if spec.get("scenario_variant") == "original":
            return findings
        invoice = docs["invoice"]
        findings.append(
            _finding(
                "potential_duplicate_invoice",
                "potential_duplicate",
                compared_values={
                    "supplier_name": spec["supplier"]["name"],
                    "supplier_gstin": spec["supplier"]["gstin"],
                    "invoice_number": invoice["number"],
                    "invoice_date": invoice["date"],
                    "stated_total": invoice["stated_totals"]["total"],
                    "duplicate_of_transaction": spec["duplicate_of"],
                    "supporting_indicators": [
                        "supplier identifier",
                        "normalized invoice number",
                        "invoice date",
                        "total amount",
                    ],
                },
                affected_amount=None,
                note="Potential duplicate invoice from stored invoice history. Requires human review. It is not proof of fraud.",
            )
        )
        return findings

    if scenario == "missing_document":
        missing_type = spec["scenario_variant"].replace("missing_", "")
        findings.append(
            _finding(
                "missing_document",
                "missing_document",
                compared_values={
                    "missing_document_type": missing_type,
                    "present_document_types": [key for key in DOC_KEYS if docs[key].get("present")],
                },
                affected_amount=None,
                note="A required document is missing. Reconciliation status is Incomplete.",
            )
        )
        return findings

    po_rows = {line["sku"]: (index, line) for index, line in enumerate(docs["po"]["lines"])}
    grn_rows = {line["sku"]: (index, line) for index, line in enumerate(docs["grn"]["lines"])}
    inv_rows = {
        line["product_key"]: (index, line)
        for index, line in enumerate(docs["invoice"]["lines"])
        if line.get("product_key") is not None
    }

    if scenario == "incompatible_units":
        for po_line in docs["po"]["lines"]:
            key = po_line["sku"]
            if key in inv_rows and inv_rows[key][1]["unit"] != po_line["unit"]:
                inv_index, inv_line = inv_rows[key]
                grn_index, grn_line = grn_rows[key]
                po_index, po_line = po_rows[key]
                findings.append(
                    _finding(
                        "incompatible_units",
                        "unit_mismatch",
                        line_refs={"product_key": key, "po_row": po_index, "grn_row": grn_index, "invoice_row": inv_index},
                        compared_values={
                            "po_unit": po_line["unit"],
                            "grn_unit": grn_line["unit"],
                            "invoice_unit": inv_line["unit"],
                            "ordered_qty": po_line["quantity"],
                            "accepted_qty": grn_line["accepted_qty"],
                            "invoiced_qty": inv_line["quantity"],
                        },
                        affected_amount=None,
                        note="Invoice unit is not compatible with the PO/GRN unit. Quantity comparison needs human review. No amount is computed.",
                    )
                )
        return findings

    if scenario == "arithmetic_total_error":
        invoice = docs["invoice"]
        fault = invoice["totals_fault"]
        findings.append(
            _finding(
                "invoice_total_arithmetic_error",
                "arithmetic",
                compared_values={
                    "stated_total": fault["stated_value"],
                    "correct_total": fault["correct_value"],
                    "taxable_subtotal": invoice["correct_totals"]["subtotal"],
                    "total_tax": invoice["correct_totals"]["total_tax"],
                    "difference": fault["difference"],
                },
                affected_amount=fault["difference"],
                note="Stated invoice total differs from the total recomputed from its lines and taxes. Potentially affected amount = stated total minus correct total.",
            )
        )
        return findings

    if scenario == "missing_line_item":
        for po_line in docs["po"]["lines"]:
            key = po_line["sku"]
            if key in inv_rows:
                continue
            po_index, po_line = po_rows[key]
            grn_index, grn_line = grn_rows[key]
            findings.append(
                _finding(
                    "missing_invoice_line",
                    "unmatched_item",
                    line_refs={"product_key": key, "po_row": po_index, "grn_row": grn_index, "invoice_row": None},
                    compared_values={
                        "ordered_qty": po_line["quantity"],
                        "accepted_qty": grn_line["accepted_qty"],
                        "invoiced_qty": "0",
                        "unbilled_accepted_qty": grn_line["accepted_qty"],
                    },
                    affected_amount=None,
                    note="The invoice has no line for this accepted item. No billed exposure exists, so potentially affected amount is not applicable.",
                )
            )
        return findings

    if scenario == "extra_invoice_line":
        for inv_index, inv_line in enumerate(docs["invoice"]["lines"]):
            if inv_line.get("product_key") is not None:
                continue
            amount = line_amount(inv_line["quantity"], inv_line["unit_price"])
            findings.append(
                _finding(
                    "extra_invoice_line",
                    "unmatched_item",
                    line_refs={"product_key": None, "po_row": None, "grn_row": None, "invoice_row": inv_index},
                    compared_values={
                        "invoiced_qty": inv_line["quantity"],
                        "unit_price": inv_line["unit_price"],
                        "line_amount": money_str(amount),
                    },
                    affected_amount=money_str(amount),
                    note="The billed line has no PO or GRN match. Potentially affected amount = line taxable amount.",
                )
            )
        return findings

    # Remaining scenarios have one injected fault on one product line.
    fault = spec["injected_faults"][0]
    key = fault["product_key"]
    po_index, po_line = po_rows[key]
    grn_index, grn_line = grn_rows[key]
    inv_index, inv_line = inv_rows[key]
    refs = {"product_key": key, "po_row": po_index, "grn_row": grn_index, "invoice_row": inv_index}

    if scenario == "quantity_over_received":
        ordered = int(po_line["quantity"])
        accepted = int(grn_line["accepted_qty"])
        invoiced = int(inv_line["quantity"])
        difference = invoiced - accepted
        affected = money_str(Decimal(difference) * Decimal(po_line["unit_price"]))
        findings.append(
            _finding(
                "quantity_exceeds_received",
                "quantity_mismatch",
                line_refs=refs,
                compared_values={
                    "ordered_qty": str(ordered),
                    "accepted_qty": str(accepted),
                    "invoiced_qty": str(invoiced),
                    "difference": str(difference),
                },
                affected_amount=affected,
                note="Invoice quantity exceeds recorded accepted receipt. Potentially affected amount = excess units x PO unit price (taxable value).",
            )
        )
    elif scenario == "quantity_over_ordered":
        ordered = int(po_line["quantity"])
        accepted = int(grn_line["accepted_qty"])
        invoiced = int(inv_line["quantity"])
        difference = invoiced - ordered
        affected = money_str(Decimal(difference) * Decimal(po_line["unit_price"]))
        findings.append(
            _finding(
                "quantity_exceeds_ordered",
                "quantity_mismatch",
                line_refs=refs,
                compared_values={
                    "ordered_qty": str(ordered),
                    "accepted_qty": str(accepted),
                    "invoiced_qty": str(invoiced),
                    "difference": str(difference),
                },
                affected_amount=affected,
                note="Invoice quantity exceeds the PO ordered quantity. Potentially affected amount = excess units x PO unit price (taxable value).",
            )
        )
    elif scenario == "unit_price_mismatch":
        po_price = Decimal(po_line["unit_price"])
        inv_price = Decimal(inv_line["unit_price"])
        difference = inv_price - po_price
        invoiced = int(inv_line["quantity"])
        affected = money_str(difference * Decimal(invoiced))
        findings.append(
            _finding(
                "unit_price_mismatch",
                "price_mismatch",
                line_refs=refs,
                compared_values={
                    "po_unit_price": po_line["unit_price"],
                    "invoice_unit_price": inv_line["unit_price"],
                    "difference_per_unit": money_str(difference),
                    "invoiced_qty": str(invoiced),
                },
                affected_amount=affected,
                note="Invoice unit price is higher than the agreed PO unit price. Potentially affected amount = price difference x invoiced quantity (taxable value).",
            )
        )
    else:
        raise ValueError(f"Unhandled scenario in findings: {scenario}")

    return findings


def build_ground_truth(spec: dict) -> dict:
    """Build the expected-result record for one transaction specification."""
    txn_id = spec["transaction_id"]
    expected_documents = {}
    expected_files = []
    for doc_key in DOC_KEYS:
        doc = spec["documents"][doc_key]
        if not doc.get("present"):
            expected_documents[doc_key] = {
                "present": False,
                "doc_type": DOC_TYPE_NAMES[doc_key],
                "file": None,
            }
            continue
        file_name = _pdf_name(txn_id, doc_key)
        expected_files.append(file_name)
        expected_documents[doc_key] = {
            "present": True,
            "doc_type": DOC_TYPE_NAMES[doc_key],
            "file": file_name,
            "template": doc["template"],
            "document_number": doc["number"],
            "document_date": doc["date"],
            "stated_total": doc["stated_totals"]["total"],
            "correct_total": doc["correct_totals"]["total"],
            "has_declared_total_fault": doc.get("totals_fault") is not None,
        }

    notes = [spec["scenario_description"]]
    if spec["scenario"] == "arithmetic_total_error":
        notes.append("Intentional arithmetic fault: the invoice stated total is higher than the correctly recomputed total.")
    if spec["scenario"] == "duplicate_invoice" and spec.get("scenario_variant") == "duplicate_copy":
        notes.append(f"Potential duplicate of the invoice in {spec['duplicate_of']}. No quantity, price or arithmetic findings are expected.")
    if spec["scenario"] == "missing_document":
        notes.append("One required document is missing on purpose. Reconciliation stops at status Incomplete and no line-level findings are expected.")
    if spec["scenario"] == "description_variation":
        notes.append("The invoice line has no SKU and uses alternative wording for the same product. A fuzzy description match is expected.")
    if spec["scenario"] == "row_order_different":
        notes.append("GRN and invoice rows are reversed compared with the PO. Matches must use keys, not row position.")
    if spec["scenario"] == "incompatible_units":
        notes.append("The invoice unit is not compatible with the PO/GRN unit. The finding requires human review and has no computed amount.")

    return {
        "schema_version": 1,
        "generator_seed": spec["seed"],
        "transaction_id": txn_id,
        "scenario": spec["scenario"],
        "scenario_variant": spec.get("scenario_variant"),
        "dataset_split": spec["dataset_split"],
        "expected_reconciliation_status": _expected_status(spec),
        "expected_files": sorted(expected_files),
        "expected_documents": expected_documents,
        "expected_header_fields": _expected_header_fields(spec),
        "expected_line_items": _expected_line_items(spec),
        "expected_line_matches": _expected_line_matches(spec),
        "expected_findings": _build_findings(spec),
        "injected_faults": copy.deepcopy(spec["injected_faults"]),
        "duplicate_of": spec.get("duplicate_of"),
        "notes": notes,
    }


# --- Writing output ----------------------------------------------------------

class SpecConflictError(RuntimeError):
    """Raised when existing spec files differ from the deterministic plan."""


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _scenario_counts(specs: list[dict]) -> dict:
    counts = {}
    for spec in specs:
        counts[spec["scenario"]] = counts.get(spec["scenario"], 0) + 1
    return counts


def _distribution(specs: list[dict], seed: int, pdf_count: int) -> dict:
    split_counts = {"train": 0, "test": 0}
    template_counts = {key: {"A": 0, "B": 0, "C": 0} for key in DOC_KEYS}
    missing = []
    for spec in specs:
        split_counts[spec["dataset_split"]] += 1
        for doc_key in DOC_KEYS:
            doc = spec["documents"][doc_key]
            if doc.get("present"):
                template_counts[doc_key][doc["template"]] += 1
            else:
                missing.append({"transaction_id": spec["transaction_id"], "missing_document": doc_key})
    return {
        "seed": seed,
        "total_sets": len(specs),
        "scenario_counts": _scenario_counts(specs),
        "scenario_descriptions": SCENARIO_DESCRIPTIONS,
        "scenario_plan": [
            {"transaction_id": f"TXN-{txn_no:04d}", "scenario": scenario, "variant": variant, "split": _split_for(txn_no)}
            for txn_no, scenario, variant in SCENARIO_PLAN
        ],
        "split_counts": split_counts,
        "held_out_transaction_ids": [f"TXN-{n:04d}" for n in sorted(HELD_OUT_TXNS)],
        "template_counts_by_doc_type": template_counts,
        "pdf_count": pdf_count,
        "expected_primary_pdfs_if_all_present": len(specs) * 3,
        "missing_documents": missing,
    }


def generate_all(root=None, seed: int = SEED, force: bool = False) -> dict:
    """Generate specs, PDFs and ground truth under <root>/samples."""
    root_path = Path(root) if root is not None else PROJECT_ROOT
    samples_dir = root_path / "samples"
    specs_dir = samples_dir / "specs"
    out_dir = samples_dir / "demo_clean"
    gt_dir = samples_dir / "ground_truth"
    for directory in (specs_dir, out_dir, gt_dir):
        directory.mkdir(parents=True, exist_ok=True)

    specs = build_specs(seed)
    spec_names = {f"{spec['transaction_id'].lower().replace('-', '_')}.json": spec for spec in specs}

    # Refuse to overwrite conflicting specs unless --force is given.
    conflicts = []
    for name, spec in spec_names.items():
        path = specs_dir / name
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                existing = None
            if existing != spec:
                conflicts.append(name)
    for path in specs_dir.glob("txn_*.json"):
        if path.name not in spec_names:
            conflicts.append(path.name)
    if conflicts and not force:
        raise SpecConflictError(
            "Existing sample specs differ from the deterministic plan: "
            + ", ".join(sorted(conflicts))
            + ". Re-run with --force to replace the generated sample files."
        )
    if force:
        for path in specs_dir.glob("txn_*.json"):
            if path.name not in spec_names:
                path.unlink()

    # Only generator-managed files are removed from output folders.
    for path in out_dir.glob("txn_*.pdf"):
        path.unlink()
    for path in gt_dir.glob("txn_*.json"):
        path.unlink()

    pdf_count = 0
    for name, spec in spec_names.items():
        _write_json(specs_dir / name, spec)
        for doc_key in DOC_KEYS:
            pdf_path = out_dir / _pdf_name(spec["transaction_id"], doc_key)
            if render_document_pdf(spec, doc_key, pdf_path):
                pdf_count += 1
        gt_name = name
        _write_json(gt_dir / gt_name, build_ground_truth(spec))

    distribution = _distribution(specs, seed, pdf_count)
    _write_json(specs_dir / "distribution.json", distribution)

    return {
        "seed": seed,
        "specs_dir": str(specs_dir),
        "demo_clean_dir": str(out_dir),
        "ground_truth_dir": str(gt_dir),
        "spec_count": len(specs),
        "pdf_count": pdf_count,
        "ground_truth_count": len(specs),
        "scenario_counts": distribution["scenario_counts"],
        "split_counts": distribution["split_counts"],
        "intentional_arithmetic_faults": sum(
            1 for spec in specs if spec["scenario"] == "arithmetic_total_error"
        ),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate the LedgerLens synthetic sample dataset.")
    parser.add_argument("--root", default=None, help="Project root (defaults to the folder above tools/).")
    parser.add_argument("--seed", type=int, default=SEED, help="Fixed random seed.")
    parser.add_argument("--force", action="store_true", help="Replace generated files even if existing specs differ.")
    args = parser.parse_args(argv)
    try:
        summary = generate_all(root=args.root, seed=args.seed, force=args.force)
    except SpecConflictError as exc:
        print(f"ERROR: {exc}")
        return 2
    print(f"Seed: {summary['seed']}")
    print(f"Transaction specs: {summary['spec_count']}")
    print(f"PDF documents: {summary['pdf_count']}")
    print(f"Ground-truth files: {summary['ground_truth_count']}")
    print(f"Dataset split: {summary['split_counts']}")
    print("Scenario counts:")
    for scenario, count in summary["scenario_counts"].items():
        print(f"  {scenario}: {count}")
    print(f"Intentional invoice arithmetic faults: {summary['intentional_arithmetic_faults']}")
    print(f"Specs written to: {summary['specs_dir']}")
    print(f"PDFs written to: {summary['demo_clean_dir']}")
    print(f"Ground truth written to: {summary['ground_truth_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
