"""Read dates and lengths of time as people in India write them."""

import re
from calendar import monthrange
from datetime import date, timedelta

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DATE = re.compile(
    r"\b(?P<y1>\d{4})-(?P<m1>\d{1,2})-(?P<d1>\d{1,2})\b"
    r"|\b(?P<d2>\d{1,2})[/.-](?P<m2>\d{1,2})[/.-](?P<y2>\d{4})\b"
    rf"|\b(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?[\s-]*(?P<m3>{'|'.join(_MONTHS)})[a-z]*\.?,?[\s-]*(?P<y3>\d{{4}})\b"
    rf"|\b(?P<m4>{'|'.join(_MONTHS)})[a-z]*\.?\s*(?P<d4>\d{{1,2}})(?:st|nd|rd|th)?,?\s*(?P<y4>\d{{4}})\b",
    re.IGNORECASE,
)
_NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]  # fmt: skip
_NUMBER = re.compile(rf"\b(?:{'|'.join(_NUMBERS)})\b")


def read_dates(text: str) -> list[date]:
    """Indian order: day, month, year. Also accepts year-month-day."""
    found = []
    for match in _DATE.finditer(text):
        year, month, day = next(
            (match[f"y{n}"], match[f"m{n}"], match[f"d{n}"]) for n in range(1, 5) if match[f"y{n}"]
        )
        number = int(month) if month.isdigit() else _MONTHS.index(month.lower()) + 1
        try:
            found.append(date(int(year), number, int(day)))
        except ValueError:  # such as 31/02/2024
            continue
    return found


def read_date(text: str) -> date | None:
    return next(iter(read_dates(text)), None)


def later(start: date, number: int, unit: str) -> date:
    """The day some "days", "weeks", "months" or "years" after another (before it when negative)."""
    if unit[:3] in ("day", "wee"):
        return start + timedelta(days=number * (7 if unit[0] == "w" else 1))
    months = start.year * 12 + start.month - 1 + number * (12 if unit[0] == "y" else 1)
    year, month = months // 12, months % 12 + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def in_other_units(text: str) -> list[str]:
    """ "6 days are 144 hours", for each time in a text. A policy counts in hours or months, people
    count in days or years, and the model compared 6 with 72."""
    text = _NUMBER.sub(lambda m: str(_NUMBERS.index(m[0]) + 1), text.lower())
    out = []
    for digits, unit in re.findall(
        r"(?<![\d.,])(\d{1,3})[\s-]+(?:full |complete )?(hour|day|week|year)s?\b", text
    ):
        number = int(digits)
        times, other = {"hour": (1 / 24, "days"), "day": (24, "hours"), "week": (7, "days"), "year": (12, "months")}[unit]  # fmt: skip
        amount = number * times
        if number and amount >= 1 and amount == int(amount) and not (unit == "day" and number > 14):
            out.append(f"{number} {unit}{'s' if number > 1 else ''} = {int(amount)} {other}")
    return list(dict.fromkeys(out))


def read_duration(text: str) -> int | None:
    """Days in "2 years", "18 months", "1.5 years" or "10 days"."""
    total = 0.0
    found = False
    text = re.sub(r"\bhalf an? year\b", "182 days", text.lower())
    text = _NUMBER.sub(lambda m: str(_NUMBERS.index(m[0]) + 1), text)
    text = re.sub(r"\ban? (?=year|month|week)", "1 ", text)
    for number, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(year|yr|month|week|day)", text):
        days = {"year": 365.25, "yr": 365.25, "month": 30.4375, "week": 7}.get(unit, 1)
        total += float(number) * days
        found = True
    return int(total) if found else None
