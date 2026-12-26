"""Read a hospital bill into charge groups, so that code can work out a claim from it."""

import contextlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

from claimulator.documents.model import Document, Word
from claimulator.money import AMOUNT, parse_amount
from claimulator.reasoning import prompts
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.runtime import LocalModel

_DATES = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|\b\d{1,2}:\d{2}\b")
_TOTAL = re.compile(r"\b(?:grand |bill |gross )?total\b", re.I)
_SKIP = re.compile(r"\b(?:(?:bill|invoice|receipt|policy|reg\w*|uhid|ip|phone|ph|mobile|pin) ?(?:no|number|code|id)?\b[.: ]*\d+|date|sub ?-?total|total|advance|deposit|paid|balance|discount|refund|round|net|gst|tax)\b", re.I)  # fmt: skip


@dataclass(frozen=True, slots=True)
class BillLine:
    text: str
    amount: int  # paise, read by code from the line itself
    head: Head


@dataclass(frozen=True, slots=True)
class ReadBill:
    lines: list[BillLine]
    printed_total: int | None  # lets the person see at once when a line was missed or misread

    @property
    def total(self) -> int:
        return sum(line.amount for line in self.lines)

    def charges(self) -> tuple[dict[Head, int], dict[Head, int]]:
        """Amounts by group, and the days in the room and the ICU."""
        amounts: dict[Head, int] = {}
        days: dict[Head, int] = {}
        for line in self.lines:
            amounts[line.head] = amounts.get(line.head, 0) + line.amount
            if line.head in (Head.ROOM, Head.ICU) and (stay := _days(line)):
                days[line.head] = days.get(line.head, 0) + stay
        return amounts, days


def _days(line: BillLine) -> int | None:
    """In "Room rent 5 6,000 30,000" the 5 is the number of days, because 5 × 6,000 is 30,000."""
    numbers = [parse_amount(m[0]) or 0 for m in AMOUNT.finditer(line.text)]
    for count in numbers:
        days = count // 100
        if 0 < days <= 366 and any(days * rate == line.amount for rate in numbers if rate != count):
            return days
    found = re.search(r"\b(\d{1,3})\s*days?\b", line.text, re.IGNORECASE)
    return int(found[1]) if found else None


def read_bill(document: Document, model: LocalModel | None) -> ReadBill:
    """Code reads the amounts. The model only sorts the lines into groups."""
    lines: list[tuple[str, int]] = []
    total = None
    for row in rows(document):
        text = _DATES.sub(" ", row)
        matches = [m for m in AMOUNT.finditer(text) if len(re.sub(r"\D", "", m[0])) >= 3]
        amount = parse_amount(matches[-1][0]) if matches else None  # the last column
        if not amount or not re.search(r"[A-Za-z]{3}", text):
            continue
        if _TOTAL.search(text):
            total = max(total or 0, amount)
        elif not _SKIP.search(text):
            lines.append((text, amount))
    lines = lines[:80]
    return ReadBill(_grouped(lines, model), total)


def rows(document: Document) -> list[str]:
    """Words grouped into straight rows across the page. A bill's columns belong together."""
    out = []
    for page in range(1, len(document.pages) + 1):
        words = [w for w in document.words if w.box.page == page]
        if not words:
            continue
        height = median(w.box.y1 - w.box.y0 for w in words) or 0.01  # a damaged file may say 0
        # A photo is rarely straight. At the right tilt the words of a row share one height, so
        # they fall into the same narrow band and the bands are fullest.
        tilts = sorted((t / 400 for t in range(-32, 33)), key=abs)
        tilt = max(tilts, key=lambda t: _sharpness(words, t, height * 0.4))
        groups: list[list[Word]] = []
        last = -1.0
        for word in sorted(words, key=lambda w: _level(w, tilt)):
            if not groups or _level(word, tilt) - last > height * 0.4:
                groups.append([])
            groups[-1].append(word)
            last = _level(word, tilt)
        out += [" ".join(w.text for w in sorted(row, key=lambda w: w.box.x0)) for row in groups]
    return out


def _level(word: Word, tilt: float) -> float:
    return (word.box.y0 + word.box.y1) / 2 - tilt * (word.box.x0 + word.box.x1) / 2


def _sharpness(words: list[Word], tilt: float, band: float) -> int:
    return sum(n * n for n in Counter(round(_level(w, tilt) / band) for w in words).values())


# Lines whose words leave no doubt. The model sorts only the others, so most bills need no model.
_SURE = {
    Head.ICU: r"\bicc?u\b|intensive care",
    Head.ROOM: r"\broom\b|\bward\b|\bbed\b",
    Head.DOCTOR: r"\bdoctor|\bsurgeon|\bconsult|\bphysician|an(?:a)?esthe(?:tist|siologist)|\bvisit",
    Head.THEATRE: r"theat(?:re|er)\b|\bo\.?t\.? charges",
    Head.NURSING: r"\bnursing\b",
    Head.MEDICINES: r"\bmedicines?\b|\bpharmacy\b|\bdrugs?\b",
    Head.CONSUMABLES: r"\bconsumables?\b|\bdisposables?\b|\bsyringes?\b",
    Head.IMPLANTS: r"\bimplants?\b|\bstents?\b|\bpacemaker\b|intra-?ocular lens|\biol\b",
    Head.DIAGNOSTICS: r"\blab(?:oratory)?\b|x-?ray|\bscans?\b|patholog|radiolog|ultrasound|\bmri\b|\bct\b"
    r"|\becg\b|\btests?\b|investigation",
    Head.NON_MEDICAL: r"\bkit\b|toiletr|registration|telephone|\bfood\b|\bvisitors?\b|\battendant",
}


# "Operation room" and "Ward boy" are no room rent.
_NO_BED = re.compile(
    r"\b(?:operati\w+(?!\s*theat)|labou?r|recovery|emergency|dressing|procedure|ward boy)\b", re.I
)


def _sure(text: str) -> Head | None:
    if _NO_BED.search(text):
        return None
    heads = [head for head, words in _SURE.items() if re.search(words, text, re.IGNORECASE)]
    return heads[0] if len(heads) == 1 else None


def _grouped(lines: list[tuple[str, int]], model: LocalModel | None) -> list[BillLine]:
    heads = [_sure(text) for text, _ in lines]
    open_lines = [text for (text, _), head in zip(lines, heads, strict=True) if not head]
    groups: dict[int, Head] = {}
    if open_lines and model:
        numbered = "\n".join(f"{i}. {text}" for i, text in enumerate(open_lines, start=1))
        schema = prompts.bill_schema(len(open_lines), [head.value for head in Head])
        reply = model.ask(prompts.READ_BILL, numbered, schema, 1200)
        with contextlib.suppress(json.JSONDecodeError, KeyError, ValueError):
            groups = {i["line"]: Head(i["group"]) for i in json.loads(reply.text)["items"]}
    number = 0
    out = []
    for (text, amount), head in zip(lines, heads, strict=True):
        number += head is None
        out.append(BillLine(text, amount, head or groups.get(number, Head.OTHER)))
    return out


_MOST = re.compile(
    r"\b(?:(?P<n>\d|two|three|four|five) )?(?:biggest|largest|highest|costliest|most expensive|top (?P<top>\d|two|three|four|five)"
    r"|(?P<low>smallest|lowest|cheapest))\b(?: (?P<after>\d|two|three|four|five)\b)?",
    re.IGNORECASE,
)
_COUNT = {"two": 2, "three": 3, "four": 4, "five": 5}


def biggest(document: Document, message: str) -> list[BillLine]:
    """The lines that "the three biggest charges" asks for. A model skips some when it sorts."""
    if not (asked := _MOST.search(message)):
        return []
    number = asked["n"] or asked["top"] or asked["after"] or "1"
    count = _COUNT.get(number.lower()) or int(number)
    lines = read_bill(document, None).lines
    return sorted(lines, key=lambda line: line.amount, reverse=not asked["low"])[:count]


# What a person calls a group of charges, and how bills name them.
_GROUPS = {
    r"medicines?|medication|pharmacy|drugs?": r"\bmedicines?\b|\bpharmac|\bdrugs?\b",
    r"(?:lab(?:oratory)? )?tests?|labs?": r"\btests?\b|\blab|patholog|investigation|diagnos",
    r"scans?|x-?rays?|imaging": r"radiolog|x-?ray|\bscans?\b|ultrasound|\bmri\b|\bct\b|imaging",
    r"doctors?(?: fees?| visits?)?|surgeons?(?: fees?)?": r"doctor|surgeon|consult|physician|visit",
    r"room(?: rent| charges?)?": r"\broom\b",
}


def added_up(document: Document, message: str) -> list[BillLine]:
    """The lines that "add up the medicines and tests" asks for. Empty when we are not certain.

    The model once counted surgical consumables as medicines.
    """
    asked = re.fullmatch(r"\W*(?:please )?add up (.+?)[\s.?!]*", message, re.IGNORECASE)
    if not asked:
        return []
    names = [
        re.sub(r"^(?:all )?(?:the )?", "", name.strip(), flags=re.IGNORECASE)
        for name in re.split(r",|\band\b", asked[1], flags=re.IGNORECASE)
        if name.strip()
    ]
    lines = read_bill(document, None).lines
    found: list[BillLine] = []
    for name in names:
        words = next((w for g, w in _GROUPS.items() if re.fullmatch(g, name, re.I)), None)
        own = [line for line in lines if words and re.search(words, line.text, re.I)]
        if not own:
            return []
        found += [line for line in own if line not in found]
    return found


def label(line: BillLine) -> str:
    """The words of a line without its figures."""
    return re.sub(
        r"\s+",
        " ",
        re.sub(r"[|₹]|\brs\.?|(?<![\w-])[-\d.,/]+(?![\w-])", " ", line.text, flags=re.I),
    ).strip(" .:")
