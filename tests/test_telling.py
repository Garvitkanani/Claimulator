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


def said(*messages: str, name: str = "arogya_digit"):
    """The last reply, read by the rules alone, and the most that it promises."""
    chat = Chat([doc(policy(name))], None)
    turn = [chat.say(message) for message in messages][-1]
    return chat, turn, turn.estimates[0].simulation.high.insurer if turn.estimates else None


CASE = "5 lakh cover, dengue, room 4,000 a day for 3 days, medicines 8,000. What will they pay?"


def test_the_price_of_a_room_never_lifts_a_printed_limit():
    room = (
        "5 lakh cover, dengue, room 12,000 a day for 4 days, medicines 8,000. What will they pay?"
    )
    plain, shared = said(room)[2], said(room.replace("room", "twin sharing is 12,000, room"))[2]
    assert plain == shared
    chat, _, _ = said("My claim is allowed but stuck at 50,000", name="care_supreme")
    assert chat.session.money.room_limit is None


def test_another_illness_is_another_case():
    first = "5 lakh cover, policy 10 days old, I had an accident, leg fracture, bill 60,000. What will they pay?"
    chat, turn, _ = said(first, "Now another claim: typhus fever, bill 90,000. What will they pay?")
    assert chat.session.situation.accident is None and "fracture" not in turn.text
    assert turn.parts[0].text.startswith(
        "Unless an accident caused it, the policy pays nothing yet."
    )


def test_a_price_for_the_whole_stay_is_not_multiplied():
    chat, _, _ = said(CASE, "no, the room was 18,000 for the whole stay")
    assert chat.session.money.charges[Head.ROOM] == R(18_000)


def test_a_total_includes_its_parts():
    told = read(
        "Total bill 1,00,000 including surgery 60,000, no extra riders",
        "whole_bill",
        "surgery_or_theatre",
    )
    assert sum(told.charges.values()) == R(100_000)
    told = read(
        "Total 1,00,000 including surgery 60,000, and ambulance 2,000 extra",
        "whole_bill",
        "surgery_or_theatre",
        "ambulance",
    )
    assert sum(told.charges.values()) == R(102_000)


def test_not_knowing_a_deductible_is_not_having_none():
    from claimulator.conversation.understanding import read_own_covers

    assert read_own_covers("I have no idea about my co-pay or deductible") == {}
    assert read_own_covers("without checking the deductible papers") == {}
    assert read_own_covers("no, deductible is 25,000") == {}
    assert read_own_covers("no other co-pay, no voluntary deductible") == {
        "copay": 0,
        "deductible": 0,
    }
    assert read_own_covers("no copay/deductible") == {"copay": 0, "deductible": 0}


def test_a_reply_with_a_correction_sets_both():
    chat = Chat([doc(policy("care_supreme"))], None)
    chat.say("5 lakh cover, dengue, medicines 8,000, tests 4,000. What will they pay?")
    chat.session.asking = "deductible"
    chat.say("no deductible, and medicines were 30,000")
    assert chat.session.money.deductible == 0
    assert chat.session.money.charges[Head.MEDICINES] == R(30_000)


@pytest.mark.parametrize(
    ("message", "fact", "value"),
    [
        ("a burst appendix", "accident", None),
        ("a tyre burst and we hit a wall", "accident", True),
        ("not an accident, platelets fell", "accident", False),
        ("I had no insurance before", "pre_existing", None),
        ("no claims before", "pre_existing", None),
        ("no policy before that", "pre_existing", None),
        ("no sugar or BP before I bought it", "pre_existing", False),
        ("Please tell me if it is covered", "declared", None),
        ("The doctor told me to stay", "declared", None),
        ("I told them about it", "declared", True),
        ("I did not tell the company", "declared", False),
    ],
)
def test_ordinary_words_set_no_facts(message, fact, value):
    from claimulator.conversation.understanding import read_situation

    assert read_situation(message).get(fact) is value


def test_costs_that_came_too_late_never_count():
    bill = "5 lakh cover, dengue, bill 80,000. What will they pay?"
    chat, turn, most = said(bill, "medicines 4,000 six months after discharge")
    assert (
        sum(chat.session.money.charges.values()) == R(80_000) and "I left out ₹4,000" in turn.text
    )
    late = (
        "Another claim: cataract, medicines 4,000 six months after discharge. What will they pay?"
    )
    _, turn, most = said(bill, late)
    assert most is None and "I left out ₹4,000" in turn.text


def test_a_hostile_number_neither_crashes_nor_stalls():
    import time

    began = time.perf_counter()
    for message in (
        "policy " + "9" * 400 + " years",
        "9" * 4000,
        "bill" + " " * 4000 + "x",
        "9," * 2000,
    ):
        said(message)
    assert time.perf_counter() - began < 3


def test_a_cost_beside_a_plan_with_a_cover_is_that_cost_alone():
    from claimulator.conversation.understanding import read_charges, read_sum_insured

    message = "Father was admitted, the ambulance cost 7,500. Our plan is Supreme with 15 lakh. What do we get for the ambulance?"
    assert read_sum_insured(message) == R(1_500_000)
    assert read_charges(message)[0] == {Head.AMBULANCE: R(7_500)}


def test_a_price_beside_the_word_room_is_for_one_day():
    named = read(
        "5 days in a 4,500 room, tests 8,000", "days_in_hospital", "room_whole_stay", "tests"
    )
    assert named.charges[Head.ROOM] == R(22_500)
    times = read("room 5,000 x 6, visits 800 x 5", "room_whole_stay", "doctor_or_surgeon")
    assert times.charges == {Head.ROOM: R(30_000), Head.DOCTOR: R(4_000)}
    assert times.days == {Head.ROOM: 6}


def test_a_surgeon_is_no_theatre():
    """Some policies limit the fees of doctors on their own."""
    told = read("surgeon 1,10,000, operation 40,000", "surgery_or_theatre", "surgery_or_theatre")
    assert told.charges == {Head.DOCTOR: R(110_000), Head.THEATRE: R(40_000)}
