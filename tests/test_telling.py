"""What the model says about the figures of a message, and what code makes of it."""

from dataclasses import replace

import pytest
from tests.helpers import Scripted, doc, policy

from claimulator.conversation.assistant import Chat
from claimulator.conversation.telling import figures_in, tell
from claimulator.knowledge.clauses import Kind
from claimulator.money import rupees as R
from claimulator.reasoning.calculator import Head


def read(message: str, *labels: str, illness: str = "", wants: str = "amount"):
    figures = figures_in(message)
    assert len(figures) == len(labels), [f.text for f in figures]
    named = {f"{n}: {f.text}": x for n, (f, x) in enumerate(zip(figures, labels, strict=True), 1)}
    reply = {"illness": illness, **named, "wants": wants}
    told = tell(Scripted(reply), message)  # pyright: ignore[reportArgumentType]
    assert told
    return told


@pytest.mark.parametrize(
    ("message", "figures"),
    [
        ("Room 3800/day for 5 days, SI 5L", [R(3_800), 5, R(500_000)]),
        ("policy is 2 years 8 months old", [974]),
        ("two stents 45,000 each", [R(90_000)]),
        ("20% co-pay, bill 1,45,000", [20, R(145_000)]),
        ("policy number 2805/4471, admitted 14/03/2026", []),
        ("I am 67 and stayed a night at 4,000 a day", [R(4_000)]),
    ],
)
def test_code_finds_every_figure(message, figures):
    assert [figure.value for figure in figures_in(message)] == figures


def test_a_price_for_one_day_counts_for_the_stay():
    told = read(
        "3 nights, room 4,500 a day, whole bill 1,05,000, cover 5 lakh",
        "days_in_hospital", "room_for_one_day", "whole_bill", "sum_insured",
    )  # fmt: skip
    assert told.charges == {Head.ROOM: R(13_500), Head.OTHER: R(91_500)}
    assert told.days == {Head.ROOM: 3} and told.figures == {"sum_insured": R(500_000)}


def test_a_label_that_the_words_do_not_support_is_dropped():
    assert read("40% burns, bill 80,000", "co_payment", "whole_bill").figures == {}
    first = read("surgery 45k, medicines 5k", "whole_bill", "medicines")
    assert first.total == 0 and sum(first.charges.values()) == R(50_000)
    earlier = read("Papa's claim used up 6 lakh. Now 80,000", "whole_bill", "whole_bill")
    assert earlier.figures == {"cover_used": R(600_000)} and earlier.total == R(80_000)


def test_a_role_is_offered_only_with_its_word():
    from claimulator.reasoning.prompts import message_schema

    offered = message_schema("surgery 45k", [("money", "45k", False)])["properties"]["1: 45k"][
        "enum"
    ]
    assert not {"deductible", "sum_insured", "ambulance", "icu_whole_stay"} & set(offered)
    assert "surgery_or_theatre" in offered


def test_costs_outside_the_days_of_the_policy_are_left_out():
    message = "5 lakh cover. Dengue bill 80,000. Medicines 3 months after discharge 4,000. What will they pay?"
    figures = figures_in(message)
    labels = ["sum_insured", "whole_bill", "other_time", "medicines"]
    reply = {"illness": "dengue", "wants": "amount"}
    reply |= {f"{n}: {f.text}": x for n, (f, x) in enumerate(zip(figures, labels, strict=True), 1)}
    turn = Chat([doc(policy("arogya_digit"))], Scripted(reply)).say(message)  # pyright: ignore[reportArgumentType]
    assert "Of your ₹80,000 bill" in turn.text and "I left out ₹4,000" in turn.text
    assert any(note.startswith("I read this from your message:") for note in turn.notes)


def test_a_corrected_amount_takes_the_place_of_the_wrong_one():
    assert read("it was 5,800, not 4,800", "medicines", "medicines").instead == (R(4_800), R(5_800))


def test_without_a_usable_reply_the_rules_read_the_message():
    message = (
        "5 lakh cover. Dengue, room 3,000 a day for 2 days, medicines 8,000. What will they pay?"
    )
    turn = Chat([doc(policy("arogya_digit"))], Scripted("no json")).say(message)  # pyright: ignore[reportArgumentType]
    assert "Of your ₹14,000 bill for dengue" in turn.text


def test_a_refill_makes_a_range_and_never_a_promise():
    message = "Care Supreme 7 lakh, already claimed 6,50,000 this year. Stroke, bill 3,80,000. What will they pay?"
    turn = Chat([doc(policy("care_supreme"))], None).say(message)
    low, high = turn.estimates[0].simulation.low.insurer, turn.estimates[0].simulation.high.insurer
    assert (low, high) == (R(50_000), R(380_000))
    assert "whether a bonus or a refill adds to your cover" in turn.text


def test_an_illness_that_only_the_policy_names_comes_with_a_doubt():
    message = "5 lakh cover. Varicocele operation 74,000 all in. What will they pay?"
    reply = {
        "1: 5 lakh": "sum_insured",
        "2: 74,000": "whole_bill",
        "illness": "varicocele",
        "wants": "amount",
    }
    chat = Chat([doc(policy("arogya_digit"))], Scripted(reply))  # pyright: ignore[reportArgumentType]
    first, *rest = chat.shelf.index.clauses
    listed = replace(first, kind=Kind.WAITING, text="24 months: hydrocele, varicocele")
    chat.shelf.index.clauses = [listed, *rest]
    turn = chat.say(message)
    assert turn.parts[0].text.startswith("It may pay nothing.") and turn.parts[0].sources
    assert turn.parts[1].text.startswith("If it is covered: of your")


def test_another_fact_is_no_reply_to_our_question():
    talk = Chat([doc(policy("care_supreme"))], None)
    talk.say("5 lakh cover, dengue, bill 80,000. What will they pay?")
    talk.session.asking = "copay"
    turn = talk.say("the deductible is 25,000")
    assert turn.estimates[0].simulation.high.insurer == R(55_000)


def test_the_first_year_says_nothing_about_the_first_days():
    assert [f.text for f in figures_in("first year of the policy, 8 months gone")] == ["8 months"]
    assert figures_in("BP shot up to 220") == []
