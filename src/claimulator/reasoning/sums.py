"""Small sums in an answer, worked out again by code.

"2% of my 5 lakh" is ₹10,000, and that figure stands nowhere in the policy. The model often gets it
right. It is shown only when code reaches the same amount, and the page then shows the sum. A
percentage counts only for the figure that the policy names beside it: the sum insured, or the bill.
"""

import re
from collections.abc import Iterator, Sequence

from claimulator.money import AMOUNT, format_rupees, parse_amount, rupees

_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent)", re.IGNORECASE)
_CAPPED = re.compile(  # "1% of the Sum Insured, subject to a maximum of Rs. 15,000"
    r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent)[^%₹\d]{0,60}?\bsum\s+insured\b[^%₹\d]{0,60}?"
    r"\b(?:max\w*|exceed\w*|up\s?to|cap\w*|subject to|or)\b[^%₹\d]{0,30}(₹?\s*\d[\d,]*(?:\s*(?:lakhs?|lacs?))?)",
    re.IGNORECASE,
)
_COVER = re.compile(r"\bsum\s+insured\b|\bSI\b", re.IGNORECASE)
_BILL = re.compile(r"\b(?:claims?|bills?|admissible|expenses|charges)\b", re.IGNORECASE)
_GROWS = re.compile(r"\b(?:bonus|increase\w*|additional)\b", re.IGNORECASE)
_PER_DAY = re.compile(r"\b(?:per|a|each)\s+day\b|\bdaily\b", re.IGNORECASE)
_DAYS = re.compile(r"\b(\d{1,3}) (?:full )?(?:days|nights)\b", re.IGNORECASE)
_HIGHER = re.compile(r"\b(?:higher|greater)\b", re.IGNORECASE)
_HIGHER_OF = re.compile(
    r"\b(?:higher|greater) of\b|\bwhichever is (?:higher|greater)\b", re.IGNORECASE
)
_YEARS = ["two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def worked_out(
    text: str,
    missing: set[str],
    question: str,
    quotes: Sequence[str],
    sum_insured: int | None,
    rules: str = "",
) -> dict[str, str]:
    """For each missing number of the text that code can reach as well: the sum in words. `rules` holds
    the whole clauses, because the days that are left out often stand in another sentence."""
    sums: dict[int, str] = {}
    unsure = (
        set() if _HIGHER_OF.search(text) else _unsure(quotes)
    )  # "the higher of ₹10,000 and ..."
    for quote in quotes:
        for amount, line in _possible(question, quote, unsure, sum_insured, rules or quote):
            sums.setdefault(amount, line)
    prices, stays = _DAILY_PRICE.findall(question), [int(n) for n in _DAYS.findall(question)]
    rates = sorted({amount for price in prices if (amount := parse_amount(price))})
    if rates and stays:  # "3,000 a day is my limit, and 5 days at 4,000 a day are the bill"
        for rate in rates:
            total = rate * min(stays)
            sums.setdefault(
                total, f"{min(stays)} × {format_rupees(rate)} is {format_rupees(total)}"
            )
    for total, line in _late_fees(question, quotes):
        sums.setdefault(total, line)
    if _REST.search(text):  # "they pay ₹4,000, and you pay the remaining ₹2,000"
        limits = {*sums, *(amount for quote in quotes for amount in _amounts(quote))}
        for bill in _amounts(question):
            for limit in limits & set(_amounts(text)):
                if bill != sum_insured and bill > limit:
                    line = f"{format_rupees(bill)} − {format_rupees(limit)} is {format_rupees(bill - limit)}"
                    sums.setdefault(bill - limit, line)
    found: dict[str, str] = {}
    unproven: set[str] = set()
    for match in AMOUNT.finditer(text):
        number = match["number"].replace(",", "")
        if line := sums.get(parse_amount(match[0]) or 0):
            found[number] = line
        else:  # "2 lakh" may be right while "2 days" in the same text is not
            unproven.add(number)
    return {number: found[number] for number in missing & found.keys() - unproven}


_A_DAY_LATE = re.compile(  # a line of the document may end anywhere, so no plain spaces here
    rf"{AMOUNT.pattern}\s+(?:for\s+)?(?:each|every|per|a)\s+day\b", re.IGNORECASE
)
_DAY_OF_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b", re.IGNORECASE)


def _late_fees(question: str, quotes: Sequence[str]) -> Iterator[tuple[int, str]]:
    """ "₹200 for each day after the 10th" for a person who pays on the 20th is 10 times ₹200."""
    paid = [int(day) for day in _DAY_OF_MONTH.findall(question)]
    for quote in quotes:
        due = [int(day) for day in _DAY_OF_MONTH.findall(quote)]
        named = _DAY_OF_MONTH.search(quote)
        rate = _A_DAY_LATE.search(quote)
        if rate and named and len(paid) == len(due) == 1 and paid[0] > due[0]:
            price = parse_amount(quote[rate.start() : rate.end("number")]) or 0
            days = paid[0] - due[0]
            total = format_rupees(price * days)
            yield (
                price * days,
                f"{days} days after the {named[0]} × {format_rupees(price)} is {total}",
            )


_DAILY_PRICE = re.compile(
    r"((?:₹|rs\.?|inr)?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|thousand)?)\s+(?:a|per|each|every) (?:day|night)\b",
    re.I,
)
_REST = re.compile(
    r"\b(?:remaining|rest|difference|balance|yourself|you (?:must |will |have to )?(?:pay|bear))\b",
    re.I,
)


def too_high(text: str, quotes: Sequence[str], sum_insured: int | None) -> str:
    """Why the text gives too much: it names the cap of "1%, at most ₹15,000", but 1% is less."""
    told = _amounts(text)
    if not told:
        return ""
    if wrong := _cap_taken_for_the_share(text, quotes, sum_insured):
        return wrong
    if not sum_insured:
        return _half_a_limit(text, told, quotes)
    # "1%, at most ₹15,000" states the rule. A cap named twice is also given as the result.
    rule = set(_PERCENT.findall(text))
    unsure = _unsure(quotes)
    for quote in quotes:
        for match in _CAPPED.finditer(quote):
            percent, cap = match[1], parse_amount(match[2]) or 0
            share = round(sum_insured * float(percent) / 100)
            skip = unsure if told.count(cap) > 1 else unsure | rule
            if percent not in skip and share < cap and cap in told and share not in told:
                return (
                    f"{percent}% of {format_rupees(sum_insured)} is {format_rupees(share)}."
                    f" That is less than {format_rupees(cap)}, so it is the limit."
                )
    return ""


_IS_THE_SHARE = re.compile(  # "₹1,00,000 per eye, which is 20% of your sum insured"
    rf"{AMOUNT.pattern}[^.;%₹]{{0,40}}?\b(?:which|that|it) (?:is|equals)\s+(?:exactly |about )?"
    r"(?P<percent>\d+(?:\.\d+)?)\s*(?:%|per\s?cent)",
    re.IGNORECASE,
)


def _cap_taken_for_the_share(text: str, quotes: Sequence[str], sum_insured: int | None) -> str:
    """ "20% of the sum insured, at most ₹1,00,000" are two limits, and the lower one counts."""
    for said in _IS_THE_SHARE.finditer(text):
        amount = parse_amount(text[said.start("number") : said.start("percent")]) or 0
        for match in (m for quote in quotes for m in _CAPPED.finditer(quote)):
            percent, cap = match[1], parse_amount(match[2]) or 0
            share = round((sum_insured or 0) * float(percent) / 100)
            if (percent, cap) == (said["percent"], amount) and share != cap:
                return (
                    f"{format_rupees(cap)} is not {percent}% of the sum insured. The limit is"
                    f" {percent}% of the sum insured, and never more than {format_rupees(cap)}."
                )
    return ""


_GET = re.compile(r"\byou(?:'ll| will)? (?:get|receive)\b(?! up to)", re.IGNORECASE)
_CHARGED = re.compile(r"\b(?:charged?|bill|costs?|spent|paid)\b", re.IGNORECASE)


def more_than_the_bill(text: str, question: str, sum_insured: int | None) -> str:
    """ "You will get ₹5 lakh" for a bill of ₹4 lakh: a limit was taken for the payment."""
    bills = [amount for amount in _amounts(question) if amount != sum_insured]
    said = _GET.search(text)
    if (
        not said
        or not bills
        or not _CHARGED.search(question)
        or _PER_DAY.search(question)
        or "premium" in question.lower()
    ):
        return ""
    promised = _amounts(text[said.end() : said.end() + 30])[:1]
    if promised and promised[0] > sum(bills):
        return f"Nobody gets more than the bill. That was {format_rupees(sum(bills))}."
    return ""


_RULES = re.compile(
    r";|\band\b(?!\s+(?:is |are )?(?:subject|max|not|limited|up\s?to))", re.IGNORECASE
)
_AT_MOST = re.compile(r"\b(?:max|exceed|subject to|whichever is (?:lower|less))", re.IGNORECASE)


def _half_a_limit(text: str, told: Sequence[int], quotes: Sequence[str]) -> str:
    """ "20% of the sum insured, at most ₹50,000" is not "₹50,000" for a person with 1 lakh."""
    for quote in (part for q in quotes for part in _RULES.split(q)):
        parts = [percent for percent, base in shares(quote) if base == "cover"]
        if (
            parts
            and _AT_MOST.search(quote)
            and not _PERCENT.search(text)
            and set(told) & set(_amounts(quote))
        ):
            return f"The limit is also {parts[0]}% of the sum insured. Name both."
    return ""


def shares(quote: str) -> Iterator[tuple[str, str]]:
    """Each percentage, and what it is a part of: "cover" or "bill". Anything else is left out."""
    for match in _PERCENT.finditer(quote):
        after = quote[match.end() : match.end() + 70]
        cover, bill = _COVER.search(after), _BILL.search(after)
        if cover and not (bill and bill.start() < cover.start()):
            yield match[1], "cover"
        elif bill:
            yield match[1], "bill"
        elif _COVER.search(quote[max(0, match.start() - 40) : match.start()]):
            yield match[1], "cover"  # "We will increase Your Base Sum Insured by 50%"


def _unsure(quotes: Sequence[str]) -> set[str]:
    """ "1% or a single room, whichever is higher": the share is not the limit, in no table row."""
    return {p for quote in quotes if _HIGHER.search(quote) for p in _PERCENT.findall(quote)}


def _possible(
    question: str, quote: str, unsure: set[str], sum_insured: int | None, rules: str
) -> Iterator[tuple[int, str]]:
    limits = _amounts(quote)
    bills = [amount for amount in _amounts(question) if amount != sum_insured]
    for percent, base in shares(quote):
        for whole in ([sum_insured] if sum_insured else []) if base == "cover" else bills:
            share = round(whole * float(percent) / 100)
            if percent in unsure or any(limit < share for limit in limits):
                continue  # "2%, at most ₹5,000": the share alone would be too much
            of = f"{percent}% of {format_rupees(whole)} is {format_rupees(share)}"
            yield share, of
            if base == "bill":
                yield whole - share, f"{of}, which leaves {format_rupees(whole - share)}"
            elif _GROWS.search(quote):
                yield whole + share, f"{of}, and together that is {format_rupees(whole + share)}"
    days = paid_days(question, rules)
    if days and _PER_DAY.search(quote):
        for rate in limits:
            if all(rate <= amount for amount in bills):  # a cheaper room is paid as it is
                yield rate * days, f"{days} × {format_rupees(rate)} is {format_rupees(rate * days)}"


_SKIPPED = re.compile(  # "from the 3rd day", "in excess of 24 hours", "a deductible of 2 days"
    r"\b(?:deductible of|in excess of|excess of|after|beyond|excluding|except) (?:the )?(?:first )?"
    r"(\d{1,2}|one|two|three) (?:consecutive |continuous |completed )?(days?|hours)\b",
    re.IGNORECASE,
)
_FROM_DAY = re.compile(  # "from the 4th day till the 10th day"
    r"\bfrom (?:the )?(\d{1,2})(?:st|nd|rd|th) day(?:\s+(?:till|to|until|upto|up to)\s+(?:the )?(\d{1,3})"
    r"(?:st|nd|rd|th) day)?",
    re.IGNORECASE,
)
_MOST_DAYS = re.compile(
    r"\b(?:max\w*|up\s?to|not exceeding|limited to)(?: (?:of|a|for|period))* (\d{1,3}) "
    r"(?:consecutive |continuous )?days\b",
    re.IGNORECASE,
)


def paid_days(question: str, quote: str) -> int:
    """The days of the stay that a daily amount is paid for. 0 when the message names no single stay."""
    stays = set(_DAYS.findall(question))
    if len(stays) != 1:
        return 0
    days = int(min(stays))
    if span := _FROM_DAY.search(quote):
        last = min(days, int(span[2])) if span[2] else days
        return max(0, last - int(span[1]) + 1)
    for number, unit in _SKIPPED.findall(quote)[:1]:
        skipped = {"one": 1, "two": 2, "three": 3}.get(number.lower()) or int(number)
        days -= skipped // 24 if unit.lower() == "hours" else skipped
    if most := _MOST_DAYS.search(quote):
        days = min(days, int(most[1]))
    return max(0, days)


def days_left(text: str, missing: set[str], question: str, quotes: Sequence[str]) -> set[str]:
    """The "4 days" that a stay of 14 days runs past a limit of 10."""
    said = {int(n) for n in _DAYS.findall(question)}
    ruled = {int(n) for quote in quotes for n in _DAYS.findall(quote)}
    over = {str(stay - limit) for stay in said for limit in ruled if stay > limit}
    counts = {
        number
        for part in re.split(r"[.;]\s", text)
        if re.search(
            r"\b(?:more|beyond|extra|remaining|rest|other|last|not (?:paid|covered)|yourself)\b",
            part,
            re.I,
        )
        for number in re.findall(r"\b(\d{1,3})(?=(?: \w+){0,2} (?:days|nights)\b)", part)
    }
    return missing & over & counts


_YEAR = re.compile(r"(?:19|20)\d\d")  # "the Transplantation of Human Organs Act 1994"


_PRICE = re.compile(r"\b(?:costs?|charged?|paid|pays?)(?: me| us)?\s*$", re.IGNORECASE)


def _amounts(text: str) -> list[int]:
    """Rupee amounts, without counts such as "4 days"."""
    return [
        amount
        for match in AMOUNT.finditer(text)
        if (amount := parse_amount(match[0]))
        and (
            match["sign"]
            or match["unit"]
            or amount >= rupees(1000)
            or _PRICE.search(text[: match.start("number")])
        )
        and not _YEAR.fullmatch(match[0].strip())
    ]


def bonus_steps(
    text: str, missing: set[str], question: str, quotes: Sequence[str]
) -> dict[str, str]:
    """ "5% for each claim-free year" after four such years is 20%, and 15% when it falls by one step."""
    found: dict[str, str] = {}
    years = {int(n) for n in re.findall(r"\b(\d{1,2}) (?:\w+ )?years?\b", question)}
    years |= {
        n for n, word in enumerate(_YEARS, 2) if re.search(rf"\b{word} years\b", question, re.I)
    }
    for quote in quotes:
        if len(years) != 1 or not re.search(
            r"\bclaim[\s-]*free\b|\bno claim", quote, re.IGNORECASE
        ):
            continue
        rates = [float(rate) for rate in _PERCENT.findall(quote)]
        if not rates:
            continue
        step, count = min(rates), min(years)
        top = max(rates) if len(rates) > 1 else 100
        grown = min(step * count, top)
        for value, line in (
            (grown, f"{count} × {step:g}% is {grown:g}%"),
            (grown - step, f"{grown:g}% − {step:g}% is {grown - step:g}%"),
        ):
            if f"{value:g}" in missing and re.search(rf"\b{value:g}\s*(?:%|per\s?cent)", text):
                found[f"{value:g}"] = line
    return found


def years_as_months(text: str, missing: set[str], quotes: Sequence[str]) -> set[str]:
    """ "Two years" in the text, where the policy says "24 months"."""
    found: set[str] = set()
    for n, word in enumerate(_YEARS, 2):
        number = rf"\b(?:{n}|{word})\b"
        years = re.findall(
            rf"{number}(?=[\s-]+(?:full\s+|policy\s+)?years?\b)", text, re.IGNORECASE
        )
        every = re.findall(number, text, re.IGNORECASE)
        months = rf"\b{n * 12}\b[^.\d]{{0,20}}\bmonths?\b"
        if years and len(years) == len(every) and any(re.search(months, q) for q in quotes):
            found.add(str(n))
    return found & missing
