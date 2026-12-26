"""What a sentence of the policy means for this person, worked out by code before the model reads it.

"1% of the sum insured" is ₹4,000 for one person and ₹10,000 for another. "24 months" are over for one and
not for the other. The model often has the right sentence in view and gets this last step wrong. So the
line that it reads carries the result. Anything that code cannot read for certain gets no remark.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from claimulator.dates import read_duration
from claimulator.knowledge.clauses import Clause, Kind, cells_of, names_columns
from claimulator.money import AMOUNT, format_rupees, parse_amount
from claimulator.reasoning.sums import paid_days, shares

LAKH = 10_000_000  # paise


@dataclass(frozen=True, slots=True)
class Person:
    """What the message and the chat say about the person who asks."""

    question: str = ""
    sum_insured: int | None = None  # paise
    covered: tuple[int, int] | None = None  # days since the cover began, at least and at most
    ages: tuple[int, ...] = ()
    plan: str = ""  # the plan that belongs to this sum insured, by the policy's own table

    @property
    def known(self) -> list[str]:
        if not self.plan or self.sum_insured is None:
            return []
        return [f"With a sum insured of {format_rupees(self.sum_insured)} they have {self.plan}."]


def read_person(question: str, clauses: Iterable[Clause], sum_insured: int | None) -> Person:
    plan = plan_for(clauses, sum_insured) if sum_insured else ""
    return Person(question, sum_insured, time_covered(question), _ages(question), plan)


def remark(clause: Clause, text: str, person: Person) -> str:
    """The remark beside one line, or nothing."""
    said = [*_shares(text, person.sum_insured), *_in_age(text, _the_age(text, person))]
    said += _daily(text, clause.text, person)
    said += _other_plan(text, person)
    if (
        _PAID_FIRST.search(person.question)
        and _CASHLESS.search(text)
        and "reimburs" not in text.lower()
    ):
        said.append("this is paid only cashless, so what they paid first is NOT paid back")
    if clause.kind is Kind.WAITING or _WAITS.search(text):
        said += _waited(text, person.covered)
    return f" [FOR THIS PERSON: {'; '.join(dict.fromkeys(said))}]" if said else ""


def settles_no(lines: Iterable[tuple[Clause, str]], person: Person) -> bool:
    """Whether code itself found that a condition of these lines is not met, and none that is."""
    said = " ".join(
        remark(clause, text, person) or remark(clause, _wait_above(clause, text), person)
        for clause, text in lines
    )
    return (
        bool(re.search(r"\bare NOT over\b|\bis NOT (?:for|paid)\b", said))
        and "are over" not in said
    )


def _wait_above(clause: Clause, text: str) -> str:
    """ "Waiting period of 36 months:" stands above "d) Joint replacement surgery"."""
    place = clause.text.find(text)
    if clause.kind is not Kind.WAITING or place < 0:
        return ""
    above = [line for line in clause.text[:place].split("\n") if _TIME.search(line)]
    return above[-1] if above and _WAITS.search(above[-1]) else ""


# --- Shares of the sum insured --------------------------------------------------------------------

_CAP = re.compile(
    r"\b(?:max\w*|exceed\w*|up\s?to|cap\w*|subject\s+to|or)\b[^%₹\d]{0,40}"
    r"((?:₹|rs\.?|inr)?\s*\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?)?)(?!\s*(?:%|days?|months?|years?|hours?|per ?cent))",
    re.IGNORECASE,
)


def _shares(text: str, sum_insured: int | None) -> Iterator[str]:
    if not sum_insured or re.search(r"\b(?:higher|greater)\b", text, re.IGNORECASE):
        return
    for percent, base in shares(text):
        if base != "cover" or float(percent) >= 100:
            continue
        share = round(sum_insured * float(percent) / 100)
        written = rf"(?<![\d.]){re.escape(percent)}\s*(?:%|per\s?cent)"
        found = re.search(written, text, re.IGNORECASE)
        assert found  # noqa: S101 - `shares` has just read it there
        if len(re.findall(written, text, re.IGNORECASE)) > 1 and re.search(
            r"(?:₹|rs\.?)\s*\d", text, re.I
        ):
            continue  # one row for several plans, each with a cap of its own
        if re.search(r"(?:₹|rs\.?|inr)\s*[\d,]+[^.;|%]{0,25}\bor\s*$", text[: found.start()], re.I):
            continue  # "Rs. 5,000 or 1% of the sum insured": which one counts is said elsewhere
        rest = re.split(r"\d+(?:\.\d+)?\s*%|;", text[found.end() : found.end() + 160])[0]
        cap = _CAP.search(rest)
        most = parse_amount(cap[1]) if cap else None
        if (
            most is not None and most < 10_000
        ):  # "1, 2 or 3 lakh" and other figures that are no limit
            return
        line = f"{percent}% is {format_rupees(share)}"
        if most is not None and most < share:
            line += f", but the most is {format_rupees(most)}, so {format_rupees(most)} counts"
        yield line


_ONLY_PLANS = re.compile(
    r"\b(?:applicable|available|payable|covered|offered|valid)\s+(?:only\s*)?(?:in|for|under|to|with)\b"
    r"(?P<names>[^.;()]{0,60}?)\b(?:plans?|variants?)\b(?P<only>\s+only)?",
    re.IGNORECASE,
)
_OWN_PLAN = re.compile(r"\b([A-Z][a-z]+)\s+(?:plan|variant)\b|\b(?:plan|variant)\s+([A-Z][a-z]+)\b")


_PAID_FIRST = re.compile(
    r"\bpa(?:y|id)\b[^.?!]{0,30}\b(?:myself|ourselves|himself|herself|first)\b|\bmoney back\b|\breimburse"
    r"|\b(?:get|claim) (?:it|this|that) back\b",
    re.IGNORECASE,
)
_CASHLESS = re.compile(
    r"\bon (?:a )?cashless(?: facility)? basis\b|\bonly (?:on|through|as) (?:a )?cashless\b",
    re.IGNORECASE,
)


def _own_plan(person: Person) -> str:
    found = _OWN_PLAN.search(person.plan) or _OWN_PLAN.search(person.question)
    return (found[1] or found[2]) if found else ""


def _other_plan(text: str, person: Person) -> Iterator[str]:
    """ "Applicable only in Diamond and Platinum Plan", for a person who has the Gold plan."""
    mine = _own_plan(person)
    if not mine:
        return
    if re.search(
        rf"\bnot (?:applicable|available|covered|payable) (?:in|for|under|to) (?:the )?{mine}\b",
        text,
        re.I,
    ):
        yield f"this is NOT for their {mine} plan"
        return
    found = _ONLY_PLANS.search(text)
    if not found or not (found["only"] or "only" in found[0].lower()):
        return
    names = set(re.findall(r"\b[a-z]{4,}\b", found["names"].lower())) - {"only", "sum", "insured"}
    if (
        names
        and mine.lower() not in names
        and not names & {"this", "that", "their", "your", "same"}
    ):
        yield f"this is NOT for their {mine} plan"


def _daily(text: str, clause: str, person: Person) -> Iterator[str]:
    """ "₹1,000 a day" for a stay of five days, less the days that the clause leaves out."""
    if not (_A_DAY.search(text) and _CASH.search(text)) or _CHOICES.search(text):
        return
    rates = {
        amount
        for match in AMOUNT.finditer(text)
        if (match["sign"] or match["unit"])
        and (amount := parse_amount(match[0]))
        and (_own_plan(person) or _A_DAY.match(text[match.end() :].lstrip(" /-.")))
    }
    days = paid_days(person.question, clause)
    mine = _own_plan(person)
    if len(rates) > 1 and mine:  # "silver Rs.500/-, gold Rs.1000/- and platinum Rs.2000/-"
        own = re.search(rf"\b{mine}\b[^\d,;]{{0,20}}(\d[\d,]*)", text, re.IGNORECASE)
        rates = {parse_amount(own[1]) or 0} if own else rates
    if len(rates) == 1 and days:
        rate = min(rates)
        yield f"{days} paid days × {format_rupees(rate)} is {format_rupees(days * rate)}"


_CASH = re.compile(r"\b(?:cash|allowance)\b", re.IGNORECASE)
_CHOICES = re.compile(r"%|\d\s*/\s*(?:rs\.?|₹)?\s*\d|\bdeductible\b", re.IGNORECASE)
_A_DAY = re.compile(r"\b(?:per|a|each|every)\s+(?:\w+\s+)?day\b|\bdaily\b", re.IGNORECASE)


# --- Waiting periods ------------------------------------------------------------------------------

_WAITS = re.compile(
    r"\bwaiting\s+period|\buntil\s+the\s+expiry|\bcontinuous(?:ly)?\b[^.]{0,30}\b(?:cover\w*|renew\w*|insur\w*)",
    re.IGNORECASE,
)
_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "thirty": 30, "ninety": 90,
    "twelve": 12, "twenty four": 24, "thirty six": 36, "forty eight": 48,
}  # fmt: skip
_TIME = re.compile(
    rf"\b(\d{{1,3}}|{'|'.join(w.replace(' ', r'[\s-]') for w in sorted(_WORDS, key=len, reverse=True))})"
    r"(?:\s*\(\s*(?:\d+|[a-z -]+)\s*\))?[\s-]*(days?|months?|years?)\b"
    r"(?!\W+(?:\w+\W+){0,2}(?:prior|before|preceding|of\s+age|old|from\s+the\s+date\s+of\s+disc))",
    re.IGNORECASE,
)
_POLICY = r"(?:policy|insurance|insured|cover(?:ed|age)?|plan|joined)"
_SPAN = r"((?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?:\s+and\s+a\s+half)?[\s-]+(?:days?|weeks?|months?|years?))"
_SOME = r"(?:(?:only|now|about|just|over|nearly|almost|already)\s+)*"
_COVERED = (
    # "I bought this policy 14 months ago", "I joined 8 months ago"
    re.compile(
        rf"\b(?:bought|took|taken|joined|started|purchased|got)\b[^.?!]{{0,60}}?{_SPAN}\s+(?:ago|back)\b",
        re.I,
    ),
    # "the policy is only 7 months old". "He is insured and is 62 years old" tells an age.
    re.compile(rf"\b(?:policy|cover|insurance|plan)\s+is\s+{_SOME}{_SPAN}\s+old\b", re.I),
    # "we have had the policy for 3 years", "insured for two years"
    re.compile(
        r"\b(?:have|had|has|held|been|running|run|insured|covered|with|since)\b"
        rf"(?:(?!\b(?:pays?|paid|claim|cover for|old|stay|admitted|hospital)\b)[^.?!;\d]){{0,45}}?\b(?:for|since)\s+{_SOME}{_SPAN}"
        r"\b(?!\s+(?:in\s+(?:the\s+|a\s+)?hospital|before|of\s+age|after|deductible|old|each|every))",
        re.I,
    ),
    # "after 4 years with this policy", "my 2 year old policy"
    re.compile(
        rf"\b{_SPAN}\s+(?:with|of|in|on|under)\s+(?:this\s+|the\s+|my\s+|our\s+)?(?:continuous\s+)?{_POLICY}\b",
        re.I,
    ),
    re.compile(rf"\b{_SPAN}\s+old\s+{_POLICY}\b", re.I),
    # "policy 18 months old", "policy 5 years", "had the policy 26 months"
    re.compile(
        rf"\bpolicy\s+{_SOME}{_SPAN}\b(?!\s+(?:term|ago|before))(?!(?:\W+\w+){{0,2}}\W+wait)", re.I
    ),
)
_NTH = re.compile(  # "in my third year", "2nd year of the policy"
    r"\bin (?:my|our|the|its) (?P<a>first|second|third|fourth|fifth|sixth|1st|2nd|3rd|[4-6]th) (?:policy )?year\b"
    r"|\b(?P<b>first|second|third|fourth|fifth|sixth|1st|2nd|3rd|[4-6]th) year (?:of|with|on|under|in) (?:the |this |my |our )?policy\b",
    re.I,
)
_ORDER = ["first", "second", "third", "fourth", "fifth", "sixth"]


def time_covered(question: str) -> tuple[int, int] | None:
    if nth := _NTH.search(question):
        word = (nth["a"] or nth["b"]).lower()
        years = int(word[0]) - 1 if word[0].isdigit() else _ORDER.index(word)
        return round(years * 365.25), round((years + 1) * 365.25) - 1
    for number, pattern in enumerate(_COVERED):
        if found := pattern.search(question):
            sentence = _around(question, found)
            if number in (0, 2) and not re.search(rf"\b{_POLICY}\b", sentence, re.I):
                continue  # "He got ill two days ago"
            if re.search(r"\bbought\b[^.?!]*\bfor\b", sentence, re.I) and number:
                continue  # "I bought it for three years" says how long it will run
            half = 183 if "half" in found[1].lower() else 0
            days = (
                read_duration(re.sub(r"\band\s+a\s+half\b", "", found[1], flags=re.I)) or 0
            ) + half
            return (days, days) if days else None
    return None


def _around(text: str, found: re.Match[str]) -> str:
    start = max(text.rfind(mark, 0, found.start()) for mark in ".?!") + 1
    ends = [at for mark in ".?!" if (at := text.find(mark, found.end())) >= 0]
    return text[start : min(ends, default=len(text))]


def _waited(text: str, covered: tuple[int, int] | None) -> Iterator[str]:
    if not covered:
        return
    least, most = covered
    since = _in_words(least) if least == most else f"{_in_words(least)} to {_in_words(most)}"
    for match in list(_TIME.finditer(text))[:3]:
        word = re.sub(r"[\s-]+", " ", match[1].lower())
        number = _WORDS.get(word) or (int(word) if word.isdigit() else 0)
        unit = match[2].lower()
        days = number * (365.25 if unit[0] == "y" else 30.4375 if unit[0] == "m" else 1)
        time = f"{number} {unit.rstrip('s')}{'s' if number != 1 else ''}"
        if not days:
            continue
        if most < days * 0.97:
            yield f"covered for {since}, so {time} are NOT over"
        elif least > days * 1.03:
            yield f"covered for {since}, so {time} are over"


def _in_words(days: int) -> str:
    if days < 60:
        return f"{days} days"
    months = round(days / 30.4375)
    return f"{months} months"


# --- Ages -----------------------------------------------------------------------------------------

_AGE = re.compile(
    r"\b(\d{2})(?:\s+years?\s+old|\s+years?\s+of\s+age|-year-old)\b"
    r"|\b(?:aged?|is|was|am|turned|turns)\s+(?:now\s+|only\s+|just\s+|already\s+)?(\d{2})\b(?!\s*(?:%|[,.]\d|lakhs?|lacs?|crores?|days?|months?|weeks?|hours?|thousand|k\b|per))",
    re.IGNORECASE,
)
_AGE_RANGE = re.compile(
    r"\b(\d{2})\s*(?:years?)?\s*(?:to|and|-|–)\s*(\d{2})\s*(?:years?|yrs?)\b", re.IGNORECASE
)
_AGE_FROM = re.compile(
    r"\b(?P<word>above|over|older\s+than|more\s+than|exceeding|below|under|less\s+than|younger\s+than)\s+"
    r"(?:the\s+age\s+of\s+)?(?P<a>\d{2})\s*(?:years?|yrs?)\b"
    r"|\b(?P<b>\d{2})\s*(?:years?|yrs?)\s+(?:of\s+age\s+)?(?:and|or)\s+(?P<more>above|older|over|more)\b",
    re.IGNORECASE,
)


def _ages(question: str) -> tuple[int, ...]:
    found = [int(a or b) for a, b in _AGE.findall(question)]
    return tuple(dict.fromkeys(age for age in found if 18 <= age <= 100))


_JOINED_AT = re.compile(  # "she was 67 when we first put her on this policy", "insured since he was 50"
    r"\b(?:was|at|aged?)\s+(\d{2})\s+when\b[^.?!]{0,40}\b(?:first|joined|took|bought|put|started|entered|enrolled)\b"
    r"|\bsince\s+(?:he|she|i|they)\s+(?:was|were)\s+(\d{2})\b|\bjoined\b[^.?!\d]{0,20}\bat\s+(\d{2})\b",
    re.IGNORECASE,
)
_AT_ENTRY = re.compile(
    r"\bentry\b|\binception\b|\bfor the first time\b|\bfirst (?:covered|insured|enrolled)\b",
    re.IGNORECASE,
)


def _the_age(text: str, person: Person) -> tuple[int, ...]:
    """Some rules look at the age when the cover began, and others at the age today."""
    joined = _JOINED_AT.search(person.question)
    if not joined:
        return person.ages
    entry = int(next(filter(None, joined.groups())))
    if _AT_ENTRY.search(text):
        return (entry,)
    return tuple(age for age in person.ages if age != entry)


def _in_age(text: str, ages: Sequence[int]) -> Iterator[str]:
    if not ages or not re.search(r"\bage|\byears?\b", text, re.IGNORECASE):
        return
    tests: list[tuple[str, int, int]] = []
    for match in _AGE_RANGE.finditer(text):
        tests.append((match[0], int(match[1]), int(match[2])))
    for match in _AGE_FROM.finditer(text):
        if match["b"]:
            tests.append((match[0], int(match["b"]), 200))
        elif match["word"].lower().split()[0] in ("above", "over", "older", "more", "exceeding"):
            tests.append((match[0], int(match["a"]) + 1, 200))
        else:
            tests.append((match[0], 0, int(match["a"]) - 1))
    for words, low, high in tests[:3]:
        for age in ages:
            verdict = "is" if low <= age <= high else "is NOT"
            yield f"{age} {verdict} in “{' '.join(words.split())}”"


# --- Bands of the sum insured, and the plan they belong to ------------------------------------------

_UNIT = r"(?:lakhs?|lacs?|l\b|crores?|cr\b)"
_FIGURE = re.compile(rf"(\d+(?:,\d+)*(?:\.\d+)?)\s*({_UNIT})?", re.IGNORECASE)
_UP_TO = re.compile(r"^\W*(?:up\s?to|below|under|less\s+than|<=?|till)", re.IGNORECASE)
_FROM = re.compile(
    r"^\W*(?:above|over|more\s+than|>=?|from)|(?:and|&)\s*(?:above|more)|\babove\s*$|\bonwards",
    re.IGNORECASE,
)


def in_band(cell: str, amount: int, hint: str = "") -> bool | None:
    """Whether a sum insured belongs to a cell such as "Up to Rs. 5 Lakhs", "10 Lakhs & Above" or
    "Rs.6,7,8,9 & 10 lakh". None when the cell is no such band."""
    lowered = cell.lower().replace("₹", " ").strip()
    if re.search(r"%|\bper\b|\bday|\bmonth|\byear|\bdeductible", lowered) or len(cell) > 90:
        return None
    if not re.search(_UNIT, lowered) and not re.search(_UNIT, hint, re.IGNORECASE):
        return None
    if re.sub(rf"{_UNIT}|rs\.?|inr|up\s?to|below|under|less|than|above|over|more|from|for|and|to|till|onwards|si\b|sum insured|base|basic|[\d\s,./&<>=()*:–-]", "", lowered):  # fmt: skip
        return None  # other words stand here, so this is a rule and no band
    # "Rs. 1, 2,3,4 & 5 lakh": the unit behind the last figure counts for those before it.
    listed = re.sub(r"(?<=\d),(?=\s*\d{1,2}(?:\D|$))", " ", lowered)
    figures: list[int] = []
    unit = ""
    for number, own in reversed(_FIGURE.findall(listed)):
        unit = own or unit or ("lakh" if re.search(_UNIT, hint, re.IGNORECASE) else "")
        value = float(number.replace(",", ""))
        if unit and value < 10_000:
            value *= 10_000_000 if unit.startswith("c") else 100_000
        figures.append(round(value * 100))
    figures.reverse()
    if not figures or any(f < LAKH // 4 for f in figures):
        return None
    if _UP_TO.search(lowered) and len(figures) == 1:
        strict = bool(re.match(r"^\W*(?:below|under|less|<(?!=))", lowered))
        return amount < figures[0] if strict else amount <= figures[0]
    if len(figures) == 1 and _FROM.search(lowered):
        strict = bool(re.match(r"^\W*(?:above|over|more|>(?!=))", lowered))
        return amount > figures[0] if strict else amount >= figures[0]
    if len(figures) == 2 and re.search(r"\bto\b|\d\s*(?:lakhs?|lacs?|l|crores?)?\s*[-–]", lowered):
        above = bool(re.match(r"^\W*(?:above|over|more)", lowered))
        return (amount > figures[0] if above else amount >= figures[0]) and amount <= figures[1]
    return amount in figures


def own_column(cells: Sequence[str], amount: int) -> tuple[int, set[int]] | None:
    """In a row such as "Sum Insured | 1 to 5 lakh | 6 to 10 lakh": the one cell that holds the amount,
    and all cells that are such bands."""
    first = next(
        (cell for cell in cells if cell and not re.fullmatch(r"\W*[ivx\d]+\W*", cell, re.I)), ""
    )
    if not re.search(r"\bsum\s+insured\b|\bSI\b", first, re.IGNORECASE):
        return None
    bands = {
        n: held
        for n, cell in enumerate(cells)
        if cell and cell != first and (held := in_band(cell, amount, first)) is not None
    }
    mine = [n for n, held in bands.items() if held]
    return (mine[0], set(bands)) if len(mine) == 1 and len(bands) > 1 else None


def named_column(titles: Sequence[str], question: str) -> tuple[int, set[int]] | None:
    """The column of the plan that the question names: "Gold" among "Silver | Gold | Platinum"."""
    asked = question.lower()
    names = {
        n: title.lower().strip(" *:")
        for n, title in enumerate(titles)
        if n and title and len(title.split()) <= 4 and not _NO_PLAN.search(title)
    }
    words = {
        n: set(re.findall(r"[a-z]{3,}|\d+", name)) - {"plan", "variant"}
        for n, name in names.items()
    }
    mine = []
    for n, name in names.items():
        others = set().union(*(w for m, w in words.items() if m != n))
        own = {w for w in words[n] - others if not w.isdigit()}
        if re.search(rf"\b{re.escape(name)}\b", asked) or any(
            re.search(rf"\b{w}\b", asked) for w in own
        ):
            mine.append(n)
    return (mine[0], set(names)) if len(mine) == 1 and len(names) > 1 else None


_NO_PLAN = re.compile(
    r"\b(?:benefits?|limits?|cover\w*|description|remarks?|notes?|amount|days?|sum|insured|treatments?|disease"
    r"|conditions?|items?|particulars|waiting|period|expenses|payable|company|name|age)\b",
    re.IGNORECASE,
)
_PLAN_NAME = re.compile(r"[A-Za-z-]{2,20}(?: [A-Za-z-]{2,20}){0,2}")  # no figure can hide in a name
_PLANS = re.compile(
    r"\b([A-Z][A-Za-z]+)\s+Plan\b[\s:–-]*(?:Sum\s+Insured\s*)?(?:of\s+)?up\s?to\s*(?:Rs\.?|INR|₹)?\s*"
    r"(\d+(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?))",
    re.IGNORECASE,
)


def plan_for(clauses: Iterable[Clause], amount: int) -> str:
    """ "Silver Plan up to Rs. 5 lacs, Gold Plan up to Rs. 10 lakhs": the plan of this sum insured. Empty
    when the policy does not say it, or says it in two ways."""
    names: set[str] = set()
    for clause in clauses:
        plans = [(name, parse_amount(most) or 0) for name, most in _PLANS.findall(clause.text)]
        if len(plans) > 1 and [m for _, m in plans] == sorted({m for _, m in plans}):
            names |= {next((f"the {n.title()} plan" for n, most in plans if amount <= most), "")}
        columns = list(clause.columns)
        for row in (cells_of(line) for line in clause.text.split("\n") if " |" in line):
            own = own_column(row, amount) if len(row) == len(columns) else None
            if own is None and names_columns(row):
                columns = row
            elif own:
                title = columns[own[0]].strip(" *:")
                if _PLAN_NAME.fullmatch(title) and not _NO_PLAN.search(title):
                    name = title.title() if title.isupper() else title
                    names.add(f"the {re.sub(r' plan$', '', name, flags=re.I)} plan")
    names.discard("")
    return names.pop() if len(names) == 1 else ""
