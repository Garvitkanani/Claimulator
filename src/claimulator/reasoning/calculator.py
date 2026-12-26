"""Exact claim calculator.

A `Case` is one fully known situation, and `settle` works it out step by step. Real situations
have gaps: the policy may not state the order of deductions, or the hospital's billing method may
be unknown. `simulate` therefore settles every plausible case and reports the lowest and highest
result, what causes the gap, and which question would narrow it most.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from itertools import permutations, product
from typing import Any, Literal

from claimulator.money import round_paise

MAX_CASES = 4096


class Head(StrEnum):
    """A category of hospital charge."""

    ROOM = "room"
    ICU = "icu"
    DOCTOR = "doctor"
    THEATRE = "theatre"
    NURSING = "nursing"
    MEDICINES = "medicines"
    CONSUMABLES = "consumables"
    IMPLANTS = "implants"
    DIAGNOSTICS = "diagnostics"
    AMBULANCE = "ambulance"
    OTHER = "other"
    NON_MEDICAL = "non_medical"


class Penalty(StrEnum):
    """What the policy does when the room costs more than the limit."""

    NONE = "none"
    DIFFERENCE_ONLY = "difference_only"
    PROPORTIONATE = "proportionate"
    SHARE_OF_CLAIM = "share_of_claim"


class Deduction(StrEnum):
    """Steps whose order differs between policies."""

    DEDUCTIBLE = "deductible"
    COPAY = "copay"
    SUBLIMIT = "sublimit"
    COVER = "cover"


@dataclass(frozen=True, slots=True)
class Bill:
    """Charges in paise. ROOM and ICU are totals for the stay."""

    charges: Mapping[Head, int]
    ward_days: int = 0
    icu_days: int = 0

    def __post_init__(self) -> None:
        if any(amount < 0 for amount in self.charges.values()):
            raise ValueError("A charge cannot be negative.")
        if self.ward_days < 0 or self.icu_days < 0:
            raise ValueError("Days cannot be negative.")
        if self[Head.ROOM] and not self.ward_days:
            raise ValueError("Room charges need the number of ward days.")
        if self[Head.ICU] and not self.icu_days:
            raise ValueError("ICU charges need the number of ICU days.")

    def __getitem__(self, head: Head) -> int:
        return self.charges.get(head, 0)

    @property
    def total(self) -> int:
        return sum(self.charges.values())


@dataclass(frozen=True, slots=True)
class RoomRule:
    penalty: Penalty = Penalty.NONE
    cut_heads: frozenset[Head] = frozenset()
    needs_differential_billing: bool = True
    icu_cuts_other_charges: bool = False
    share_percent: Fraction = Fraction(0)  # only for SHARE_OF_CLAIM


@dataclass(frozen=True, slots=True)
class Case:
    """One situation with nothing left unknown."""

    bill: Bill
    cover_left: int
    room_rule: RoomRule = field(default_factory=RoomRule)
    ward_cap: int | None = None  # paise per day; None means no limit
    icu_cap: int | None = None
    ambulance_cap: int | None = None  # paise for the whole stay
    # The most for a kind of cost, such as all doctors together: name, charges, paise.
    head_caps: tuple[tuple[str, frozenset[Head], int], ...] = ()
    differential_billing: bool = True
    stay_split: Literal["by_days", "whole_stay"] = "by_days"
    non_medical_covered: bool = False
    deductible: int = 0
    copay_percent: Fraction = Fraction(0)
    sublimit: int | None = None
    order: tuple[Deduction, ...] = tuple(Deduction)


@dataclass(frozen=True, slots=True)
class Step:
    key: str
    before: int
    after: int
    detail: str

    @property
    def removed(self) -> int:
        return self.before - self.after


@dataclass(frozen=True, slots=True)
class Settlement:
    insurer: int
    person: int
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Unknown:
    """A missing fact and its plausible values. Each option replaces fields of the case."""

    key: str
    options: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class Cause:
    key: str
    effect: int  # the largest change this fact alone can make


@dataclass(frozen=True, slots=True)
class Simulation:
    low: Settlement
    high: Settlement
    causes: tuple[Cause, ...]
    cases: int

    @property
    def exact(self) -> bool:
        return self.low.insurer == self.high.insurer


def _daily_ratio(total: int, days: int, cap: int | None) -> Fraction:
    """Share of the daily rate that the policy allows, at most 1."""
    if cap is None or not total or not days or total <= cap * days:
        return Fraction(1)
    return Fraction(cap * days, total)


def settle(case: Case) -> Settlement:
    bill, rule = case.bill, case.room_rule
    steps: list[Step] = []
    amount = bill.total

    def step(key: str, after: int, detail: str) -> None:
        nonlocal amount
        if after != amount:
            steps.append(Step(key, amount, after, detail))
            amount = after

    if not case.non_medical_covered:
        step("non_medical", amount - bill[Head.NON_MEDICAL], "Items the policy does not pay for")

    if case.ambulance_cap is not None:
        above = max(0, bill[Head.AMBULANCE] - case.ambulance_cap)
        step("ambulance", amount - above, "Ambulance cost above its limit")

    ward_ratio = _daily_ratio(bill[Head.ROOM], bill.ward_days, case.ward_cap)
    icu_ratio = _daily_ratio(bill[Head.ICU], bill.icu_days, case.icu_cap)

    if rule.penalty is Penalty.SHARE_OF_CLAIM:
        if ward_ratio < 1 or icu_ratio < 1:
            kept = round_paise(amount * (1 - rule.share_percent / 100))
            step("room_share", kept, "Share of the whole claim for choosing a higher room")
    else:
        room_cut = round_paise(bill[Head.ROOM] * (1 - ward_ratio))
        icu_cut = round_paise(bill[Head.ICU] * (1 - icu_ratio))
        step("room_limit", amount - room_cut, "Room cost above the daily limit")
        step("icu_limit", amount - icu_cut, "ICU cost above the daily limit")
        applies = case.differential_billing or not rule.needs_differential_billing
        if rule.penalty is Penalty.PROPORTIONATE and applies:
            ratio = _stay_ratio(case, ward_ratio, icu_ratio)
            linked = sum(bill[head] for head in rule.cut_heads)
            cut = round_paise(linked * (1 - ratio))
            step("proportionate", amount - cut, "Other charges reduced because of the room")
        # ponytail: ignores a proportionate cut, because no known policy has both rules.
        paid = {**bill.charges, Head.ROOM: bill[Head.ROOM] - room_cut}
        paid[Head.ICU] = bill[Head.ICU] - icu_cut
        if case.ambulance_cap is not None:
            paid[Head.AMBULANCE] = min(bill[Head.AMBULANCE], case.ambulance_cap)
        kinds = [(sum(paid.get(h, 0) for h in heads), cap) for _, heads, cap in case.head_caps]
        above = sum(max(0, total - cap) for total, cap in kinds)
        step("head_limit", amount - above, "Costs above the limit for their kind")

    for deduction in case.order:
        step(deduction.value, _apply(deduction, amount, case), _DETAILS[deduction])

    return Settlement(insurer=amount, person=bill.total - amount, steps=tuple(steps))


def _stay_ratio(case: Case, ward_ratio: Fraction, icu_ratio: Fraction) -> Fraction:
    """Ratio for linked charges. Bills rarely say which charges arose on ICU days."""
    icu = icu_ratio if case.room_rule.icu_cuts_other_charges else Fraction(1)
    ward_days, icu_days = case.bill.ward_days, case.bill.icu_days
    if not icu_days or not ward_days:
        return icu if icu_days else ward_ratio
    if case.stay_split == "whole_stay":
        return min(ward_ratio, icu)
    return (ward_ratio * ward_days + icu * icu_days) / (ward_days + icu_days)


_DETAILS = {
    Deduction.DEDUCTIBLE: "Deductible paid by you first",
    Deduction.COPAY: "Co-payment: your fixed share",
    Deduction.SUBLIMIT: "Limit for this treatment",
    Deduction.COVER: "Limit of the cover left this year",
}


def _apply(deduction: Deduction, amount: int, case: Case) -> int:
    match deduction:
        case Deduction.DEDUCTIBLE:
            return max(0, amount - case.deductible)
        case Deduction.COPAY:
            return round_paise(amount * (1 - case.copay_percent / 100))
        case Deduction.SUBLIMIT:
            return amount if case.sublimit is None else min(amount, case.sublimit)
        case Deduction.COVER:
            return min(amount, case.cover_left)


def possible_orders(
    case: Case, known: Sequence[tuple[Deduction, Deduction]] = ()
) -> list[tuple[Deduction, ...]]:
    """Every order of the steps that matter here, respecting the pairs the policy states."""
    active = [Deduction.COVER]
    if case.deductible:
        active.append(Deduction.DEDUCTIBLE)
    if case.copay_percent:
        active.append(Deduction.COPAY)
    if case.sublimit is not None:
        active.append(Deduction.SUBLIMIT)
    return [
        order
        for order in permutations(active)
        if all(
            order.index(first) < order.index(second)
            for first, second in known
            if first in order and second in order
        )
    ]


def simulate(base: Case, unknowns: Sequence[Unknown] = ()) -> Simulation:
    names = [unknown.key for unknown in unknowns]
    combinations = list(product(*(unknown.options for unknown in unknowns)))
    if len(combinations) > MAX_CASES:
        raise ValueError("Too many unknown facts to simulate. Ask for some of them first.")

    results: dict[tuple[str, ...], Settlement] = {}
    for labels in combinations:
        changes: dict[str, Any] = {}
        for unknown, label in zip(unknowns, labels, strict=True):
            changes |= unknown.options[label]
        results[labels] = settle(replace(base, **changes))

    causes = []
    for index, name in enumerate(names):
        groups: dict[tuple[str, ...], list[int]] = {}
        for labels, result in results.items():
            others = labels[:index] + labels[index + 1 :]
            groups.setdefault(others, []).append(result.insurer)
        effect = max(max(values) - min(values) for values in groups.values())
        if effect:
            causes.append(Cause(name, effect))

    ordered = sorted(results.values(), key=lambda result: result.insurer)
    return Simulation(
        low=ordered[0],
        high=ordered[-1],
        causes=tuple(sorted(causes, key=lambda cause: -cause.effect)),
        cases=len(results),
    )
