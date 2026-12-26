"""Policy terms: a fixed list of facts, each tied to the exact words that state it."""

import re
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from importlib.resources import files
from typing import Any

from claimulator.documents.matching import find_quote
from claimulator.documents.model import Document
from claimulator.money import format_rupees


class Status(StrEnum):
    STATED = "stated"
    NOT_STATED = "not_stated"
    CONFLICTING = "conflicting"


@dataclass(frozen=True, slots=True)
class Evidence:
    """A place in the document."""

    quote: str
    start: int
    end: int
    page: int
    marks: tuple[str, ...] = ()  # what its heading adds, such as "Waiting period"
    document: str = ""  # the id of the document


@dataclass(frozen=True, slots=True)
class Term:
    key: str
    status: Status
    value: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    evidence: tuple[Evidence, ...] = ()

    @property
    def known(self) -> bool:
        return self.status is Status.STATED


@dataclass(frozen=True, slots=True)
class WaitRule:
    """A waiting period for named treatments."""

    months: int
    heading: Evidence
    listed: dict[str, Evidence]
    maybe: dict[str, Evidence] = field(default_factory=dict)  # the wording leaves it open
    accident_exempt: bool = True  # False when this list names no exception for an accident


@dataclass(frozen=True, slots=True)
class PolicyRules:
    """Everything code may rely on for one policy."""

    product: str
    insurer: str
    uin: str
    verified: bool
    terms: dict[str, Term]
    waits: tuple[WaitRule, ...] = ()
    sublimits: dict[str, Term] = field(default_factory=dict)
    limited: dict[str, Term] = field(default_factory=dict)  # treatments covered only in part
    problems: tuple[str, ...] = ()

    def term(self, key: str) -> Term:
        return self.terms.get(key, Term(key, Status.NOT_STATED))


# The terms shown in the overview, in order, with their plain names.
OVERVIEW: dict[str, str] = {
    "room_limit": "Room rent limit",
    "icu_limit": "ICU limit",
    "room_penalty": "If your room costs more",
    "head_limits": "Limits for each kind of cost",
    "copay": "Your share of each claim (co-pay)",
    "deductible": "Amount you pay first (deductible)",
    "non_medical": "Gloves, kits and other extras",
    "initial_wait": "First waiting period",
    "specific_wait": "Wait for listed treatments",
    "pre_existing_wait": "Wait for existing conditions",
    "pre_days": "Costs before admission",
    "post_days": "Costs after discharge",
    "ambulance": "Ambulance",
    "bonus": "Bonus cover",
    "restore": "Refill of cover",
    "organ_donor": "Cost of an organ donor",
    "moratorium": "Limit on questioning your answers",
}


@dataclass(frozen=True, slots=True)
class Treatment:
    id: str
    name: str
    words: tuple[str, ...]  # what people say
    listed_as: tuple[str, ...] = ()  # what waiting lists say, where that differs
    exclusion: str = ""  # "", "always" or "depends"
    quotes: tuple[str, ...] = ()
    condition: str = ""
    pattern: str = ""  # ways to say it that are no fixed words, such as "remove the kidney stone"


@lru_cache(maxsize=1)
def treatments() -> dict[str, Treatment]:
    raw = tomllib.loads((files("claimulator.knowledge") / "treatments.toml").read_text("utf-8"))
    return {
        key: Treatment(
            key,
            item["name"],
            tuple(item["words"]),
            tuple(item.get("listed_as", ())),
            item.get("exclusion", ""),
            tuple(item.get("quotes", ())),
            item.get("condition", ""),
            item.get("pattern", ""),
        )
        for key, item in raw.items()
    }


def find_treatment(message: str) -> str | None:
    """The treatment whose longest name stands in the message."""
    lowered = message.lower()
    if re.search(r"\bcancer|\bmalignan", lowered):
        return "cancer"  # cancer of the prostate does not wait like an enlarged prostate
    found = [
        (len(word), treatment.id)
        for treatment in treatments().values()
        for word in treatment.words
        if re.search(rf"\b{re.escape(word)}s?\b", lowered)
    ]
    found += [
        (len(match[0]), treatment.id)
        for treatment in treatments().values()
        if treatment.pattern and (match := re.search(treatment.pattern, lowered))
    ]
    return max(found)[1] if found else None


def limit_for(term: Term, sum_insured: int) -> int | None:
    """Work out a limit in paise from its rule. None means there is no limit."""
    value = term.value
    if value["kind"] == "tiers":
        tier = next((t for t in value["tiers"] if sum_insured <= t["up_to"] * 100), None)
        if tier is None:
            raise ValueError("The sum insured is outside the plans in this policy.")
        value = {"kind": "percent" if "percent" in tier else "actuals", **tier}
    if value["kind"] == "amount":
        return int(value["max"]) * 100
    if value["kind"] == "percent":
        share = sum_insured * int(value["percent"]) // 100
        return min(share, int(value["max"]) * 100) if "max" in value else share
    return None


def checked_facts(
    rules: PolicyRules, question: str, sum_insured: int | None = None
) -> list[tuple[str, Evidence]]:
    """Facts for the model that were proven in this file, with the words that prove them.

    A single clause can mislead: a list of non-medical items does not say that an optional benefit
    pays for them. Only checked policies have such facts. When the sum insured is known, code works
    out each limit and the model sees only the result, because it mixes up "1%" and "up to 15,000".
    """
    if not rules.verified:
        return []
    out = [
        (f"{name}: {_in_rupees(term, sum_insured)}", term.evidence[0])
        for key, name in OVERVIEW.items()
        if (term := rules.term(key)).known and term.evidence
    ]
    treatment = find_treatment(question)
    if treatment:
        name = treatments()[treatment].name
        for rule in rules.waits:
            time = "90 days" if rule.months == 3 else f"{rule.months} months"
            if proof := rule.listed.get(treatment):
                unless = ", unless an accident caused it" if rule.accident_exempt else ""
                out.append((f"{name}: covered only after {time}{unless}.", proof))
            elif proof := rule.maybe.get(treatment):
                out.append((f"{name}: may be on the list of treatments that wait {time}.", proof))
        partly = rules.limited.get(treatment)
        if partly and partly.known:
            out.append((f"{name}: {partly.summary}", partly.evidence[0]))
        limit = rules.sublimits.get(treatment)
        if limit and limit.known and limit.evidence:
            out.append(
                (
                    f"{name}: the most the policy pays is: {_in_rupees(limit, sum_insured)}",
                    limit.evidence[0],
                )
            )
    return out


def _in_rupees(term: Term, sum_insured: int | None) -> str:
    needed = int(term.value.get("from", 0)) * 100
    if sum_insured is not None and sum_insured < needed:
        given, least = format_rupees(sum_insured), format_rupees(needed)
        return f"none with a sum insured of {given}. It needs at least {least}."
    if sum_insured is None or term.value.get("kind") not in ("percent", "tiers"):
        return term.summary
    try:
        limit = limit_for(term, sum_insured)
    except ValueError:
        return term.summary
    worked_out = f"up to {format_rupees(limit)}" if limit is not None else "no limit"
    day = " a day" if term.key in ("room_limit", "icu_limit") else ""
    return f"{worked_out}{day} for a sum insured of {format_rupees(sum_insured)}."


def locate(document: Document, quote: str, after: int = 0) -> Evidence | None:
    """Find a quote in the document. Returns the document's own words, never the given ones."""
    found = find_quote(document.text[after:], quote)
    if not found:
        return None
    start, end = found[0] + after, found[1] + after
    return Evidence(
        document.text[start:end], start, end, document.page_at(start), document=document.id
    )
