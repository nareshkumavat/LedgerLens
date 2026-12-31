"""Exact decimal helpers for financial values, dates and document numbers.

Money is stored and compared as decimal strings. Binary floats are rejected.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")
MAX_ABS_DECIMAL = Decimal("1e15")
_CURRENCY_PREFIX_RE = re.compile(r"^(?:INR|Rs\.?|₹)\s*", re.IGNORECASE)
_STRICT_NUMBER_RE = re.compile(
    r"^[+-]?(?:"
    r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"          # western grouping: 1,234,567.89
    r"|\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?"   # Indian grouping: 1,25,000.00
    r"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"       # plain or scientific ASCII decimal
    r"|\.\d+(?:[eE][+-]?\d+)?"               # leading-dot decimal: .5
    r")$",
    re.ASCII,
)
_MONEY_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{2,3})*|\d+)(?:\.\d+)?$")


def parse_decimal(value, field: str = "value") -> Decimal:
    """Convert a decimal string to Decimal. Reject floats, NaN/Inf, malformed grouping and extremes."""
    if isinstance(value, float):
        raise ValueError(f"{field} must not be a binary float.")
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field} is missing.")
    if isinstance(value, Decimal):
        number = value
    else:
        raw = str(value).strip()
        if not raw:
            raise ValueError(f"{field} is empty.")
        raw = _CURRENCY_PREFIX_RE.sub("", raw).strip()
        # Allow at most one trailing '%' (reject repeated signs like '10%%%').
        if raw.endswith("%"):
            raw = raw[:-1].strip()
        if not raw or not _STRICT_NUMBER_RE.fullmatch(raw):
            raise ValueError(f"{field} is not a valid decimal value.")
        text = raw.replace(",", "")
        try:
            number = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{field} is not a valid decimal value.") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be a finite decimal value.")
    if abs(number) > MAX_ABS_DECIMAL:
        raise ValueError(f"{field} exceeds the supported numeric range.")
    exp = number.as_tuple().exponent
    if isinstance(exp, int) and (exp < -100 or exp > 15):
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


_FLEX_DATE_FORMATS = (
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%Y-%m-%d",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d %B %Y",
    "%d-%B-%Y",
    "%d/%b/%Y",
)


_COMPACT_TEXT_DATE_RE = re.compile(
    r"^(\d{1,2})[\s\-/]*([A-Za-z]{3,9})[\s\-/]*(\d{4})$"
)


def parse_date_flexible(value: str) -> str | None:
    """Convert common Indian and ISO date formats to YYYY-MM-DD.

    Rejects invalid calendar dates (e.g. 31/02/2026) and ambiguous short-year
    strings rather than guessing.
    """
    text = " ".join(str(value or "").strip().split())
    if not text:
        return None
    for fmt in _FLEX_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    match = _COMPACT_TEXT_DATE_RE.fullmatch(text)
    if match:
        rebuilt = f"{match.group(1)} {match.group(2)} {match.group(3)}"
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(rebuilt, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def strip_currency_prefix(text: str) -> str:
    """Strip a single leading INR / Rs. / ₹ prefix when parsing printed amounts."""
    return _CURRENCY_PREFIX_RE.sub("", str(text or "").strip()).strip()


def normalize_document_number(value: str) -> str:
    """Normalise a document number for duplicate lookup (letters and digits only)."""
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def is_plain_money_text(text: str) -> bool:
    """True when the text looks like a printed money value such as 1,25,000.00."""
    cleaned = strip_currency_prefix(text)
    return bool(_MONEY_RE.match(cleaned)) and "." in cleaned
