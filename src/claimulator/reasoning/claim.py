"""Turn policy terms and the person's figures into calculator cases.

A figure that is missing is asked for. A rule that the policy leaves open becomes an `Unknown`,
and the calculator then reports a range.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any

from claimulator.knowledge.terms import Evidence, PolicyRules, Term, limit_for
from claimulator.money import format_rupees
from claimulator.reasoning.calculator import (
    Bill,
    Case,
    Deduction,
    Head,
    Penalty,
    RoomRule,
    Simulation,
    Unknown,
    possible_orders,
    simulate,
)

UNSURE = "unsure"  # the person does not know; show the effect as a range or a warning


@dataclass(frozen=True, slots=True)
class Money:
    """Figures for a claim, in paise. Missing means not asked yet."""

    charges: Mapping[Head, int] = field(default_factory=dict)
    ward_days: int | None = None
    icu_days: int | None = None
    sum_insured: int | None = None
    cover_left: int | None = None  # when the person says what is left of this year's cover
    cover_used: int | None = None  # or how much of it is gone
    room_limit: int | str | None = None  # paise a day, "none" or UNSURE
    icu_limit: int | str | None = None  # the same; asked only for an unchecked policy
    deductible: int | str | None = None
    copay: int | str | None = None  # percent
    extras_covered: bool | str | None = None
    same_price: bool | str | None = None  # the hospital charges the same whatever the room
    zone_copay: bool | str | None = None
    plan: str | None = None  # "silver", when the policy has a rule of its own for that plan


@dataclass(frozen=True, slots=True)
class Estimate:
    simulation: Simulation
    base: Case
    proof: dict[str, tuple[Evidence, ...]]  # step key to policy words
    notes: tuple[str, ...]

    @property
    def text(self) -> str:
        low, high = self.simulation.low.insurer, self.simulation.high.insurer
        if low == high:
            return format_rupees(low)
        return f"{format_rupees(low)} to {format_rupees(high)}"


def next_figure(
    rules: PolicyRules, money: Money, treatment: str | None = None, accident: bool | None = None
) -> str | None:
    """The next figure to ask for, or None when the claim can be calculated."""
    rules = _computable(rules)
    if not any(money.charges.values()):
        return "charges"
    if money.sum_insured is None:
        return "sum_insured"
    if money.charges.get(Head.ROOM) and not money.ward_days:
        return "ward_days"
    if money.charges.get(Head.ICU) and not money.icu_days:
        return "icu_days"
    room = rules.term("room_limit")
    on_schedule = not room.known or (
        room.value.get("kind") == "schedule" and not _plan_percent(rules, money)
    )
    if money.charges.get(Head.ROOM) and money.room_limit is None and on_schedule:
        return "room_limit"
    icu_unknown = not rules.verified and not rules.term("icu_limit").known
    if money.charges.get(Head.ICU) and money.icu_limit is None and icu_unknown:
        return "icu_limit"
    if money.deductible is None and _on_schedule(rules, "deductible"):
        return "deductible"
    if money.copay is None and _on_schedule(rules, "copay"):
        return "copay"
    if (
        rules.term("copay").value.get("zone")
        and money.zone_copay is None
        and not accident
        and treatment not in rules.sublimits
    ):
        return "zone_copay"
    if (
        money.charges.get(Head.NON_MEDICAL)
        and money.extras_covered is None
        and rules.term("non_medical").value.get("cover_name")
    ):
        return "extras_covered"
    if money.same_price is None and _room_over_limit(rules, money):
        return "same_price"
    return None


def _computable(rules: PolicyRules) -> PolicyRules:
    """Only terms that code can calculate with. A sentence that the model wrote is not a rule."""
    if rules.verified:
        return rules
    usable = {k: t for k, t in rules.terms.items() if set(t.value) != {"text"}}
    return replace(rules, terms=usable)


def _on_schedule(rules: PolicyRules, key: str) -> bool:
    term = rules.term(key)
    return bool(term.value.get("optional")) or (not rules.verified and not term.known)


def _plan_percent(rules: PolicyRules, money: Money) -> int:
    """The share of the sum insured that the person's plan pays for a day in the room, or 0."""
    return int(rules.term("room_limit").value.get("plans", {}).get(money.plan, 0))


def _room_cap(rules: PolicyRules, money: Money) -> int | None:
    if isinstance(money.room_limit, int):
        return money.room_limit
    term = rules.term("room_limit")
    if money.room_limit == "none" or not term.known or money.sum_insured is None:
        return None
    if percent := _plan_percent(rules, money):
        return money.sum_insured * percent // 100
    return limit_for(term, money.sum_insured)


def _cover_left(money: Money) -> int:
    assert money.sum_insured is not None  # noqa: S101 - `estimate` has checked it
    if money.cover_left is not None:
        return money.cover_left
    return max(0, money.sum_insured - (money.cover_used or 0))


def _ambulance_cap(rules: PolicyRules, money: Money) -> int | None:
    value = rules.term("ambulance").value
    if "kind" in value and money.sum_insured is not None:
        return limit_for(rules.term("ambulance"), money.sum_insured)
    return int(value["max"]) * 100 if "max" in value else None


def _more_cover(rules: PolicyRules, money: Money, years: int) -> int:
    """What a refill or a yearly bonus may add when the bill is larger than what is left. Whether they apply
    depends on earlier claims and on the schedule, so the result becomes a range."""
    if money.sum_insured is None or money.cover_left is not None:
        return 0
    refill = rules.term("restore").value.get("later_claims", 0) if money.cover_used else 0
    bonus = rules.term("bonus").value
    grown = min(int(bonus.get("yearly", 0)) * years, int(bonus.get("most", 0)))
    return money.sum_insured * (int(refill) + grown) // 100


def _head_caps(
    rules: PolicyRules, sum_insured: int
) -> tuple[tuple[str, frozenset[Head], int], ...]:
    limits = rules.term("head_limits").value.get("limits", ())
    return tuple(
        (
            limit["name"],
            frozenset(Head(head) for head in limit["heads"]),
            sum_insured * limit["percent"] // 100,
        )
        for limit in limits
    )


def _lowest_plan(rules: PolicyRules, money: Money, case: Case) -> list[Unknown]:
    """Plans of one policy pay different rooms. While the plan is open, the strictest one counts too."""
    least = rules.term("room_limit").value.get("least_percent")
    if not least or money.room_limit not in (None, UNSURE) or not money.sum_insured:
        return []
    strictest = {"ward_cap": money.sum_insured * int(least) // 100}
    return (
        [Unknown("plan_room", {"any room": {}, "lowest plan": strictest})]
        if not case.ward_cap
        else []
    )


def _parts(case: Case) -> list[Unknown]:
    """ "The rest of the bill" may be one kind of cost that nobody named, such as the surgeon, or all of
    them. Each kind has its own limit, so the lowest amount has all of it under the smallest one."""
    caps, charges = case.head_caps, case.bill.charges
    if not caps or not charges.get(Head.OTHER):
        return []
    rest = frozenset({Head.OTHER})
    open_ = [c for c in caps if Head.OTHER in c[1] or not any(charges.get(h) for h in c[1])]
    heads = frozenset[Head]().union(*(c[1] for c in open_))
    together = (
        *(c for c in caps if c not in open_),
        ("the rest of the bill", heads, sum(c[2] for c in open_)),
    )
    options: dict[str, dict[str, Any]] = {"every kind": {"head_caps": together}}
    for kind in caps:
        moved = tuple((c[0], c[1] | rest if c is kind else c[1] - rest, c[2]) for c in caps)
        options[kind[0]] = {"head_caps": moved}
    return [Unknown("parts", options)]


def _icu_cap(term: Term, money: Money) -> int | None:
    if isinstance(money.icu_limit, int):
        return money.icu_limit
    if money.icu_limit == "none" or not term.known or money.sum_insured is None:
        return None
    return limit_for(term, money.sum_insured)


def _room_over_limit(rules: PolicyRules, money: Money) -> bool:
    """Whether the policy cuts other charges here, unless the hospital has one price for all rooms."""
    penalty = rules.term("room_penalty").value
    if penalty.get("kind") != "proportionate":
        return False
    room, icu = _room_cap(rules, money), None
    if penalty.get("icu_cuts"):
        icu = _icu_cap(rules.term("icu_limit"), money)
    return any(
        cap is not None and money.charges.get(head, 0) > cap * (days or 0)
        for head, cap, days in (
            (Head.ROOM, room, money.ward_days), (Head.ICU, icu, money.icu_days),
        )
    )  # fmt: skip


def estimate(
    rules: PolicyRules,
    money: Money,
    treatment: str | None = None,
    accident: bool | None = None,
    years: int = 0,  # full years with the policy, for the bonus
) -> Estimate:
    if money.sum_insured is None:
        raise ValueError("The sum insured is needed first.")
    rules = _computable(rules)
    notes: list[str] = []
    unknowns: list[Unknown] = []
    charges = dict(money.charges)
    bill = Bill(charges, money.ward_days or 0, money.icu_days or 0)
    penalty = rules.term("room_penalty")
    room = _room_rule(penalty)
    icu = rules.term("icu_limit")
    sublimit = rules.sublimits.get(treatment or "")
    treatment_cap = None
    if sublimit and sublimit.known:
        if sublimit.value["kind"] == "unknown":
            notes.append(
                f"This treatment has its own limit that I have not used. {sublimit.summary}"
            )
        else:
            treatment_cap = limit_for(sublimit, money.sum_insured)

    base = Case(
        bill=bill,
        cover_left=_cover_left(money),
        room_rule=room,
        ward_cap=_room_cap(rules, money),
        icu_cap=_icu_cap(icu, money),
        ambulance_cap=_ambulance_cap(rules, money),
        head_caps=_head_caps(rules, money.sum_insured),
        differential_billing=True,
        non_medical_covered=money.extras_covered is True,
        deductible=money.deductible if isinstance(money.deductible, int) else 0,
        copay_percent=_copay(rules, money, treatment, accident),
        sublimit=treatment_cap,
    )

    if money.same_price is True:
        base = replace(base, differential_billing=False)
    elif money.same_price == UNSURE:
        unknowns.append(Unknown("same_price", {"no": {}, "yes": {"differential_billing": False}}))
    if money.extras_covered == UNSURE:
        unknowns.append(Unknown("extras_covered", {"no": {}, "yes": {"non_medical_covered": True}}))
    dearest = (
        base  # with every deduction that may apply, so that each one has its place in the order
    )
    if money.zone_copay == UNSURE:
        zone = _copay(rules, replace(money, zone_copay=True), treatment, accident)
        dearest = replace(base, copay_percent=zone)
        unknowns.append(Unknown("zone_copay", {"no": {}, "yes": {"copay_percent": zone}}))
    if more := _more_cover(rules, money, years):
        grown = {"cover_left": base.cover_left + more}
        unknowns.append(Unknown("more_cover", {"no": {}, "yes": grown}))
    unknowns += _parts(base) + _lowest_plan(rules, money, base)
    notes += _assumed(money)
    if own_share := _own_share(rules, money):
        notes.append(own_share)
    if charges.get(Head.AMBULANCE) and not rules.term("ambulance").known:
        notes.append(
            "I counted the ambulance in full. If the policy limits it, the result is lower."
        )
    if money.cover_left is None and money.cover_used is None:
        notes.append("I assumed that none of this year's cover is used yet.")

    # Rules that a sum cannot hold, such as a co-payment outside one network of hospitals.
    own_rules = [*rules.terms.values(), *([sublimit] if sublimit else [])]
    needs = {"ambulance": Head.AMBULANCE, "non_medical": Head.NON_MEDICAL, "room_limit": Head.ROOM}
    notes += [
        term.value["claim_note"]
        for term in own_rules
        if "claim_note" in term.value
        and (term.key not in needs or charges.get(needs[term.key]))
        and not (term.key == "room_limit" and _plan_percent(rules, money))
    ]

    if not penalty.known and base.ward_cap is not None:
        cut = frozenset({Head.DOCTOR, Head.THEATRE, Head.NURSING, Head.OTHER})
        rule = RoomRule(Penalty.PROPORTIONATE, cut)
        unknowns.append(Unknown("penalty", {"no cut": {}, "cut": {"room_rule": rule}}))
    if bill.icu_days and not icu.known and money.icu_limit in (None, UNSURE):
        notes.append("I assumed no ICU limit. If the policy has one, the result is lower.")

    nursing = charges.get(Head.NURSING, 0)
    if nursing and base.ward_cap is not None and penalty.value.get("nursing_shares_limit"):
        together = {**charges, Head.ROOM: charges.get(Head.ROOM, 0) + nursing, Head.NURSING: 0}
        joined = Bill(together, max(1, bill.ward_days), bill.icu_days)
        unknowns.append(Unknown("nursing", {"separate": {}, "with the room": {"bill": joined}}))
    if room.icu_cuts_other_charges and bill.icu_days and bill.ward_days:
        options: dict[str, dict[str, Any]] = {
            "by days": {"stay_split": "by_days"},
            "whole stay": {"stay_split": "whole_stay"},
        }
        unknowns.append(Unknown("icu_share", options))

    pairs = rules.term("deduction_order").value.get("pairs", ())
    known = [(Deduction(first), Deduction(second)) for first, second in pairs]
    orders = possible_orders(dearest, known)
    if len(orders) > 1:
        unknowns.append(Unknown("order", {" → ".join(o): {"order": o} for o in orders}))
    else:
        base = replace(base, order=orders[0])

    proof = _proof(rules, sublimit)
    if own_share:
        proof["copay"] = ()  # the policy's sentence names another figure
    result = simulate(base, unknowns)
    notes += [
        rules.term("head_limits").value["note_if_used"]
        for step in result.low.steps
        if step.key == "head_limit"
    ]
    return Estimate(result, base, proof, tuple(notes))


def _room_rule(penalty: Term) -> RoomRule:
    if not penalty.known:
        return RoomRule()
    return RoomRule(
        Penalty(penalty.value["kind"]),
        frozenset(Head(head) for head in penalty.value.get("cut", ())),
        icu_cuts_other_charges=bool(penalty.value.get("icu_cuts")),
    )


def _assumed(money: Money) -> list[str]:
    figures = (("room_limit", "room limit"), ("deductible", "deductible"), ("copay", "co-payment"))
    absent = [f"no {name}" for fact, name in figures if getattr(money, fact) == UNSURE]
    if not absent:
        return []
    listed = " and ".join(filter(None, [", ".join(absent[:-1]), absent[-1]]))
    return [f"I assumed {listed}. If your schedule shows one, the result is lower."]


def _own_share(rules: PolicyRules, money: Money) -> str:
    """What to say when the person names another co-payment than the policy prints."""
    printed = rules.term("copay").value.get("percent")
    if not isinstance(money.copay, int) or printed in (None, money.copay):
        return ""
    return f"I used your {money.copay}% share. The policy itself says {printed}%."


def _copay(
    rules: PolicyRules, money: Money, treatment: str | None, accident: bool | None
) -> Fraction:
    term = rules.term("copay")
    percent = money.copay if isinstance(money.copay, int) else int(term.value.get("percent", 0))
    kept = 1 - Fraction(percent, 100)
    own_limit = rules.sublimits.get(treatment or "")
    if term.value.get("not_with_sublimit") and own_limit and own_limit.value["kind"] != "unknown":
        return Fraction(0)
    zone = term.value.get("zone")
    # New India: the zone co-payment does not apply to accidents or to treatments with a sub-limit.
    if zone and money.zone_copay is True and not accident and treatment not in rules.sublimits:
        kept *= 1 - Fraction(zone, 100)
    return (1 - kept) * 100


def _proof(rules: PolicyRules, sublimit: Any) -> dict[str, tuple[Evidence, ...]]:
    sources = {
        "non_medical": "non_medical",
        "room_limit": "room_limit",
        "icu_limit": "icu_limit",
        "ambulance": "ambulance",
        "proportionate": "room_penalty",
        "head_limit": "head_limits",
        "deductible": "deductible",
        "copay": "copay",
        "order": "deduction_order",
        "same_price": "differential_billing",
        "cover": "covering_clause",
    }
    proof = {step: rules.term(key).evidence for step, key in sources.items()}
    if sublimit:
        proof["sublimit"] = sublimit.evidence
    return proof


CAUSES = {
    "penalty": "whether this policy cuts other charges when the room costs more than the limit",
    "same_price": "whether the hospital charges the same price in every room",
    "plan_room": "which room your plan pays",
    "parts": "how much of the bill is for the room, for doctors and for other costs",
    "extras_covered": "whether your plan pays for non-medical items",
    "zone_copay": "whether the zone co-payment applies",
    "nursing": "whether nursing charges count inside the room limit",
    "icu_share": "which charges belong to the ICU days",
    "more_cover": "whether a bonus or a refill adds to your cover",
    "order": "the order of deductions, which the policy does not state",
}
