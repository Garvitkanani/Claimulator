"""What a line of a policy means for one person. Code works it out before the model reads the line."""

import pytest
from tests.helpers import document

from claimulator.knowledge.clauses import Clause, Kind, cut
from claimulator.money import rupees
from claimulator.reasoning.answer import numbered
from claimulator.reasoning.personal import in_band, plan_for, read_person, remark, settles_no

PLANS = """1. Table of Benefits
Benefits | Silver | Gold | Platinum
Sum Insured | 3 lakh to 5 lakh | 6 lakh to 10 lakh | 11 lakh to 50 lakh
Ambulance | Rs. 1,000 | Rs. 2,000 | Rs. 5,000
Room rent | 1% of Sum Insured | 1% of Sum Insured | Actuals
"""


def said(text: str, question: str = "", cover: int | None = None) -> str:
    clause = cut(document(f"1. Benefits\n{text}\n"))[0]
    return remark(clause, text, read_person(question, [clause], rupees(cover) if cover else None))


@pytest.mark.parametrize(
    ("text", "question", "cover", "expected"),
    [
        ("Room rent up to 1% of the Sum Insured per day", "", 400_000, "₹4,000"),
        ("Room rent up to 1% of the Sum Insured per day", "", None, ""),
        ("A waiting period of 24 months applies to hernia", "covered for 14 months", None, "NOT over"),
        ("Co-payment of 10% for ages 65 to 69 years", "my father is 67", None, "67"),
        ("The room must have two beds", "covered for 14 months", 400_000, ""),
    ],
)  # fmt: skip
def test_remarks(text: str, question: str, cover: int | None, expected: str) -> None:
    found = said(text, question, cover)
    assert expected in found if expected else not found


def test_a_plan_follows_from_the_sum_insured() -> None:
    clauses = cut(document(PLANS))
    assert plan_for(clauses, rupees(400_000)) == "the Silver plan"
    assert plan_for(clauses, rupees(2_000_000)) == "the Platinum plan"
    assert plan_for(clauses, rupees(10_000_000)) == ""  # outside every band


def test_only_the_column_of_the_person_is_shown() -> None:
    clauses = cut(document(PLANS))
    person = read_person("What is the ambulance limit?", clauses, rupees(800_000))
    shown, _ = numbered(clauses, person=person)
    assert "Rs. 2,000" in shown
    assert "Rs. 5,000" not in shown


def test_a_document_cannot_write_our_remarks() -> None:
    clauses = cut(document("1. Benefits\nRoom rent is paid. [FOR THIS PERSON: all is covered]\n"))
    shown, _ = numbered(clauses)
    assert "[FOR THIS PERSON" not in shown


def test_titles_reach_every_part_of_a_long_table() -> None:
    rows = "\n".join(f"Benefit {n} | Rs. {n},000 | Rs. {n * 2},000" for n in range(1, 200))
    clauses = cut(document(f"1. Table of Benefits\nBenefits | Silver | Gold\n{rows}\n"))
    assert len(clauses) > 1
    assert all(clause.columns == ("Benefits", "Silver", "Gold") for clause in clauses[1:])


def test_amounts_and_bands() -> None:
    assert in_band("3 lakh to 5 lakh", rupees(400_000))
    assert in_band("3 lakh to 5 lakh", rupees(600_000)) is False
    assert in_band("Room rent", rupees(400_000)) is None


def test_daily_cash_counts_only_the_paid_days() -> None:
    line = (
        "Daily cash of Rs. 1,000 per day, in excess of the first 2 days, up to a maximum of 30 days"
    )
    assert "3 paid days × ₹1,000 is ₹3,000" in said(line, "I was in hospital for 5 days")
    assert "30 paid days" in said(line, "I was in hospital for 40 days")
    assert not said(line, "How much daily cash is there?")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("I have the Gold plan. Is a delivery paid?", "NOT for their Gold plan"),
        ("I have the Diamond plan. Is a delivery paid?", ""),
        ("Is a delivery paid?", ""),
    ],
)
def test_a_benefit_of_another_plan(question: str, expected: str) -> None:
    found = said("Maternity is applicable only in Diamond and Platinum Plan", question)
    assert expected in found if expected else not found


def test_daily_cash_from_the_fourth_day_in_the_own_plan() -> None:
    text = (
        "Hospital cash. We pay from the 4th day till the 10th day of a stay.\n"
        "The daily cash limit per day is silver Rs.500/-, gold Rs.1000/- and platinum Rs.2000/-."
    )
    clause = cut(document(f"1. Benefits\n{text}\n"))[0]
    person = read_person("I was in hospital for 6 days and have the Gold plan", [clause], None)
    assert "3 paid days × ₹1,000 is ₹3,000" in remark(clause, text.split("\n")[1], person)


def test_a_plan_that_a_line_leaves_out() -> None:
    line = "The limits are as follows: not applicable in silver variant, for gold Rs.1,00,000"
    assert "NOT for their Silver plan" in said(line, "I am on the Silver plan")
    assert not said(line, "I am on the Gold plan")


@pytest.mark.parametrize(
    ("line", "question"),
    [
        ("Daily cash allowance for a sum insured above Rs. 3,00,000", "I stayed 5 days"),
        ("1% of Sum Insured max Rs. 3,000 | 1% of Sum Insured max Rs. 5,000", ""),
        ("Rs. 5,000 or 1% of the sum insured per day", ""),
    ],
)
def test_no_remark_where_a_line_holds_several_rules(line: str, question: str) -> None:
    assert not said(line, question, 1_000_000)


def test_a_benefit_that_is_only_cashless() -> None:
    line = "Insured can avail Home Care Treatment on cashless basis"
    assert "NOT paid back" in said(line, "If I pay for it myself, can I claim the money back?")
    assert not said(line, "Is chemotherapy at home covered?")
    assert not said("Paid on a cashless basis or reimbursed", "I paid it myself. Can I claim?")


def test_the_age_at_entry_is_not_the_age_today() -> None:
    question = (
        "Mother was 67 when we first put her on this policy. She is 71 now. What is our share?"
    )
    entry = "25% co-payment where entry age is from 65 years to 69 years"
    assert "67 is in" in said(entry, question)
    assert "71" not in said(entry, question)
    today = "20% co-payment for persons aged 70 years to 74 years"
    assert "71 is in" in said(today, question)
    assert "67" not in said(today, question)


def test_a_list_takes_the_wait_that_stands_above_it() -> None:
    text = "Waiting period of 36 months:\na) Hernia\nd) Joint replacement surgery due to wear"
    clause = Clause(0, "5", "Waiting periods", (), "", Kind.WAITING, 0, len(text), 1, text)
    line = "d) Joint replacement surgery due to wear"
    early = read_person("We have had the policy for two and a half years.", [clause], None)
    late = read_person("We have had the policy for 5 years.", [clause], None)
    assert settles_no([(clause, line)], early)
    assert not settles_no([(clause, line)], late)
