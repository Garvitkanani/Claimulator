"""Read the main terms of a policy that has no checked rule pack.

Only the wording that the regulator prescribes is read, by patterns. Nothing here ever marks a policy
as checked.
"""

import re
from collections.abc import Sequence
from dataclasses import replace

from claimulator.documents.model import Document
from claimulator.knowledge.clauses import Clause, Kind
from claimulator.knowledge.packs import find_uins
from claimulator.knowledge.terms import (
    Evidence,
    PolicyRules,
    Status,
    Term,
    WaitRule,
    treatments,
)

_N = r"(?:[a-z][a-z -]*\(\s*)?(\d+)(?:\s*\([a-z -]+\)|\s*\))?"  # "36", "thirty six (36)"
# The regulator prescribes this wording, so a pattern reads it more safely than a model.
_STANDARD: dict[str, tuple[str, str, str]] = {
    "initial_wait": (
        r"treatment of any illness\s+within\s+" + _N + r"\s*days\s+from\s+the\s+first\s+policy",
        "days",
        "Illness in the first {n} days is not covered. Accidents are.",
    ),
    "pre_existing_wait": (
        r"pre-?\s?existing\s+disease[^.]{0,120}?excluded\s+until\s+the\s+expiry\s+of\s+"
        + _N
        + r"\s*months",
        "months",
        "Conditions you already had are covered after {n} months.",
    ),
    "specific_wait": (
        r"listed\s+conditions[^.]{0,120}?excluded\s+until\s+the\s+expiry\s+of\s+"
        + _N
        + r"\s*months",
        "months",
        "Listed treatments are covered after {n} months, unless an accident caused them.",
    ),
    "min_hours": (
        r"minimum\s+period\s+of\s+(\d+)\s+consecutive",
        "hours",
        "A stay of at least {n} hours is needed, except for day care treatment.",
    ),
    "copay": (  # the wording that every Arogya Sanjeevani policy has to use
        r"co-?payment\s+of\s+(\d+)\s*%\s+applicable\s+to\s+claim\s+amount",
        "percent",
        "You pay {n}% of every claim.",
    ),
}


def read_terms(document: Document, clauses: Sequence[Clause]) -> PolicyRules:
    terms: dict[str, Term] = {}
    definitions = [(c.start, c.end) for c in clauses if c.kind is Kind.DEFINITION]
    for key, (pattern, unit, summary) in _STANDARD.items():
        terms[key] = _standard(document, definitions, key, pattern, unit, summary)
    if document.scanned:
        # OCR can misread a digit, so the person has to name these figures.
        for key in {"room_limit", "icu_limit", "copay"} & terms.keys():
            if terms[key].value:
                terms[key] = replace(terms[key], value={"text": terms[key].summary})
    waits = _waits(document, terms["specific_wait"])
    if waits:
        times = " or ".join(str(rule.months) for rule in waits)
        opening = _LIST_START.search(document.text)
        exempt = bool(opening and _NOT_FOR_ACCIDENTS.search(document.text, opening.start()))
        terms["specific_wait"] = Term(
            "specific_wait",
            Status.STATED,
            {"months": waits[-1].months, "accident_exempt": exempt},
            f"Listed treatments are covered after {times} months"
            + (", unless an accident caused them." if exempt else "."),
            tuple(rule.heading for rule in waits[:2]),
        )
    uins = find_uins(document)
    name = next((line.text for line in document.lines() if 8 < len(line.text) < 90), "Policy")
    return PolicyRules(name, "", uins[0] if uins else "", False, terms, waits)


def _waits(document: Document, term: Term) -> tuple[WaitRule, ...]:
    """The treatments that the waiting list of a policy names, under the months that count there.

    The regulator prescribes how this list starts. "24 months waiting period" inside it changes the
    time for the names that follow. Before such a line the time in the opening sentence counts. If
    that sentence promises a time that no line has, we misread the list and say nothing.
    """
    text = document.text
    if not (start := _LIST_START.search(text)):
        return ()
    columns = _columns(text, start.end())
    listed_from = _line_at(text, columns[0][0])[1] if columns else start.end()
    end = _LIST_END.search(text, listed_from)  # the title row of a table names years as well
    stop = end.start() if end else start.end() + 9000
    headings = [(int(term.value["months"]), start)] if term.known else []
    for found in _LIST_TIME.finditer(text, start.end(), stop):
        headings.append((_in_months(found[1], found[2]), found))
    times = {months for months, _ in headings} | {months for _, months, _ in columns}
    opening = _LIST_OPENING.search(text, start.end())
    promised = {_in_months(n, unit) for n, unit in _TIME.findall(opening[1])} if opening else set()
    if not promised <= times:
        return ()
    listed: dict[int, dict[str, Evidence]] = {}
    for treatment in treatments().values():
        words = "|".join(re.escape(word) for word in (*treatment.words, *treatment.listed_as))
        for found in re.compile(rf"\b(?:{words})s?\b", re.IGNORECASE).finditer(
            text, start.end(), stop
        ):
            line = text.rfind("\n", 0, found.start()) + 1
            column = text.count("|", line, found.start())
            places = [(at, months) for at, months, n in columns if at < line and n == column]
            places += [(h.start(), months) for months, h in headings if h.start() < found.start()]
            above = [months for _, months in sorted(places)]
            item = _LIST_ITEM.split(text[start.end() : found.start()])[-1]
            if above and not _LIST_EXCEPT.search(item):
                after = text.find("\n", found.end())
                proof = _evidence(document, line, after if after >= 0 else len(text))
                listed.setdefault(above[-1], {})[treatment.id] = proof
                break
    places = {months: _line_at(text, at) for at, months, _ in columns}
    places |= {months: heading.span() for months, heading in headings}
    return tuple(
        WaitRule(months, _evidence(document, *place), listed[months])
        for months, place in places.items()
        if months in listed
    )


def _columns(text: str, start: int) -> list[tuple[int, int, int]]:
    """A list in columns: "First Year (12 months) Waiting Period | Two Year (24 months) ...". For each
    column with a time: where its title row stands, the months, and its number in the row."""
    found = []
    for row in re.finditer(r"^.*\|.*$", text[start : start + 4000], re.MULTILINE):
        cells = [_TIME.findall(cell) for cell in row[0].split("|")]
        timed = [(n, cell[-1]) for n, cell in enumerate(cells) if cell]
        if len(timed) > 1 and re.search("wait", row[0], re.IGNORECASE):
            found += [(start + row.start(), _in_months(*time), n) for n, time in timed]
    return found


def _line_at(text: str, start: int) -> tuple[int, int]:
    end = text.find("\n", start)
    return start, end if end >= 0 else len(text)


def _in_months(number: str, unit: str) -> int:
    n = _WORDS.index(number.lower()) + 1 if number.lower() in _WORDS else 0
    n = n or (90 if number.lower() == "ninety" else int(number))
    return (
        n * 12 if unit.lower().startswith("y") else n // 30 if unit.lower().startswith("d") else n
    )


_WORDS = ("one", "two", "three", "four")
_NUMBER = rf"(\d+|{'|'.join(_WORDS)}|ninety)"


_LIST_START = re.compile(
    r"expenses\s+related\s+to\s+the\s+treatment\s+of\s+the\s+(?:following\s+)?listed", re.IGNORECASE
)
_LIST_END = re.compile(  # another exclusion code, the first 30 days, or a second time rule
    r"Excl\W{0,3}(?:0?[13-9]|1\d)\b|^.{0,14}?(?:first\s+)?(?:thirty|30)\W{1,2}days?\s+waiting"
    r"|\b(?:first|consecutive)\b.{0,40}\b(?:years?|annual\s+periods?)\b",
    re.IGNORECASE | re.MULTILINE,
)
_LIST_TIME = re.compile(
    rf"^.{{0,14}}?\b{_NUMBER}\s*(days|months|years?)\s*waiting", re.IGNORECASE | re.MULTILINE
)
_LIST_OPENING = re.compile(r"expiry\s+of\s+([^.]{0,120}?)\bcontinuous", re.IGNORECASE)
_TIME = re.compile(  # each number with the unit that follows it, also in "24/36 months"
    rf"\b{_NUMBER}(?=(?:\W+(?:\d+|{'|'.join(_WORDS)}|and)\b)*\W*(days?|months?|years?))",
    re.IGNORECASE,
)
_LIST_ITEM = re.compile(r"\.\s|\||\n\W?(?:\d+|[a-z]|[ivx]+)[.)]")
_LIST_EXCEPT = re.compile(
    r"\b(?:except|unless|other than|excluding|exception)\b|not\s+be\s*applicable", re.IGNORECASE
)
_NOT_FOR_ACCIDENTS = re.compile(
    r"not\s+be\s*applicable\s+for\s+claims\s+arising\s+due\s+to\s+an?\s+accident", re.IGNORECASE
)


def _standard(
    document: Document,
    definitions: list[tuple[int, int]],
    key: str,
    pattern: str,
    unit: str,
    summary: str,
) -> Term:
    # Every policy has to define hospitalisation as 24 hours, also one that pays from 2 hours.
    matches = [
        m
        for m in re.finditer(pattern, document.text, re.IGNORECASE)
        if not any(start <= m.start() < end for start, end in definitions)
        and not re.search(r"\bmeans\b", document.text[max(0, m.start() - 90) : m.start()])
    ]
    if not matches:
        return Term(key, Status.NOT_STATED)
    evidence = tuple(_evidence(document, m.start(), m.end()) for m in matches[:2])
    values = {int(m[1]) for m in matches}
    if len(values) > 1:
        text = "The policy states different figures: " + ", ".join(map(str, sorted(values)))
        return Term(key, Status.CONFLICTING, {}, f"{text} {unit}.", evidence)
    number = values.pop()
    return Term(key, Status.STATED, {unit: number}, summary.format(n=number), evidence[:1])


def _evidence(document: Document, start: int, end: int) -> Evidence:
    return Evidence(
        document.text[start:end], start, end, document.page_at(start), document=document.id
    )
