"""What a person tells us about a claim, read by the model from free words.

Code finds every figure in the message and numbers it. The model only says what each one stands for,
so it cannot invent, change or drop an amount. Code then adds up and decides, as always.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from claimulator.conversation import understanding as rules
from claimulator.knowledge.terms import find_treatment
from claimulator.money import AMOUNT, parse_amount
from claimulator.reasoning import prompts
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.runtime import LocalModel, ModelError, Progress

_N = r"(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_TIME = re.compile(
    rf"(?<![\d,.])\b(?:(?P<nth>first|second|third|fourth|fifth|sixth|1st|2nd|3rd|[4-9]th)\s+(?:policy\s+)?year"
    rf"|{_N}(?:\s+and\s+(?:a\s+)?half)?[\s-]*(?:(?:full|whole|complete)\s+)?"
    r"(?P<unit>days?|nights?|weeks?|months?|mths?|years?|yrs?|hours?|hrs?)\b(?:\s+and\s+(?:a\s+)?half\b)?(?:\s+(?:and\s+)?\d{1,2}\s+(?:months?|mths?)\b)?)",
    re.IGNORECASE,
)
_A_PRICE = re.compile(r"(?:\b(?:per|each|every|a)|/|\bfor each)\s*$", re.IGNORECASE)
_PERCENT = re.compile(r"\d{1,3}(?:\.\d+)?\s*(?:%|per ?cent)", re.IGNORECASE)
_EACH = re.compile(  # "two stents 45,000 each", "10 sessions at 600 each"
    rf"\b(?P<n>\d{{1,2}}|two|three|four|five|six|seven|eight|nine|ten)\s+(?:[a-z]+\s+){{1,4}}(?:₹|rs\.?)?\s*{AMOUNT.pattern}\s*"
    r"(?:each|apiece|per (?:unit|session|visit|piece|bottle|sitting))\b",
    re.IGNORECASE,
)
_A_READING = re.compile(
    r"\b(?:bp|sugar|fever|pressure|weigh\w*|bmi|pulse|count)\b[^.,;\d]{0,25}$", re.I
)
_WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


@dataclass(frozen=True, slots=True)
class Figure:
    text: str  # as written, on one line
    kind: str  # "money", "time" or "percent"
    value: int  # paise, days or percent
    start: int
    end: int


@dataclass(slots=True)
class Told:
    """The facts of one message."""

    wants: str = "other"  # "amount", "covered" or "other"
    treatment: str | None = None
    illness: str = ""  # in the model's words
    charges: dict[Head, int] = field(default_factory=dict)
    days: dict[Head, int] = field(default_factory=dict)
    total: int = 0
    figures: dict[str, int] = field(default_factory=dict)  # sum insured, deductible and so on
    situation: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    # Costs outside the stay: the amount, "before" or "after", and how many days from it, if told.
    outside: list[tuple[int, str, int]] = field(default_factory=list)
    # Prices for one day that count once, because the message does not say for how many days.
    one_day: set[Head] = field(default_factory=set)
    instead: tuple[int, int] | None = None  # "5,800, not 4,800": the wrong amount and the right one


def figures_in(message: str) -> list[Figure]:
    """Every amount, share and length of time, in order."""
    found: list[Figure] = []

    def free(start: int, end: int) -> bool:
        return all(end <= f.start or start >= f.end for f in found)

    for m in _PERCENT.finditer(message):
        found.append(Figure(m[0], "percent", int(float(re.sub(r"[^\d.]", "", m[0]))), *m.span()))
    for m in _TIME.finditer(message):
        if _A_PRICE.search(message[: m.start()]) or re.match(r"an?\s+(?:day|night)\b", m[0], re.I):
            continue  # "4,000 a day"
        if days := _days(m):
            found.append(Figure(m[0], "time", days, *m.span()))
    for m in _EACH.finditer(message):
        count = int(m["n"]) if m["n"].isdigit() else _WORDS.index(m["n"].lower()) + 1
        if free(*m.span()) and (one := parse_amount(message[m.start("number") : m.end()])):
            found.append(Figure(m[0], "money", count * one, *m.span()))
    for m in AMOUNT.finditer(message):
        amount = parse_amount(m[0]) or 0
        named = m["sign"] or m["unit"] or amount >= 10_000
        around = message[max(0, m.start("number") - 2) : m.end() + 2]
        if re.search(r"^\d/|/\d$", around):  # a date or the number of a policy
            continue
        if amount < 100_000 and _A_READING.search(message[: m.start("number")]):
            continue  # "BP shot up to 220"
        if amount and named and free(m.start("number"), m.end()):
            found.append(Figure(m[0].strip(), "money", amount, m.start("number"), m.end()))
    return sorted(found, key=lambda f: f.start)


_ONE_DAY = re.compile(
    r"\s*(?:rs\.?|rupees?|/-)?\s*(?:(?:per|a|each|every)\s+|/\s?)(?:day|night)\b|\s*daily\b|\s*for each of\b",
    re.I,
)


_TIMES_N = re.compile(r"\s*[x×*]\s*(\d{1,2})\b(?![,.]?\d)(?!\s*(?:days?|nights?)\b)", re.I)


def _like_a_cover(paise: int) -> bool:
    """Policies are sold with round sums, from ₹50,000."""
    return paise >= 5_000_000 and paise % 2_500_000 == 0


def _days(match: re.Match[str]) -> int:
    if nth := match["nth"]:
        order = ("first", "second", "third", "fourth", "fifth", "sixth")
        number = int(nth[0]) if nth[0].isdigit() else order.index(nth.lower()) + 1
        return round((number - 1) * 365.25)  # nothing for the first year, which may have just begun
    if match["unit"].lower().startswith("h"):
        return 1 if (read_number(match[0]) or 0) >= 24 else 0
    text = re.sub(
        r"\b(?:nights?|mths?)\b",
        lambda m: "day" if m[0][0] in "nN" else "month",
        match[0],
        flags=re.I,
    )
    return rules.in_days(re.sub(r"\b(?:full|whole|complete)\s+", "", text, flags=re.I)) or 0


def read_number(text: str) -> float | None:
    found = re.match(r"\d+(?:\.\d+)?", text)
    if found:
        return float(found[0])
    word = text.split()[0].lower() if text.split() else ""
    return _WORDS.index(word) + 1 if word in _WORDS else None


_HEADS = {
    "doctor_or_surgeon": Head.DOCTOR, "surgery_or_theatre": Head.THEATRE, "nursing": Head.NURSING,
    "medicines": Head.MEDICINES, "tests": Head.DIAGNOSTICS, "implant": Head.IMPLANTS,
    "ambulance": Head.AMBULANCE, "non_medical_items": Head.NON_MEDICAL, "other_charge": Head.OTHER,
    "room_whole_stay": Head.ROOM, "icu_whole_stay": Head.ICU,
}  # fmt: skip
_FACTS = {
    "sum_insured": "sum_insured", "insurer_paid_earlier": "cover_used", "cover_left": "cover_left",
    "deductible": "deductible",
}  # fmt: skip


# Where a label's value goes as it is.
_PLAIN: dict[str, tuple[str, Any]] = {
    **{role: ("figures", fact) for role, fact in _FACTS.items()},
    "co_payment": ("figures", "copay"),
    "room_limit": ("options", "room_limit"),
    "time_with_the_policy": ("situation", "days_covered"),
    "days_in_room": ("days", Head.ROOM),
    "days_in_icu": ("days", Head.ICU),
}


def tell(
    model: LocalModel, message: str, earlier: str = "", progress: Progress | None = None
) -> Told | None:
    """The facts in the message, or None when the model gave nothing that can be used."""
    found = figures_in(message)
    marked, at = "", 0
    for number, figure in enumerate(found, start=1):
        marked += (
            f"{message[at : figure.start]}[{number}: {message[figure.start : figure.end].strip()}]"
        )
        at = figure.end
    marked += message[at:]
    request = (
        f"Earlier message: {earlier}\n\nMessage: {marked}" if earlier else f"Message: {marked}"
    )
    try:
        reply = model.ask(
            prompts.READ_MESSAGE, request, prompts.message_schema(message, [(f.kind, f.text, _like_a_cover(f.value)) for f in found]), 80 + 24 * len(found), slot=1, progress=progress,
        )  # fmt: skip
        said = json.loads(reply.text)
    except (ModelError, json.JSONDecodeError):
        return None
    if progress:
        progress.note("read the message", said=said)
    return _told(message, found, said)


_WHOLE = re.compile(
    r"\bbills?\b|\btotal\b|\beverything\b|\baltogether\b|\bin all\b|\boverall\b|\binclu\w+|\bkul\b",
    re.I,
)
_ON_TOP = re.compile(
    r"\bextra\b|\bseparate(?:ly)?\b|\balag\b|\boutside the\b|\bnot in\b|\bbesides\b|\bapart from\b|\bon top\b",
    re.I,
)
_NO_EXTRAS = re.compile(
    r"\b(?:no|not|without|any|nothing)\b[^.;,]{0,20}\bextra\b|\bextra (?:riders?|covers?|benefits?|premium|cost)\b",
    re.I,
)
_PER_DAY = re.compile(
    r"\b(?:per|a|each|every)\s+(?:day|night)\b|/\s?(?:day|night)\b|\bdaily\b|@|\bat\s*(?:₹|rs\.?)?\s*$|(?:\d|days?|nights?)\s*[x×]",
    re.I,
)


def _around(message: str, figure: Figure, ends: str) -> tuple[int, int]:
    """Where the part of the message that holds this figure begins and ends."""
    before = [m.end() for m in re.finditer(ends, message[: figure.start])]
    after = re.search(ends, message[figure.end :])
    return (before[-1] if before else 0), (figure.end + after.start() if after else len(message))


_EARLIER = re.compile(
    r"\bused up\b|\bclaims?\b[^.;]{0,40}\b(?:took|used|ate|paid out|cost)\b|\balready (?:paid|settled|claimed)\b",
    re.I,
)
_A_DOCTOR = re.compile(r"\b(?:surgeons?|doctors?|anaesthetists?)\b", re.I)
_THEATRE = re.compile(r"\b(?:surgery|operation|theatre|ot)\b", re.I)
_TAKEN_BACK = re.compile(r"\b(?:not|instead of|rather than)\s+(?:₹|rs\.?)?\s*$", re.I)
_SHARE = re.compile(r"\bco-?\s?pay|\bshare\b|\bmyself\b|\bbear\b|\bi pay\b", re.I)
_AFTER = re.compile(r"\b(?:after|later|follow|post|since)", re.I)


def _distance(message: str, found: list[Figure], figure: Figure) -> tuple[str, int]:
    """Whether a cost came before or after the stay, and how many days from it. 0 when it is not told."""
    start, end = _around(message, figure, r"[.;,\n]\s|\band\b")
    if not re.search(r"[a-z]{4}", message[figure.end : end] + message[start : figure.start], re.I):
        start, end = _around(message, figure, r"[.;\n]\s")
    part = message[start:end]
    times = [f.value for f in found if f.kind == "time" and start <= f.start < end]
    return ("after" if _AFTER.search(part) else "before"), (max(times) if times else 0)


def _comes_on_top(message: str, figure: Figure) -> bool:
    """Whether a charge is not in the total: "bill 80,000, and 4,000 extra for the ambulance"."""
    start, end = _around(message, figure, r"[.;,\n]\s|\band\b")
    if _ON_TOP.search(_NO_EXTRAS.sub("", message[start:end])):
        return True
    start, _ = _around(message, figure, r"[.;\n]\s")
    ahead = _NO_EXTRAS.sub("", message[start : figure.start])
    named = [m.end() for m in _ON_TOP.finditer(ahead)]
    within = [
        m.end() for m in re.finditer(r"\binclu\w+|\bof (?:which|this|that|it)\b", ahead, re.I)
    ]
    return bool(named) and (not within or within[-1] < named[-1])


def _checked(
    message: str, found: list[Figure], figure: Figure, role: str, several: bool
) -> tuple[str, bool]:
    """The label after a look at the words around the figure, and whether it is a price for one day."""
    start, end = _around(message, figure, r"[.;\n]\s")
    sentence = message[start:end]
    for_one_day = (
        bool(_ONE_DAY.match(message, figure.end))
        or bool(re.match(r"\W*(?:per day|daily|each day)\b", sentence, re.I))
        or any(m.start() < figure.start < m.end() for m in rules.A_ROOM_AT.finditer(message))
    )
    if _TAKEN_BACK.search(message[: figure.start]) or re.match(
        r"\s*nahin?\b", message[figure.end :], re.I
    ):  # "they were 5,800, not 4,800"
        return "not_used", False
    if role == "whole_bill" and _EARLIER.search(
        sentence
    ):  # "Papa's claim in June used up 6,50,000"
        return "insurer_paid_earlier", False
    if role == "whole_bill" and several:
        before = max((f.end for f in found if f.end <= figure.start), default=0)
        beside = message[max(before, start) : figure.end + 25]
        if not _WHOLE.search(re.sub(r"\bbill\s*:\s*(?=[a-z])", "", beside, flags=re.I)):
            role = "other_charge"  # the first of several charges, and no sum of them
    if role in ("room_for_one_day", "icu_for_one_day"):
        near = message[max(start, figure.start - 25) : figure.end + 25]
        ahead = message[start : figure.start]
        for_one_day = for_one_day or bool(_PER_DAY.search(near) or _PER_DAY.search(ahead))
        role = "room_whole_stay" if role[0] == "r" else "icu_whole_stay"
    clause = message[slice(*_around(message, figure, r"[.;,\n]\s|\band\b"))]
    if role == "surgery_or_theatre" and _A_DOCTOR.search(clause) and not _THEATRE.search(clause):
        role = "doctor_or_surgeon"  # some policies limit the fees of doctors on their own
    if role in _HEADS and rules.NOT_IN_THE_STAY.search(clause):
        role = "before_or_after_the_stay"
    near = message[max(0, figure.start - 40) : figure.end + 40]
    if role == "co_payment" and not _SHARE.search(near):
        role = "not_used"  # "40% burns"
    return role, for_one_day


def _told(message: str, found: list[Figure], said: Mapping[str, Any]) -> Told:
    told = Told(wants=said["wants"], illness=said["illness"])
    told.treatment = find_treatment(said["illness"]) or find_treatment(message)
    roles = [said[f"{number}: {figure.text}"] for number, figure in enumerate(found, start=1)]
    parts = {*_HEADS, "room_for_one_day", "icu_for_one_day"}
    several = any(role in parts for role in roles)
    daily: list[tuple[Head, Figure]] = []
    outside = stay = on_top = 0
    last: Figure | None = None
    for figure, role in zip(found, roles, strict=True):
        value = figure.value
        role, for_one_day = _checked(message, found, figure, role, several)
        if last and _TAKEN_BACK.search(message[: figure.start]) and last.kind == "money":
            told.instead = (value, last.value)
        last = figure
        if role in _HEADS and (times := _TIMES_N.match(message, figure.end)):
            if _HEADS[role] in (Head.ROOM, Head.ICU):  # "room 5,000 x 6"
                told.days[_HEADS[role]] = int(times[1])
                for_one_day = True
            else:  # "visits 800 x 5"
                value, for_one_day = value * int(times[1]), False
        if role == "whole_bill":
            told.total = max(told.total, value)
        elif role in _HEADS and for_one_day:
            daily.append((_HEADS[role], figure))
        elif role in _HEADS:
            told.charges[_HEADS[role]] = told.charges.get(_HEADS[role], 0) + value
            on_top += value if _comes_on_top(message, figure) else 0
        elif role == "before_or_after_the_stay":
            told.charges[Head.MEDICINES] = told.charges.get(Head.MEDICINES, 0) + value
            outside += value
            told.outside.append((value, *_distance(message, found, figure)))
        elif role in _PLAIN:
            facts, name = _PLAIN[role]
            getattr(told, facts)[name] = value
        elif role == "days_in_hospital":
            stay = max(stay, value)
    _add_daily(told, message, found, daily, stay)
    listed = sum(told.charges.values()) - outside
    if told.total > listed - on_top:
        told.charges[Head.OTHER] = told.charges.get(Head.OTHER, 0) + told.total - (listed - on_top)
    if stay:
        told.situation["stay"] = "full"
    told.options |= {
        k: v for k, v in rules.read_own_covers(message).items() if k not in told.options
    }
    return told


def _add_daily(
    told: Told, message: str, found: list[Figure], daily: list[tuple[Head, Figure]], stay: int
) -> None:
    """A price for one day counts for the days beside it, else for the days of the stay."""
    for head, figure in daily:
        start, end = _around(message, figure, r"[.;,\n]\s")
        beside = [
            f.value for f in found if f.kind == "time" and start <= f.start < end and f.value < 200
        ]
        whole = told.days.get(head) or (beside[0] if beside else 0)
        if not whole and stay:
            whole = max(1, stay - told.days.get(Head.ICU, 0)) if head is Head.ROOM else stay
        whole = whole or sum(told.days.values())
        if not whole:
            told.one_day.add(head)
            whole = 1
        if head in (Head.ROOM, Head.ICU) and (stay or beside or head in told.days):
            told.days[head] = whole
        told.charges[head] = told.charges.get(head, 0) + figure.value * whole


def by_rules(message: str, stay_days: Mapping[Head, int | None] | None = None) -> Told:
    """The same facts, read with fixed rules alone."""
    charges, days = rules.read_charges(message, stay_days)
    told = Told(charges=charges, days=days, total=rules.read_total(message) or 0)
    told.figures = rules.read_figures(message)
    told.situation = rules.read_situation(message)
    if (time := rules.read_time_covered(message)) is not None:
        told.situation["days_covered"] = time
    told.options = rules.read_own_covers(message)
    told.treatment = find_treatment(message)
    found = figures_in(message)
    for figure in found:
        clause = message[slice(*_around(message, figure, r"[.;,\n]\s|\band\b"))]
        if (
            figure.kind == "money"
            and rules.NOT_IN_THE_STAY.search(clause)
            and figure.value in charges.values()
        ):
            told.outside.append((figure.value, *_distance(message, found, figure)))
    return told


def together(message: str, ruled: Told, read: Told) -> Told:
    """The model's labels for the figures, and the rules for what was said in plain words. The rules know
    nothing of a figure they did not understand, and the model says something about each."""
    situation = ruled.situation | read.situation
    if (time := ruled.situation.get("days_covered")) and _agrees(message, time):
        situation["days_covered"] = time
    return Told(
        read.wants, read.treatment or ruled.treatment, read.illness, read.charges, read.days, read.total,
        read.figures, situation, ruled.options | read.options, read.outside, read.one_day, read.instead,
    )  # fmt: skip


def _agrees(message: str, days: int) -> bool:
    """The rules worked out a time that stands in no single figure, such as 2 years less 2 months."""
    return all(
        abs(figure.value - days) > 3 for figure in figures_in(message) if figure.kind == "time"
    )
