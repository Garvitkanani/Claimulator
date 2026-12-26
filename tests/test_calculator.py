"""Worked examples and properties of the claim calculator."""

from dataclasses import replace
from fractions import Fraction
from itertools import pairwise

import pytest
from hypothesis import given
from hypothesis import strategies as st

from claimulator.money import AMOUNT, format_rupees, parse_amount, rupees
from claimulator.reasoning.calculator import (
    Bill,
    Case,
    Deduction,
    Head,
    Penalty,
    RoomRule,
    Unknown,
    possible_orders,
    settle,
    simulate,
)

R = rupees
LINKED = frozenset({Head.DOCTOR, Head.THEATRE, Head.NURSING})
PROPORTIONATE = RoomRule(Penalty.PROPORTIONATE, LINKED)

# An invented bill of ₹2,00,000: five days in a ₹10,000 room.
BILL = Bill(
    {
        Head.ROOM: R(50_000),
        Head.DOCTOR: R(60_000),
        Head.THEATRE: R(30_000),
        Head.MEDICINES: R(25_000),
        Head.CONSUMABLES: R(10_000),
        Head.DIAGNOSTICS: R(20_000),
        Head.NON_MEDICAL: R(5_000),
    },
    ward_days=5,
)
AROGYA = Case(
    BILL,
    cover_left=R(500_000),
    room_rule=PROPORTIONATE,
    ward_cap=R(5_000),
    copay_percent=Fraction(5),
)


def test_arogya_sanjeevani_2024_wording():
    result = settle(AROGYA)
    assert result.insurer == R(118_750)
    assert result.person == R(81_250)
    assert [s.key for s in result.steps] == ["non_medical", "room_limit", "proportionate", "copay"]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        # The 2020 filing exempts only medicines from the cut.
        (
            {
                "room_rule": RoomRule(
                    Penalty.PROPORTIONATE, LINKED | {Head.CONSUMABLES, Head.DIAGNOSTICS}
                )
            },
            104_500,
        ),
        ({"differential_billing": False}, 161_500),
        ({"ward_cap": None, "copay_percent": Fraction(0)}, 195_000),
        ({"ward_cap": None, "copay_percent": Fraction(0), "non_medical_covered": True}, 200_000),
        (
            {
                "room_rule": RoomRule(Penalty.SHARE_OF_CLAIM, share_percent=Fraction(10)),
                "copay_percent": Fraction(0),
            },
            175_500,
        ),
    ],
)
def test_the_same_bill_under_other_rules(changes, expected):
    assert settle(replace(AROGYA, **changes)).insurer == R(expected)


def test_room_at_exactly_the_limit_is_not_cut():
    bill = Bill({Head.ROOM: R(25_000), Head.DOCTOR: R(10_000)}, ward_days=5)
    assert settle(replace(AROGYA, bill=bill, copay_percent=Fraction(0))).insurer == R(35_000)


def test_optima_secure_does_not_cut_linked_charges_on_icu_days():
    bill = Bill({Head.ICU: R(30_000), Head.DOCTOR: R(40_000)}, icu_days=2)
    case = Case(bill, R(500_000), PROPORTIONATE, icu_cap=R(10_000))
    assert settle(case).insurer == R(60_000)
    cutting = replace(PROPORTIONATE, icu_cuts_other_charges=True)
    assert settle(replace(case, room_rule=cutting)).insurer == round(R(20_000) + R(40_000) * 2 / 3)


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ((Deduction.DEDUCTIBLE, Deduction.COPAY, Deduction.COVER), 116_000),
        ((Deduction.COPAY, Deduction.DEDUCTIBLE, Deduction.COVER), 106_000),
    ],
)
def test_order_of_deductible_and_copay(order, expected):
    case = Case(
        Bill({Head.OTHER: R(195_000)}),
        R(500_000),
        deductible=R(50_000),
        copay_percent=Fraction(20),
        order=order,
    )
    assert settle(case).insurer == R(expected)


def test_care_supreme_applies_the_sublimit_after_copay():
    case = Case(
        Bill({Head.OTHER: R(100_000)}),
        R(500_000),
        copay_percent=Fraction(20),
        sublimit=R(40_000),
        order=(Deduction.DEDUCTIBLE, Deduction.COPAY, Deduction.SUBLIMIT, Deduction.COVER),
    )
    assert settle(case).insurer == R(40_000)
    other = (Deduction.SUBLIMIT, Deduction.COPAY, Deduction.COVER)
    assert settle(replace(case, order=other)).insurer == R(32_000)


def test_unstated_order_gives_the_full_range():
    base = Case(
        Bill({Head.OTHER: R(500_000)}),
        R(300_000),
        deductible=R(50_000),
        copay_percent=Fraction(20),
        sublimit=R(350_000),
    )
    options = {"-".join(o): {"order": o} for o in possible_orders(base)}
    result = simulate(base, [Unknown("order", options)])
    assert (result.low.insurer, result.high.insurer) == (R(190_000), R(300_000))


def test_known_pairs_limit_the_orders():
    base = Case(BILL, R(1), deductible=1, copay_percent=Fraction(5))
    known = [(Deduction.DEDUCTIBLE, Deduction.COPAY), (Deduction.COPAY, Deduction.COVER)]
    assert possible_orders(base, known) == [
        (Deduction.DEDUCTIBLE, Deduction.COPAY, Deduction.COVER)
    ]


def test_the_question_asked_next_is_the_one_that_matters_most():
    result = simulate(
        AROGYA,
        [
            Unknown("billing", {"yes": {}, "no": {"differential_billing": False}}),
            Unknown("extras", {"no": {}, "yes": {"non_medical_covered": True}}),
            Unknown("irrelevant", {"a": {}, "b": {}}),
        ],
    )
    assert [cause.key for cause in result.causes] == ["billing", "extras"]
    assert result.causes[0].effect == R(42_750)


amounts = st.integers(0, 30_000_000)
cases = st.builds(
    lambda charges, days, icu, cap, icu_cap, ded, copay, sub, cover, order, split, billing: Case(
        Bill(dict(zip(Head, charges, strict=True)), ward_days=days, icu_days=icu),
        cover_left=cover,
        room_rule=replace(PROPORTIONATE, icu_cuts_other_charges=billing),
        ward_cap=cap,
        icu_cap=icu_cap,
        differential_billing=billing,
        stay_split=split,
        deductible=ded,
        copay_percent=Fraction(copay),
        sublimit=sub,
        order=tuple(order),
    ),
    st.lists(amounts, min_size=len(Head), max_size=len(Head)),
    st.integers(1, 30),
    st.integers(1, 30),
    st.none() | st.integers(1, 3_000_000),
    st.none() | st.integers(1, 3_000_000),
    amounts,
    st.integers(0, 100),
    st.none() | amounts,
    st.integers(0, 200_000_000),
    st.permutations(list(Deduction)),
    st.sampled_from(["by_days", "whole_stay"]),
    st.booleans(),
)


@given(cases)
def test_shares_add_up_and_stay_in_bounds(case):
    result = settle(case)
    assert result.insurer + result.person == case.bill.total
    assert 0 <= result.insurer <= min(case.bill.total, case.cover_left)
    if result.steps:
        assert result.steps[0].before == case.bill.total
        assert result.steps[-1].after == result.insurer
        assert all(a.after == b.before for a, b in pairwise(result.steps))
        assert all(step.removed > 0 for step in result.steps)


@given(cases, st.integers(1, 5_000_000))
def test_costlier_terms_never_pay_more(case, extra):
    paid = settle(case).insurer
    assert settle(replace(case, deductible=case.deductible + extra)).insurer <= paid
    more = min(Fraction(100), case.copay_percent + 5)
    assert settle(replace(case, copay_percent=more)).insurer <= paid
    assert settle(replace(case, cover_left=case.cover_left + extra)).insurer >= paid
    if case.ward_cap is not None:
        assert settle(replace(case, ward_cap=case.ward_cap + extra)).insurer >= paid
        assert settle(replace(case, ward_cap=None)).insurer >= paid
    assert settle(replace(case, differential_billing=False)).insurer >= paid


@given(cases, st.integers(1, 5_000_000))
def test_unpaid_items_only_raise_the_persons_share(case, extra):
    charges = dict(case.bill.charges)
    charges[Head.NON_MEDICAL] += extra
    dearer = replace(case, bill=replace(case.bill, charges=charges))
    assert settle(dearer).insurer == settle(case).insurer


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("₹2,00,000", 200_000),
        ("Rs. 5 lakh", 500_000),
        ("Rs.40,000/-", 40_000),
        ("a 10k room", 10_000),
        ("INR 1.5 crore", 15_000_000),
        ("5L cover", 500_000),
        ("no amount", None),
    ],
)
def test_reading_amounts(text, expected):
    assert parse_amount(text) == (None if expected is None else R(expected))


def test_percentages_are_not_amounts():
    assert [m[0] for m in AMOUNT.finditer("5% of Rs. 10,000")] == ["Rs. 10,000"]


@pytest.mark.parametrize(
    ("paise", "expected"),
    [(0, "₹0"), (99_900, "₹999"), (R(1_234_567), "₹12,34,567"), (R("1234.5"), "₹1,234.50")],
)
def test_indian_grouping(paise, expected):
    assert format_rupees(paise) == expected


@given(st.integers(0, 10**13))
def test_formatted_amounts_read_back(paise):
    assert parse_amount(format_rupees(paise)) == paise
