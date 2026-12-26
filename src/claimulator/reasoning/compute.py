"""Calculations over the person's documents.

The model picks the figures and plans the steps. Code proves that every figure stands in a sentence
the model pointed to, or in the person's own message, and then does the arithmetic exactly.
"""

import ast
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Any

from claimulator.dates import later, read_date, read_dates
from claimulator.knowledge.clauses import Clause
from claimulator.money import AMOUNT, format_rupees, parse_amount
from claimulator.progress import Progress
from claimulator.reasoning import prompts
from claimulator.reasoning.answer import Fact, Part, Proof, numbered, numbers_in
from claimulator.reasoning.runtime import LocalModel
from claimulator.reasoning.sums import shares

# Figures of the calendar and of percentages. They stand in no document.
_CONSTANTS = {Fraction(n) for n in (7, 12, 24, 30, 52, 100, 365)}
_CALLS: dict[str, Callable[[list[Fraction]], Fraction]] = {
    "sum": lambda values: sum(values, Fraction(0)),
    "avg": lambda values: sum(values, Fraction(0)) / len(values),
    "min": min,
    "max": max,
}


class Unproven(Exception):
    """The plan uses something that the documents do not support. The text goes back to the model."""


@dataclass(frozen=True, slots=True)
class Worked:
    parts: list[Part]
    working: list[str]  # the sum of each step in words
    value: str = ""  # the last result, to compare two plans


def work_out(
    model: LocalModel,
    question: str,
    clauses: Sequence[Clause],
    known: Sequence[str] = (),
    facts: Sequence[Fact] = (),
    names: Mapping[str, str] | None = None,
    progress: Progress | None = None,
    sum_insured: int | None = None,
) -> Worked | None:
    """None when no plan could be proven. The caller then answers from the text alone."""
    progress = progress or Progress()
    text, pieces = numbered(clauses, facts, names)
    if not pieces:
        return None
    request = prompts.answer_request(question, text, known)
    problem = ""
    doubted: Worked | None = None
    unproven = 0
    progress.tell("stage", "calculating")
    spent = 0.0
    # On the known questions a third plan never helped. After 20 s the text alone answers sooner.
    while unproven < 2 and spent < 20:
        again = f"\n\nYour last plan was refused. {problem} Plan it again." if problem else ""
        schema = prompts.work_out_schema(len(pieces))
        reply = model.ask(prompts.WORK_OUT, request + again, schema, 900, progress=progress)
        progress.note("planned", reply=reply.text, seconds=round(reply.seconds, 2))
        spent += reply.seconds
        try:
            result = _run(json.loads(reply.text), question, pieces, known, sum_insured)
        except json.JSONDecodeError:
            unproven, problem = unproven + 1, "It could not be read."
        except Unproven as error:
            unproven, problem = unproven + 1, str(error)
        else:
            if result is None or (doubted and doubted.value == result.value):
                return result  # the same amount twice, although we asked for another plan
            doubt = _doubt(model, question, result, progress)
            if not doubt:
                return result
            if doubted:
                return None
            doubted, problem = result, doubt
        progress.note("plan refused", why=problem)
    return None


def _doubt(model: LocalModel, question: str, result: Worked, progress: Progress) -> str:
    """What may be wrong with a plan. The figures and the arithmetic are proven already.

    This look is often too strict, so it only asks for a second plan and refuses nothing by itself.
    """
    places = {e.start: e for part in result.parts for e in part.sources}
    lines = "\n".join(f"- {places[start].quote}" for start in sorted(places))
    steps = "; ".join(result.working) or result.parts[0].text
    request = f"Sentences:\n{lines}\n\nQuestion: {question}\nCalculation: {steps}"
    schema = prompts.review_schema()
    reply = model.ask(prompts.REVIEW_SUM, request, schema, 150, slot=1, progress=progress)
    progress.note("plan checked", reply=reply.text, seconds=round(reply.seconds, 2))
    try:
        view = json.loads(reply.text)
        return "" if view["correct"] == "yes" else str(view["meaning"])
    except (json.JSONDecodeError, KeyError):
        return "The check could not be read."


def _run(
    plan: Mapping[str, Any],
    question: str,
    pieces: Sequence[Proof],
    known: Sequence[str],
    sum_insured: int | None,
) -> Worked | None:
    steps, answer = plan["steps"], str(plan["answer"]).strip()
    numbers = [n for step in steps for n in step["sources"]]
    proof = [pieces[n - 1] for n in dict.fromkeys(numbers) if 1 <= n <= len(pieces)]
    told = " ".join([question, *known])
    if not steps:
        return None
    _find_figures(steps, told, proof, pieces)
    seen = " ".join([told, *map(_words, proof)])
    allowed = _figures(seen) | _CONSTANTS
    results: dict[str, Fraction] = {}
    working: list[str] = []
    shown: dict[str, str] = {}
    failed: dict[str, Unproven] = {}
    for letter, step in zip("abcdef", steps, strict=False):
        plan_text = str(step["sum"])
        try:
            if day := _a_date(plan_text, seen, results, set(read_dates(seen))):
                shown[letter], line = day
                working.append(f"{step['what']}: {line} = {shown[letter]}")
                continue
            if broken := next(
                (failed[n] for n in re.findall(r"\b[a-f]\b", plan_text) if n in failed), None
            ):
                raise broken
            value = evaluate(plan_text, allowed, results, set(read_dates(seen)))
            _right_base(plan_text, proof, sum_insured, results)
        except Unproven as error:
            failed[letter] = error  # it only matters when the answer needs this step
            continue
        results[letter] = value
        if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%\s*", plan_text):  # "50%" is a figure, not a sum
            shown[letter] = plan_text.strip()
            continue
        shown[letter] = _with_unit(value, _unit(str(step["unit"]), plan_text, value, seen))
        if not re.fullmatch(r"[\d.,\s₹]+", plan_text):  # "45000" alone is no calculation
            working.append(f"{step['what']}: {_readable(plan_text, shown)} = {shown[letter]}")
    used = re.findall(r"\{([a-f])\}", answer)
    last = "abcdef"[min(len(steps), 6) - 1]
    if broken := next((failed[n] for n in [*used, last] if n in failed), None):
        raise broken
    plain = re.sub(r"\{([a-f])\}", "", answer)
    if used and not numbers_in(plain) - numbers_in(seen):
        answer = re.sub(  # "₹{a}" and "{a} days" already name the unit
            r"[₹$€£]?\s?\{([a-f])\}(?:\s?(?:%|percent|days|months|years)\b|%)?",
            lambda m: (" " if m[0].startswith(" ") else "") + shown.get(m[1], ""),
            answer,
        )
        answer = _readable(answer, {})
    else:  # the sum is right and only the sentence is not, so code writes the sentence
        what = str(steps[min(len(steps), 6) - 1]["what"]).strip().rstrip(":.")
        answer = f"{what[:1].upper()}{what[1:]}: {shown[last]}."
    if re.search(r"\d\s*[-−+×÷]\s*[₹$€£]?\s?\d[\d,]{2}", answer):
        raise Unproven("The answer holds a calculation. Give it as one more step instead.")
    places = tuple(dict.fromkeys(p.evidence for p in proof))
    return Worked([Part("text", answer.strip(), places)], working, shown[last])


def _words(proof: Proof) -> str:
    return f"{proof.clause.heading} {proof.fact or proof.view or proof.quote}"


def _find_figures(
    steps: Sequence[Mapping[str, Any]], told: str, proof: list[Proof], pieces: Sequence[Proof]
) -> None:
    """The model often points one sentence too far. A figure that stands beside the sentence it
    picked, or in only one place of the documents, is then taken from there, and shown as proof."""
    for step in steps:
        for number in re.findall(r"\d+(?:\.\d+)?", str(step["sum"]).replace(",", "")):
            value = Fraction(number)
            if value in _CONSTANTS or value in _figures(" ".join([told, *map(_words, proof)])):
                continue
            holds = [p for p in pieces if value in _figures(_words(p))]
            near = [p for p in holds if any(p.clause is q.clause for q in proof)]
            if near or len(holds) == 1:
                proof.append((near or holds)[0])


_DATE_SUM = re.compile(
    r"([^()]*\d{4}[^\s()]*)\s+([-+−])\s*(\d{1,4}|[a-f])\s*(day|week|month|year)s?"
)


def _a_date(
    text: str, seen: str, results: Mapping[str, Fraction], dates: set[date]
) -> tuple[str, str] | None:
    """ "2026-01-11 + 90 days" as the day it is, and the sum in words. None for any other sum."""
    if not (match := _DATE_SUM.fullmatch(text.strip())):
        return None
    start = read_date(match[1])
    number = results.get(match[3]) if match[3].isalpha() else Fraction(match[3])
    if not start or start not in dates or number is None or number.denominator != 1:
        raise Unproven(f"The date in “{text}” does not stand in the sentences you picked.")
    lengths = re.findall(rf"((?:[\w.,()]+[\s-]+){{1,3}}){match[4]}s?\b", seen, re.IGNORECASE)
    if match[3].isdigit() and not any(str(number) in numbers_in(said) for said in lengths):
        raise Unproven(f"“{match[3]} {match[4]}s” does not stand in the sentences you picked.")
    sign = 1 if match[2] == "+" else -1
    try:
        day = later(start, sign * int(number), match[4])
    except (ValueError, OverflowError) as error:
        raise Unproven(f"The sum “{text}” cannot be calculated.") from error
    length = f"{int(number)} {match[4]}{'' if number == 1 else 's'}"
    return _day(day), f"{_day(start)} {'+' if sign > 0 else '−'} {length}"


def _day(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def evaluate(
    text: str,
    allowed: set[Fraction],
    results: Mapping[str, Fraction] | None = None,
    dates: set[date] | None = None,
) -> Fraction:
    """The exact value of a sum. Every figure in it has to be one of `allowed`."""
    results = results or {}
    text = text.strip().rstrip("=").strip()

    def between(match: re.Match[str]) -> str:
        days = read_dates(match[1])
        if len(days) != 2 or not set(days) <= (dates or set()):
            raise Unproven(f"The dates in {match[0]} do not stand in the sentences you picked.")
        return f"_days({abs((days[1] - days[0]).days)})"

    text = re.sub(r"days\(([^()]*)\)", between, text)
    if "(" not in text:  # in "avg(100,200)" the comma stands between two figures
        text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"[₹$€£]\s*", "", text).replace("×", "*").replace("÷", "/")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"_percent(\1)", text)
    if len(text) > 400:
        raise Unproven("The sum is too long.")
    try:
        tree = ast.parse(text, mode="eval")
        return _value(tree.body, allowed, results)
    except (SyntaxError, ZeroDivisionError, ValueError, RecursionError) as error:
        raise Unproven(f"The sum “{text}” cannot be calculated.") from error


def _value(node: ast.expr, allowed: set[Fraction], results: Mapping[str, Fraction]) -> Fraction:
    def value(part: ast.expr) -> Fraction:
        return _value(part, allowed, results)

    match node:
        case ast.Constant(value=int() | float()) if not isinstance(node.value, bool):
            number = Fraction(str(node.value))
            if number not in allowed:
                raise Unproven(f"{node.value} does not stand in the sentences you picked.")
            return number
        case ast.Name(id=name) if name in results:
            return results[name]
        case ast.UnaryOp(op=ast.USub(), operand=inner):
            return -value(inner)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return value(left) + value(right)
        case ast.BinOp(left=left, op=ast.Sub(), right=right):
            return value(left) - value(right)
        case ast.BinOp(left=left, op=ast.Mult(), right=right):
            return value(left) * value(right)
        case ast.BinOp(left=left, op=ast.Div(), right=right):
            return value(left) / value(right)
        case ast.Call(func=ast.Name(id="_days"), args=[ast.Constant(value=int() as days)]):
            return Fraction(days)
        case ast.Call(func=ast.Name(id="_percent"), args=[inner]):
            return value(inner) / 100
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in _CALLS and args:
            return _CALLS[name]([value(arg) for arg in args])
    raise Unproven("Use only figures, + - * /, brackets, sum, avg, min, max and days.")


def _figures(text: str) -> set[Fraction]:
    """Every figure in a text, as written and with its unit: "5 lakh" gives 5 and 500000."""
    found = {Fraction(number) for number in numbers_in(text) if number}
    for match in AMOUNT.finditer(text):
        found.add(Fraction(parse_amount(match[0]) or 0, 100))
        found.add(Fraction(match["number"].replace(",", "")))
    for top, bottom in _FRACTION.findall(text):  # "one-fourth of the members", not "the fourth"
        above, below = _PARTS[top.lower()], _PARTS[bottom.lower()]
        found |= {Fraction(above), Fraction(below), Fraction(above, below)}
    return found | {Fraction(1)}


_PARTS = {"one": 1, "a": 1, "two": 2, "three": 3, "half": 2, "third": 3, "fourth": 4, "quarter": 4, "fifth": 5, "tenth": 10}  # fmt: skip
_FRACTION = re.compile(
    r"\b(one|a|two|three)[\s-]+(half|third|fourth|quarter|fifth|tenth)s?\b", re.IGNORECASE
)


def _right_base(
    text: str, proof: Sequence[Proof], sum_insured: int | None, results: Mapping[str, Fraction]
) -> None:
    """ "50% of the Sum Insured" is a share of the cover, never of the bill."""
    used = set(re.findall(r"(\d+(?:\.\d+)?)\s*%", text))
    bases: dict[str, set[str]] = {}
    for piece in proof:
        for percent, base in shares(piece.fact or piece.quote):
            bases.setdefault(percent, set()).add(base)
    if not any(bases.get(percent) == {"cover"} for percent in used):
        return
    cover = Fraction(sum_insured or 0, 100)
    named = {Fraction(n) for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))}
    named |= {results[name] for name in re.findall(r"\b[a-f]\b", text) if name in results}
    if not cover or cover not in named:
        raise Unproven("That percentage is a share of the sum insured, not of another amount.")


def _unit(unit: str, plan: str, value: Fraction, seen: str) -> str:
    """The model once called a salary "118,000 months". So large a result from money is money."""
    if unit not in ("days", "months", "years") or value < 1000:
        return unit
    for sign, figure in re.findall(r"(₹|Rs\.?|INR|\$|€|£)\s*([\d,]+)", seen):
        if re.search(rf"\b{figure.replace(',', '')}\b", plan.replace(",", "")):
            return sign if sign in "$€£" else "₹"
    return unit


def _with_unit(value: Fraction, unit: str) -> str:
    if unit == "₹":
        return format_rupees(round(value * 100))
    number = f"{float(round(value, 2)):,.2f}".removesuffix(".00")
    if unit in ("$", "€", "£"):
        return f"{unit}{number}"
    if unit == "%":
        return f"{number}%"
    return f"{number} {unit}".strip()


def _readable(text: str, shown: Mapping[str, str]) -> str:
    text = re.sub(r"\b([a-f])\b", lambda m: shown.get(m[1], m[1]), text)
    text = re.sub(  # the 2026 of "11 April 2026" stays as it is
        r"(\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,? )?(?<![\d.,₹-])(\d{4,})(?![\d,-])",
        lambda m: m[0] if m[1] else format_rupees(int(m[2]) * 100)[1:],
        text,
        flags=re.IGNORECASE,
    )
    return text.replace("*", "×").replace("/", "÷").replace("sum(", "(").replace("avg(", "average(")
