"""Exact decimal helpers for financial values, dates and document numbers.

Money is stored and compared as decimal strings. Binary floats are rejected.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")
MAX_ABS_DECIMAL = Decimal("1e15")
_MONEY_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{2,3})*|\d+)(?:\.\d+)?$")


def parse_decimal(value, field: str = "value") -> Decimal:
    """Convert a decimal string to Decimal. Reject floats, NaN/Inf, extremes and bad text."""
    if isinstance(value, float):
        raise ValueError(f"{field} must not be a binary float.")
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field} is missing.")
    text = str(value).strip().replace(",", "").replace("%", "").strip()
    if not text:
        raise ValueError(f"{field} is empty.")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{field} is not a valid decimal value.") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be a finite decimal value.")
    if abs(number) > MAX_ABS_DECIMAL:
        raise ValueError(f"{field} exceeds the supported numeric range.")
    exp = number.as_tuple().exponent
    if isinstance(exp, int) and number != 0 and (exp < -100 or exp > 15):
        raise ValueError(f"{field} has an unsupported decimal exponent.")
    return number


def normalize_money(value, field: str = "amount") -> str:
    """Return a plain decimal string rounded half up to 2 places."""
    number = parse_decimal(value, field)
    return f"{number.quantize(TWO_PLACES, rounding=ROUND_HALF_UP):.2f}"


def money_str(number: Decimal) -> str:
    return f"{number.quantize(TWO_PLACES, rounding=ROUND_HALF_UP):.2f}"


def normalize_quantity(value, field: str = "quantity") -> str:
    """Return a plain decimal string for a quantity, for example '37'."""
    number = parse_decimal(value, field)
    text = format(number.normalize(), "f")
    if text in ("-0", ""):
        return "0"
    return text


def normalize_tax_rate(value, field: str = "tax_rate") -> str:
    """Return a decimal rate such as '0.18' from '18%' or '0.18'."""
    if isinstance(value, float):
        raise ValueError(f"{field} must not be a binary float.")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} is empty.")
    if text.endswith("%"):
        rate = parse_decimal(text[:-1], field) / Decimal("100")
    else:
        rate = parse_decimal(text, field)
    return format(rate.normalize(), "f")


def parse_date_dd_mm_yyyy(value: str) -> str | None:
    """Convert DD-MM-YYYY to ISO YYYY-MM-DD. Return None when invalid."""
    text = str(value).strip()
    try:
        parsed = datetime.strptime(text, "%d-%m-%Y").date()
    except (TypeError, ValueError):
        return None
    return parsed.isoformat()


def normalize_document_number(value: str) -> str:
    """Normalise a document number for duplicate lookup (letters and digits only)."""
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def is_plain_money_text(text: str) -> bool:
    """True when the text looks like a printed money value such as 1,25,000.00."""
    return bool(_MONEY_RE.match(text.strip())) and "." in text
