"""Exact rupee amounts as integer paise, with Indian digit grouping."""

import re
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

_UNITS = {
    "hundred": 100,
    "k": 1_000,
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "l": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "cr": 10_000_000,
}
_NUMBER = r"\d(?:[\d,]*\d)?(?:\.\d+)?"
AMOUNT = re.compile(
    rf"(?P<sign>₹|rs\.?|inr)?\s*(?<!\d)(?<!\d,)(?P<number>{_NUMBER})\s*"
    r"(?P<unit>hundred|k|thousand|lakhs?|lacs?|l|crores?|cr)?(?![\w%])",
    re.IGNORECASE,
)


def rupees(amount: int | str | Decimal) -> int:
    """Convert rupees to paise."""
    return int((Decimal(amount) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def round_paise(amount: Fraction) -> int:
    """Round to a whole paisa, halves away from zero. Amounts are never negative here."""
    return int(amount + Fraction(1, 2))


def parse_amount(text: str) -> int | None:
    """Read the first amount in `text`, such as "₹2,00,000", "Rs. 5 lakh" or "10k"."""
    match = AMOUNT.search(text)
    if not match or len(match["number"]) > 24:  # a long row of digits is an account or a code
        return None
    return _to_paise(match)


def _to_paise(match: re.Match[str]) -> int:
    value = Decimal(match["number"].replace(",", ""))
    return rupees(value * _UNITS.get((match["unit"] or "").lower(), 1))


def format_rupees(paise: int) -> str:
    """Format paise as ₹12,34,567 or ₹12,34,567.50."""
    sign = "-" if paise < 0 else ""
    whole, rest = divmod(abs(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join([*groups, tail])
    return f"{sign}₹{text}" + (f".{rest:02d}" if rest else "")
