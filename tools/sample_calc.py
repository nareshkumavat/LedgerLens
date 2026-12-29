"""Exact money and GSTIN helpers shared by the LedgerLens sample tools.

All money arithmetic uses decimal.Decimal. Floating point is never used.
This module has no third-party dependencies so it can be tested on its own.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0.00")

# Ruleset v1 default tolerance is zero. Samples use a single 18% GST rate.
DEFAULT_TAX_RATE = Decimal("0.18")

GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _dec(value) -> Decimal:
    """Convert to Decimal, rejecting binary floats for financial values."""
    if isinstance(value, float):
        raise TypeError("Float values are not allowed for money or financial values.")
    return Decimal(str(value))


def money(value) -> Decimal:
    """Return a Decimal rounded to 2 decimal places, half up."""
    return _dec(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def money_str(value) -> str:
    """Return a plain decimal string such as '1250.00'."""
    return f"{money(value):.2f}"


def line_amount(quantity, unit_price) -> Decimal:
    """Line taxable amount = quantity x unit price, rounded to paise."""
    return money(_dec(quantity) * _dec(unit_price))


def line_tax(amount, tax_rate) -> Decimal:
    """Tax for one line = line amount x tax rate, rounded to paise."""
    return money(_dec(amount) * _dec(tax_rate))


def compute_document_totals(lines, tax_mode: str = "cgst_sgst") -> dict:
    """Compute document totals from line dicts with quantity and unit_price.

    Returns decimal strings so values can be stored or compared without floats.
    tax_mode is 'cgst_sgst' (intra-state, 9% + 9%) or 'igst' (inter-state, 18%).
    """
    if tax_mode not in ("cgst_sgst", "igst"):
        raise ValueError(f"Unsupported tax_mode: {tax_mode}")

    subtotal = ZERO
    total_tax = ZERO
    line_rows = []

    for line in lines:
        qty = _dec(line["quantity"])
        price = _dec(line["unit_price"])
        rate = _dec(line["tax_rate"])
        amount = line_amount(qty, price)
        tax = line_tax(amount, rate)
        subtotal += amount
        total_tax += tax
        line_rows.append(
            {
                "line_amount": money_str(amount),
                "line_tax": money_str(tax),
            }
        )

    subtotal = money(subtotal)
    total_tax = money(total_tax)
    total = money(subtotal + total_tax)

    if tax_mode == "igst":
        taxes = {"igst": money_str(total_tax)}
    else:
        cgst = money(total_tax / Decimal("2"))
        sgst = money(total_tax - cgst)
        taxes = {"cgst": money_str(cgst), "sgst": money_str(sgst)}

    return {
        "subtotal": money_str(subtotal),
        "taxes": taxes,
        "total_tax": money_str(total_tax),
        "total": money_str(total),
        "lines": line_rows,
    }


def stated_from_correct(correct_totals: dict, fault: dict | None) -> dict:
    """Return the totals that are printed on the document.

    If fault is None, stated totals equal correct totals.
    A declared total fault changes only the stated total, never the tax lines.
    """
    stated = {
        "subtotal": correct_totals["subtotal"],
        "taxes": dict(correct_totals["taxes"]),
        "total_tax": correct_totals["total_tax"],
        "total": correct_totals["total"],
    }
    if fault is not None:
        if fault.get("field") != "stated_total":
            raise ValueError("Only the 'stated_total' fault is supported.")
        stated["total"] = money_str(fault["stated_value"])
    return stated


def format_inr(value) -> str:
    """Format a Decimal as Indian-grouped text, for example 1,25,000.00."""
    d = money(value)
    sign = "-" if d < 0 else ""
    d = abs(d)
    whole, frac = f"{d:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{sign}{whole}.{frac}"


# --- GSTIN format helpers (fictional test values only) -----------------------

def gstin_check_char(first14: str) -> str:
    """Compute the GSTIN check character using the standard mod-36 method."""
    if len(first14) != 14:
        raise ValueError("GSTIN prefix must have 14 characters.")
    total = 0
    for index, char in enumerate(first14):
        value = GSTIN_ALPHABET.index(char)
        factor = 1 if index % 2 == 0 else 2
        product = value * factor
        total += product // 36 + product % 36
    return GSTIN_ALPHABET[(36 - total % 36) % 36]


def make_gstin(state_code: str, pan: str, entity_code: str = "1") -> str:
    """Build a format-valid, checksummed, fictional GSTIN test value."""
    if len(state_code) != 2 or not state_code.isdigit():
        raise ValueError("State code must be two digits.")
    if len(pan) != 10 or not pan.isalnum():
        raise ValueError("PAN must have 10 letters or digits.")
    prefix = f"{state_code}{pan.upper()}{entity_code}Z"
    return prefix + gstin_check_char(prefix)


def is_valid_gstin_format(gstin: str) -> bool:
    """Check GSTIN shape and checksum. This is not live government verification."""
    if len(gstin) != 15:
        return False
    if not gstin[14].isalnum() or gstin[13] != "Z":
        return False
    if not gstin[:2].isdigit():
        return False
    if any(ch not in GSTIN_ALPHABET for ch in gstin):
        return False
    return gstin[14] == gstin_check_char(gstin[:14])
