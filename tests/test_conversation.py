"""Chat turns. Most of them need no language model."""

import re
import tomllib
from datetime import date, timedelta

import pytest
from evals.run import HERE, claim_cases, whole_bill, worth
from tests.helpers import Scripted, doc, pdf, photo, policy, sample

from claimulator import dates
from claimulator.conversation import understanding as read
from claimulator.conversation.asks import ASKS, read_reply
from claimulator.conversation.assistant import Chat
from claimulator.conversation.bill import _sure, added_up, biggest, label, read_bill
from claimulator.conversation.library import Shelf, read_schedule
from claimulator.documents.reader import read_pdf, to_pdf
from claimulator.knowledge.nature import Nature
from claimulator.knowledge.terms import checked_facts, find_treatment, treatments
from claimulator.money import rupees as R
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.verdict import Outcome
from claimulator.storage.vault import VaultError


def chat(name="arogya_digit", profile=None, saved=None, others=()):
    opened = doc(policy(name), "p", **(profile or {}))
    assert opened.verified
    keep = (lambda key, values: saved.append(values)) if saved is not None else lambda *_: None
    return Chat([opened, *others], None, save=keep)


def outcomes(turn):
    return [str(verdict.outcome) for verdict in turn.verdicts]


@pytest.mark.parametrize(
    ("message", "kind", "treatment"),
    [
        ("Is cataract covered?", "cover", "cataract"),
        ("will they pay for my knee replacement", "cover", "joint_replacement"),
        ("I got dengue ten days after buying the policy. Will they pay?", "cover", "dengue"),
        ("Hi", "chat", None),
        ("What is my room rent limit?", "ask", None),
        ("How much does it pay for cataract?", "ask", "cataract"),
        ("When is hernia covered?", "ask", "hernia"),
        ("Calculate a claim", "claim", None),
        ("How much of this bill will my policy pay?", "claim", None),
        ("My hospital bill is 2 lakh, how much will I get?", "claim", None),
        ("How much do they pay for a road ambulance?", "ask", None),
        ("Is cataract surgery in Dubai covered?", "ask", "cataract"),
        ("My cover is 5 lakh. How much will they pay for my room per day?", "ask", None),
        ("If I get dengue again this year, can the refilled amount be paid?", "ask", "dengue"),
        ("Summarise it", "write", None),
        ("Compare them side by side", "compare", None),
        ("Write an email to the insurer about this", "write", None),
    ],
)
def test_messages_are_routed_by_fixed_rules(message, kind, treatment):
    meaning = read.understand(message, policy=True, several=True)
    assert (meaning.kind, meaning.treatment) == (kind, treatment)


@pytest.mark.parametrize(
    ("message", "kind", "form"),
    [
        ("Summarise both", "write", "summary"),
        ("Summarise the differences", "compare", ""),
        ("How much rent do I pay over the whole 11 months?", "compute", ""),
        ("What is 10% of the deposit?", "compute", ""),
        ("Until what date can I return it?", "compute", ""),
        ("How much do I have to pay and until when?", "ask", ""),
        ("Who is the owner?", "ask", ""),
        ("Give me the deadlines in a table", "write", "table"),
    ],
)
def test_requests_about_any_document_are_routed_too(message, kind, form):
    meaning = read.understand(message, policy=False, other=True, several=True)
    assert (meaning.kind, meaning.form) == (kind, form)


def test_a_wish_for_other_words_is_about_the_last_reply():
    for message in (
        "Shorter please",
        "Now in Hindi",
        "Put that in a table",
        "Now as bullet points",
    ):
        assert read.understand(message, other=True, before="The rent is 5,000.").again, message
    assert not read.understand("Shorter please", other=True).again  # there is no last reply
    for message in ("What are the deadlines? Put them in a table", "Give me the dates as a table"):
        assert not read.understand(message, other=True, before="The rent is 5,000.").again, message


@pytest.mark.parametrize(
    ("text", "days"),
    [("2 years", 730), ("18 months", 547), ("a year", 365), ("1.5 years", 547), ("10 days", 10),
     ("half a year", 182), ("ten days", 10), ("long ago", None)],
)  # fmt: skip
def test_durations(text, days):
    assert dates.read_duration(text) == days


@pytest.mark.parametrize("text", ["5/4/2023", "05-04-2023", "5 April 2023", "2023-04-05"])
def test_dates_use_the_indian_order(text):
    assert dates.read_date(text) == date(2023, 4, 5)


def test_impossible_dates_are_refused():
    assert dates.read_date("31/02/2024") is None


def test_charges_are_read_from_words():
    charges, days = read.read_charges(
        "room 50,000 for 5 days, surgeon 60k, medicines 25,000 and gloves 5,000"
    )
    assert charges == {
        Head.ROOM: R(50_000), Head.DOCTOR: R(60_000), Head.MEDICINES: R(25_000),
        Head.NON_MEDICAL: R(5_000),
    }  # fmt: skip
    assert days == {Head.ROOM: 5}


@pytest.mark.parametrize(
    "case", [c for c in claim_cases() if "miss" not in c], ids=lambda case: case["say"][-1][:60]
)
def test_a_claim_in_plain_words_gets_the_amount_worked_out_by_hand(case):
    talk = chat(case["policy"])
    turn = [talk.say(message) for message in case["say"]][-1]
    paid = [0, 0]
    if not any(verdict.outcome is Outcome.NOT_COVERED for verdict in turn.verdicts):
        (result,) = turn.estimates
        paid = [result.simulation.low.insurer, result.simulation.high.insurer]
    assert paid == [worth(case["low"]), worth(case["high"])]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("4 lakh of my cover is already used", {"cover_used": R(400_000)}),
        ("we have used up 50,000 this year", {"cover_used": R(50_000)}),
        ("only 1 lakh is left", {"cover_left": R(100_000)}),
        ("I claimed 2 lakh last year", {}),
        ("How much have I used?", {}),
    ],
)
def test_used_cover_is_read_from_words(message, expected):
    assert read.read_figures(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("gloves and masks 5,000", {Head.NON_MEDICAL: R(5_000)}),
        ("room 5,000 x 4 days", {Head.ROOM: R(20_000)}),
        ("room 4,000 a day for 2 days, physio 900", {Head.ROOM: R(8_000), Head.OTHER: R(900)}),
        ("my room limit is 4,000, surgeon 9,000", {Head.DOCTOR: R(9_000)}),
        ("total bill 90,000: surgeon 90,000", {Head.DOCTOR: R(90_000)}),
        ("surgeon 9,000 and I paid an advance of 5,000", {Head.DOCTOR: R(9_000)}),
    ],
)
def test_no_charge_is_lost_or_invented(message, expected):
    assert read.read_charges(message)[0] == expected


def test_a_coverage_question_gets_its_conditions_at_once_and_ends_covered():
    talk = chat()
    turn = talk.say("Is dengue covered?")
    assert outcomes(turn) == ["Unclear"]
    assert sum(part.kind == "open" for part in turn.parts) >= 3  # no interview first
    assert sum(part.kind == "ask" for part in turn.parts) == 1
    replies = {"days_covered": "5 years", "accident": "no", "pre_existing": "no", "stay": "2 days",
               "special": "no"}  # fmt: skip
    asked = []
    while talk.session.asking:
        asked.append(talk.session.asking)
        turn = talk.say(replies[talk.session.asking])
    assert len(asked) == len(set(asked))
    assert outcomes(turn) == ["Covered"]
    assert turn.notes  # never a bare promise
    assert any(part.sources for part in turn.parts)


def test_one_sentence_can_hold_several_facts():
    talk = chat()
    talk.say("Is dengue covered?")
    talk.say(
        "I have had it for 5 years without a break, no accident, never had it before, 2 nights"
    )
    now = talk.session.situation
    assert (now.pre_existing, now.stay) == (False, "full")
    assert now.days_covered == 1826


def test_an_exclusion_needs_no_questions():
    turn = chat().say("Is pregnancy covered?")
    assert outcomes(turn) == ["Not covered"]
    assert not any(part.kind == "ask" for part in turn.parts)
    assert any(part.sources for part in turn.parts)


def test_each_check_of_a_verdict_shows_its_state_and_its_proof():
    def checks(message):
        shown = [p for p in chat().say(message).parts if p.kind in ("passed", "waiting", "open")]
        assert all(part.sources for part in shown)
        return [part.kind for part in shown]

    # Eight months: the 30 days are over, the 24 months are not, and three things are open.
    early = checks("Is cataract covered? I bought it 8 months ago")
    assert early == ["waiting", "open", "open", "open", "passed"]
    assert checks("Is maternity covered?") == []  # beside a "No", a tick would mislead


def test_not_sure_is_never_covered():
    for treatment in treatments().values():
        talk = chat()
        turn = talk.say(f"Is {treatment.words[0]} covered?")
        for _ in range(12):
            if not talk.session.asking:
                break
            turn = talk.say("Not sure")
        assert "Covered" not in outcomes(turn), treatment.name


def test_facts_in_the_question_are_used():
    talk = chat()
    talk.say("Is hernia surgery covered after 5 years?")
    assert talk.session.situation.days_covered == 1826
    talk.say("Is knee replacement covered if I fell in an accident?")
    assert talk.session.situation.accident is True


def test_facts_of_one_case_do_not_leak_into_the_next():
    talk = chat()
    talk.say("Is hernia surgery covered after an accident?")
    talk.say("Is cataract covered?")
    assert talk.session.situation.accident is None


def test_an_unchecked_policy_never_gets_a_verdict():
    talk = Chat(
        [doc("SECTION 1 BENEFITS\nWe pay hospital expenses of the Insured Person.\n" * 9)], None
    )
    turn = talk.say("Is maternity covered?")
    assert not turn.verdicts


CHARGES = (
    "room 50,000 for 5 days, surgeon 60,000, theatre 30,000, medicines 25,000, consumables 10,000,"
    " tests 20,000, gloves 5,000"
)


def test_a_claim_is_a_range_at_once_and_exact_after_one_reply():
    saved = []
    talk = chat(saved=saved)
    turn = talk.say(f"How much of my bill will they pay? {CHARGES}, my cover is 5 lakh")
    assert saved == [{"sum_insured": R(500_000)}]
    (result,) = turn.estimates
    assert result.simulation.low.insurer < result.simulation.high.insurer
    assert sum("I assumed no " in note for note in turn.notes) <= 1  # one line, not one for each
    assert talk.session.asking == "same_price"
    turn = talk.say("No")
    assert turn.estimates[0].text == "₹1,18,750"
    assert "₹2,00,000" in turn.text
    assert any(part.kind == "split" for part in turn.parts)
    assert any(part.kind == "row" and part.sources for part in turn.parts)


@pytest.mark.parametrize("name", ["arogya_digit", "care_supreme", "new_india_mediclaim"])
@pytest.mark.parametrize("cover", ["5 lakh", "1 lakh"])
def test_the_steps_of_a_claim_lead_from_the_bill_to_the_payout(name, cover):
    talk = chat(name)
    turn = talk.say(f"How much of my bill will they pay for cataract? {CHARGES}, cover {cover}")
    while turn:
        rows = [part.text.split(" | ") for part in turn.parts if part.kind == "row"]
        for amounts in list(zip(*rows, strict=True))[1:]:
            paise = [read.read_amount(a) or 0 for a in amounts]
            assert paise[0] - sum(paise[1:-1]) == paise[-1], amounts
        steps = [row[0] for row in rows[1:-1]]
        assert steps
        assert all(re.match(r"[^:.]{2,44}: \S", step) for step in steps), steps  # name and reason
        turn = talk.say("No") if talk.session.asking else None


def test_what_if_changes_one_fact_and_keeps_the_rest():
    talk = chat(profile={"sum_insured": R(500_000)})
    talk.say(f"How much of my bill will they pay? {CHARGES}")
    turn = talk.say("What if the room was 4,000 a day?")
    assert talk.session.money.charges[Head.ROOM] == R(20_000)
    assert talk.session.money.charges[Head.DOCTOR] == R(60_000)
    assert turn.estimates


def test_an_unknown_sum_insured_becomes_an_if():
    talk = chat()
    turn = talk.say("Calculate a claim: surgeon 60,000")
    assert any("assumed a sum insured of ₹5,00,000" in note for note in turn.notes)


def test_a_bill_in_the_chat_is_read_for_the_claim_and_its_figures_are_named():
    bill = doc(read_pdf(pdf(sample("hospital_bill"))), "b")
    schedule = doc(read_pdf(pdf(sample("policy_schedule"))), "s")
    assert (bill.nature, schedule.nature) == (Nature.BILL, Nature.SCHEDULE)
    turn = chat(others=[bill, schedule]).say("How much of this bill will my policy pay?")
    assert turn.estimates
    notes = " ".join(turn.notes)
    assert "₹1,50,350" in notes
    assert "Sum insured: ₹5,00,000" in notes  # taken from the schedule, so the person can object


def test_a_new_question_can_follow_at_any_time():
    talk = chat()
    talk.say("Is dengue covered?")
    assert talk.session.asking
    turn = talk.say("What is the limit for cataract?")
    assert turn.parts
    assert not turn.verdicts
    assert talk.session.asking is None


def test_every_question_can_be_answered_by_typing():
    samples = {"choice": "yes", "amount": "50,000", "number": "4", "duration": "2 years"}
    for fact, ask in ASKS.items():
        reply = "24 hours" if fact == "stay" else samples[ask.input]
        assert read_reply(fact, reply), fact
        for option, value in ask.options:
            assert read_reply(fact, option) == (fact, value)


@pytest.mark.parametrize(
    ("fact", "reply"),
    [("copay", "500"), ("ward_days", "900"), ("days_covered", "1000 years"), ("stay", "forever"),
     ("accident", "a red car"), ("sum_insured", "lots")],
)  # fmt: skip
def test_impossible_replies_are_not_taken(fact, reply):
    assert read_reply(fact, reply) is None


def test_limits_reach_the_model_already_worked_out():
    rules = chat("new_india_mediclaim").docs[0].rules
    assert rules
    question = "My sum insured is 5 lakh. What room rent is allowed?"
    facts = " ".join(
        text for text, _ in checked_facts(rules, question, read.read_sum_insured(question))
    )
    assert "up to ₹5,000 a day for a sum insured of ₹5,00,000" in facts
    assert "₹15,000" not in facts


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("with 10 lakh cover", R(1_000_000)),
        ("is a 2,000 test covered in my policy", None),
        ("hi", None),
    ],
)
def test_the_sum_insured_is_taken_from_a_question(text, amount):
    assert read.read_sum_insured(text) == amount


BILL = [
    ("CITY HOSPITAL", "", "Bill No 48213"),
    ("Particulars", "Days", "Amount"),
    ("Room Rent", "5", "50,000.00"),
    ("Surgeon Fee", "", "60,000.00"),
    ("Medicines", "", "25,000.00"),
    ("Total", "", "1,35,000.00"),
    ("Advance Paid", "", "50,000.00"),
]


@pytest.mark.parametrize("tilt", [0, 2])
def test_a_bill_photo_is_read_row_by_row(tilt):
    bill = read_bill(read_pdf(to_pdf([photo(BILL, tilt)])), None)
    assert [line.amount for line in bill.lines] == [R(50_000), R(60_000), R(25_000)]
    assert bill.printed_total == R(135_000)
    assert [line.head for line in bill.lines] == [Head.ROOM, Head.DOCTOR, Head.MEDICINES]


def test_the_model_sorts_only_the_lines_that_are_not_clear():
    rows = (
        "Room rent 5 days 50,000\nSurgeon fee 60,000\nDressing 2,000\nPackage 9,000\nTotal 1,21,000"
    )
    model = Scripted(
        {"items": [{"line": 1, "group": "consumables"}, {"line": 2, "group": "other"}]}
    )
    heads = [line.head for line in read_bill(read_pdf(pdf(rows)), model).lines]
    assert heads == [Head.ROOM, Head.DOCTOR, Head.CONSUMABLES, Head.OTHER]


def test_the_biggest_charges_are_sorted_by_code():
    lines = biggest(read_pdf(pdf(sample("hospital_bill"))), "What are the two biggest charges?")
    assert [(label(line), line.amount) for line in lines] == [
        ("Surgeon fee", R(45_000)), ("Room rent, single AC room", R(30_000)),
    ]  # fmt: skip


def test_a_schedule_photo_gives_values():
    table = [
        ("POLICY SCHEDULE", ""),
        ("First Inception Date", "01/04/2021"),
        ("Base Sum Insured (Rs.)", "10,00,000"),
        ("Aggregate Deductible", "50,000"),
    ]
    assert read_schedule(read_pdf(to_pdf([photo(table)]))) == {
        "start_date": "2021-04-01", "sum_insured": R(1_000_000), "deductible": R(50_000),
    }  # fmt: skip


def test_a_message_without_a_subject_keeps_the_last_one():
    talk = chat()
    hernia = "How long must I wait for a hernia operation?"
    for message in (hernia, "How many months?", "why so long?"):
        talk._earlier(message)
    assert talk.session.topic == hernia
    assert talk._earlier("Do they pay for an ambulance?") == hernia
    assert talk._earlier("How much?") == "Do they pay for an ambulance?"


def test_a_waiting_question_uses_the_earlier_treatment_only_without_a_subject_of_its_own():
    talk = chat()
    talk.say("How long must I wait for a hernia operation?")
    assert "24 months" in talk.say("How long do I have to wait?").text
    assert "Hernia" not in talk.say("When can I move to another insurer?").parts[0].text


def test_forgotten_values_no_longer_count():
    start = (date.today() - timedelta(days=1500)).isoformat()
    talk = chat(profile={"start_date": start, "sum_insured": R(500_000)})
    assert talk.session.situation.exact_time
    talk.docs[0].profile.clear()
    talk.forget()
    assert talk.session.situation.days_covered is None
    assert talk.session.money.sum_insured is None


def test_a_waiting_question_is_answered_by_code_without_the_model():
    talk = chat()
    turn = talk.say("How long must I wait for a hernia operation?")
    assert "24 months" in turn.text
    assert turn.parts[0].sources
    assert "36 months" in talk.say("I had sugar before I bought this. When is it covered?").text


def test_reading_a_reply_saves_nothing_and_a_date_becomes_the_start_date():
    assert read_reply("days_covered", "5 April 2023") == ("start_date", "2023-04-05")
    talk = chat()
    talk.say("Is cataract covered?")
    talk.session.asking = "days_covered"
    talk.say("5 April 2023")
    assert talk.session.situation.exact_time


@pytest.mark.parametrize(
    ("message", "builds"),
    [
        ("Second year?", True),
        ("what about ICU", True),
        ("two of them", True),
        ("How much?", True),
        ("Is LASIK covered?", False),
        ("What is the icu limit?", False),
        ("I got a fever in the first week. Will they pay?", False),
    ],
)
def test_a_message_that_needs_the_one_before_is_recognised(message, builds):
    assert read.builds_on(message) is builds


def test_an_unrelated_earlier_question_stays_out_unless_nothing_is_found():
    talk = chat()
    talk.model = Scripted(*['{"evidence": [], "answer": ""}'] * 5)

    def searched(message):
        turn = talk.say(message)
        return turn, [s["earlier"] for s in talk.traces[-1]["steps"] if s["step"] == "searched"]

    first = "What is the limit for an ambulance?"
    assert searched(first)[1] == [""]
    turn, earlier = searched("What happens to my bonus after a claim?")
    assert earlier == ["", first]  # on its own first, then together
    assert not any("together" in note for note in turn.notes)  # which found nothing either
    turn, earlier = searched("and for my wife?")
    assert earlier == ["What happens to my bonus after a claim?"]
    assert any("together" in note for note in turn.notes)


@pytest.mark.parametrize(
    ("message", "earlier", "full"),
    [
        ("And cataract?", "Is hernia covered?", "Is cataract covered?"),
        ("what about a hernia", "Is cataract covered?", "Is a hernia covered?"),
        ("And cataract after 2 years?", "Is hernia covered?", "Is cataract after 2 years covered?"),
        ("And cataract surgery abroad?", "Is hernia covered?", "And cataract surgery abroad?"),
        ("And how long for cataract?", "Is hernia covered?", "And how long for cataract?"),
        ("And cataract?", "How long is the wait for hernia?", "And cataract?"),
        ("And cataract?", "", "And cataract?"),
        ("And for my wife?", "Is hernia covered?", "And for my wife?"),
    ],
)
def test_a_treatment_after_a_coverage_question_is_a_coverage_question(message, earlier, full):
    assert read.completed(message, earlier) == full


@pytest.mark.parametrize(
    ("message", "rupees"),
    [
        ("My cover is 5 lakh. ICU limit?", 500_000),
        ("I have the Shield plan with 10 lakh", 1_000_000),
        ("with a 5 lakh family floater policy", 500_000),
        ("The hospital bill is 8 lakh and my cover is 5 lakh", 500_000),
        ("Will my policy pay a hospital bill of 1 lakh?", None),
        ("I have 10 lakh. How much?", None),
    ],
)
def test_the_sum_insured_is_the_figure_named_as_cover(message, rupees):
    assert read.read_sum_insured(message) == (rupees and R(rupees))


def test_common_questions_about_a_checked_policy_need_no_model():
    talk = chat()
    share = talk.say("What will I have to pay myself?")
    assert "5% of every claim" in share.text
    assert all(part.sources for part in share.parts if part.kind == "bullet")
    assert "Arogya Sanjeevani" in talk.say("Summarise it").text
    two = chat(others=[doc(policy("care_supreme"), "c")])
    table = two.say("Compare them side by side")
    assert table.parts[0].kind == "columns"
    assert all(
        place.document == key
        for part in table.parts[1:]
        for key, cell in zip(("p", "c"), part.cells, strict=True)
        for place in cell
    )


@pytest.mark.parametrize(
    ("message", "names"),
    [
        ("What does Care Supreme say about ICU?", ["Care Supreme"]),
        ("What is the monthly rent?", ["Rental agreement"]),
        ("Is my claim covered?", ["Care Supreme", "Rental agreement"]),
        ("Summarise my policy", ["Care Supreme"]),
        ("Summarise both", ["Care Supreme", "Rental agreement"]),
    ],
)
def test_a_question_goes_to_the_documents_it_is_about(message, names):
    shelf = Shelf(
        [doc(policy("care_supreme"), "c"), doc(sample("rental_agreement"), "r", "Rental agreement")]
    )
    assert [d.name for d in shelf.about(message)] == names


def test_clauses_of_two_documents_never_share_a_number():
    shelf = Shelf([doc(sample("job_offer"), "a"), doc(sample("rental_agreement"), "b")])
    ids = [clause.id for clause in shelf.index.clauses]
    assert len(ids) == len(set(ids))
    assert {clause.document for clause in shelf.clauses(shelf.docs[1])} == {"b"}


def test_a_chat_without_documents_says_what_to_do():
    turn = Chat([], None).say("What is my limit?")
    assert "Drop a document" in turn.text


def test_a_value_the_person_states_is_remembered_but_not_a_what_if():
    saved = []
    talk = chat(saved=saved)
    talk.say("If I had a sum insured of 10 lakh, what is the ICU limit?")
    assert saved == []
    turn = talk.say("My sum insured is 10 lakh. What is the ICU limit?")
    assert saved == [{"sum_insured": R(1_000_000)}]
    assert any("remember" in note for note in turn.notes)


def test_a_waiting_period_that_is_not_over_is_said_first():
    turn = chat().say("I got dengue ten days after buying the policy. Will they pay?")
    said = [part.text for part in turn.parts]
    assert said[1].startswith("You are inside the first 30 days.")
    assert not any("more than 30 days" in text for text in said)
    assert outcomes(turn) == ["Unclear"]


def test_charges_are_added_up_by_code_when_their_names_are_clear():
    bill = read_pdf(pdf(sample("hospital_bill")))
    lines = added_up(bill, "Add up the medicines and tests")
    assert [line.amount for line in lines] == [1_645_000, 725_000]
    assert added_up(bill, "Add up the medicines and flowers") == []
    assert added_up(bill, "Add up everything") == []


def test_a_figure_that_was_just_told_is_not_repeated_as_remembered():
    turn = chat().say("What will I pay for a bill of 1 lakh? My cover is 5 lakh.")
    assert turn.estimates
    assert not any("Tell me if one is wrong" in note for note in turn.notes)


@pytest.mark.parametrize(
    "message",
    ["Will this bill be paid?", "Does my policy cover this bill?", "Is my hospital bill covered?"],
)
def test_a_question_about_the_bill_in_the_chat_is_a_claim(message):
    assert read.understand(message, bill=True).kind == "claim"


@pytest.mark.parametrize(
    "message",
    [
        "Will gloves and masks in my hospital bill be paid?",
        "If I suddenly fall sick on a trip to Singapore, will they pay the hospital bill?",
    ],
)
def test_without_a_bill_the_same_words_ask_about_the_policy(message):
    assert read.understand(message).kind == "ask"


@pytest.mark.parametrize(
    ("message", "figures"),
    [
        ("My cover is 5 lakh and I pay 10% myself.", {"sum_insured": R(500_000), "copay": 10}),
        ("I have a 20% co-pay and a deductible of 50,000.", {"copay": 20, "deductible": R(50_000)}),
        ("What if my co-payment is 15 percent?", {"copay": 15}),
        ("Is there a 10% co-pay?", {}),
        ("Do I pay 10% myself?", {}),
        ("I pay 32,000 rent and got 10% off.", {}),
    ],
)
def test_own_figures_are_read_from_normal_sentences(message, figures):
    assert read.read_figures(message) == figures


def test_a_share_that_the_person_names_is_used_and_said():
    turn = chat().say(
        "What will I get for a bill of 1 lakh? My cover is 5 lakh and I pay 10% myself."
    )
    assert "pays ₹90,000" in turn.parts[0].text
    assert "I used your 10% share. The policy itself says 5%." in turn.notes


def test_a_claim_in_short_is_its_two_amounts():
    talk = chat(others=[doc(read_pdf(pdf(sample("hospital_bill"))), "b")])
    long = talk.say("What will I have to pay myself?")
    assert long.estimates
    talk.model = Scripted()  # it must not be needed
    short = talk.say("Shorter, please")
    assert len(short.parts) == 1
    assert "You pay" in short.parts[0].text


@pytest.mark.parametrize(
    "message",
    [
        "A hospital in London charged me 4 lakh. How much will I get?",
        "I was treated at home for 5 days at 4,000 a day. What will I get?",
        "My spectacles cost 14,000. How much will I get back?",
    ],
)
def test_a_benefit_with_its_own_limit_is_no_hospital_bill(message):
    assert read.understand(message).kind == "compute"


@pytest.mark.parametrize(
    "message",
    [
        "Room 6,000 a day for 2 days, surgeon 60,000, consultation 3,000, lens 25,000. What will I get?",
        "Cataract: surgeon 30,000, lens 25,000, medicines 5,000. How much will I get?",
        "My bill is 1 lakh and I had a consultation too. How much will they pay of the bill?",
    ],
)
def test_a_lens_in_a_hospital_bill_stays_in_the_claim(message):
    assert read.understand(message).kind == "claim"


def test_an_answer_survives_when_a_figure_cannot_be_saved():
    def full(document: str, values: object) -> None:
        raise VaultError("The disk is full.")

    turn = Chat([doc(policy("arogya_digit"), "p")], None, save=full).say("My cover is 10 lakh")
    assert "could not save" in f"{turn.text} {turn.notes}"


@pytest.mark.parametrize("line", ["Operation room charges", "Labour room", "Ward boy"])
def test_not_every_room_is_the_room_rent(line):
    assert _sure(line) is None
    assert _sure("Operation theatre charges") is Head.THEATRE


@pytest.mark.parametrize(
    "message",
    [
        "I was admitted for dengue, bill was 1,20,000 including consultation. How much will they pay of it?",
        "My father had cataract surgery with a lens, bill was 80,000. How much will I get?",
    ],
)
def test_the_bill_of_a_stay_is_a_claim(message):
    assert read.understand(message).kind == "claim"


def test_the_cover_is_never_a_charge():
    message = "My cover is 10 lakh. After a stroke the doctor prescribed a wheelchair for 40,000."
    assert read.read_charges(message)[0] == {Head.DOCTOR: R(40_000)}
    assert read.read_charges("surgeon Rs. 60,000 and medicines Rs. 5,000")[0] == {
        Head.DOCTOR: R(60_000),
        Head.MEDICINES: R(5_000),
    }


@pytest.mark.parametrize(
    ("message", "stay"),
    [
        ("The ambulance to the hospital cost me 2,500. How much will I get back?", False),
        ("The wheelchair costs 40,000. What will I get?", False),
        ("A diabetes claim of 80,000 is otherwise in order. How much do I get?", False),
        ("I was admitted for dengue, it cost 1,20,000. How much will I get?", True),
        ("Room 6,000 a day for 4 days, medicines 20,000. How much will I get?", True),
        ("My bill was 2 lakh. What will I get?", True),
    ],
)
def test_one_cost_is_no_hospital_bill(message, stay):
    assert read.is_a_stay(message) is stay


def test_no_money_for_a_treatment_that_is_not_covered() -> None:
    turn = chat().say(
        "My cover is 5 lakh. My bill for a caesarean delivery is 90,000. How much will the policy pay?"
    )
    assert not turn.estimates
    assert turn.parts[0].text == "No"
    assert "pays nothing" in turn.text
    assert turn.parts[1].sources


def test_an_amount_names_what_must_be_true() -> None:
    talk = chat("optima_secure")
    turn = talk.say(
        "My cover is 10 lakh. Hernia surgery: room 8,000 a day for 2 days, surgeon 60,000."
        " How much will the policy pay?"
    )
    assert "It pays this only if" in turn.text
    assert "24 months" in turn.text
    assert "pays nothing yet" in talk.say("what if i had it for 6 months").text
    assert "pays nothing" in talk.say("It was no accident").text


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("We are insured for 4 lakh. Is the room paid in full?", R(400_000)),
        ("I have had this policy for 2 years with a cover of 10 lakh", R(1_000_000)),
        ("If 1 lakh of the bill is approved, what do I pay?", None),
    ],
)
def test_the_sum_insured_in_a_sentence(message, expected):
    assert read.read_sum_insured(message) == expected


@pytest.mark.parametrize(
    ("message", "charges"),
    [
        ("Room: 4,000 a day for 2 days, surgeon: 30,000, medicines: 10,000, total: 48,000", 48_000),
        ("total bill for surgery was 2 lakh, room 20,000, medicines 30,000", 200_000),
        ("Room 4,000 a day for 2 days, surgeon 30,000. I am 65", 38_000),
        ("Surgeon 30,000, medicines 10,000. Deductible: 25,000", 40_000),
        ("Surgeon 30,000, medicines 10,000, admitted on 12 March 2026", 40_000),
        ("Surgeon 30,000, medicines 10,000, scan 5,000", 45_000),
        ("Hernia surgery after 3 years with this policy: surgeon 30,000", 30_000),
        ("Knee surgery 2 months ago cost 90,000", 90_000),
    ],
)
def test_a_total_an_age_or_a_date_is_no_charge(message, charges):
    assert sum(read.read_charges(message)[0].values()) == R(charges)


@pytest.mark.parametrize(
    ("message", "days"),
    [
        ("Cataract surgery 40,000. I bought the policy 2 months ago", 60),
        ("My father is 62 years old and is insured with us", None),
        ("My father is insured and is 62 years old", None),
        ("I bought a 3 year policy last week", None),
        ("How much does my policy pay for 5 days in hospital?", None),
        ("I have a policy and stayed for 5 days in hospital", None),
        ("After 4 years with this policy: room 5,000 a day for 4 days", 1460),
        ("The policy is only 7 months old", 213),
        ("we have had the policy for 3 years", 1095),
    ],
)
def test_only_the_time_of_the_cover_counts(message, days):
    found = read.read_time_covered(message)
    assert found == days or (found and days and abs(found - days) <= 4)


def test_the_later_word_on_used_cover_counts():
    talk = chat()
    talk.say(
        "My cover is 5 lakh. Room 4,000 a day for 2 days, surgeon 1,00,000. How much do they pay?"
    )
    talk.say("only 1 lakh is left")
    turn = talk.say("Actually 4.9 lakh is already used")
    assert turn.estimates[0].simulation.high.insurer <= R(10_000)


def test_money_spent_on_this_surgery_is_no_used_cover():
    assert "cover_used" not in read.read_figures("I spent 2 lakh on this surgery")
    assert read.read_figures("I have used 2 lakh this year")["cover_used"] == R(200_000)


@pytest.mark.parametrize(
    ("message", "total", "room_days"),
    [
        (
            "I was in hospital 4 days, room rent 5k per day, ICU 1 day 12,000, surgeon 45k",
            72_000,
            3,
        ),
        (
            "Total bill 1,85,000 for gall bladder surgery, room was 7000/day for 3 nights",
            185_000,
            3,
        ),
        ("bill of Rs. 2.4 lakhs for knee replacement. room 8000 per day x 5 days", 240_000, 5),
        ("2 nights in ICU at 15,000 a night and 3 nights in a room at 6,000", 48_000, 3),
        (
            "Dad's angioplasty cost 3,20,000 including stent 45,000 and room 9,000 a day for 3 days",
            320_000,
            3,
        ),
        ("5 days in the ward at 3,500, doctor visits 1,000 a day, medicines 14k", 36_500, 5),
        ("They charged me 95,000 for appendix removal and 3,000 for the ambulance", 98_000, None),
        ("Room rent Rs 6,000 x 4, nursing Rs 1,000 x 4, surgeon fees Rs 50,000", 78_000, 4),
        ("Bed charges 4000 daily for a week, medicine 9000", 37_000, 7),
        ("room 4,000 a day, 3 days, OT 12,000, doctor 30,000", 54_000, 3),
        ("The bill is 1,50,000. Of this room rent is 24,000 for 3 days.", 150_000, 3),
        ("The doctor's bill was 30,000, room 4,000 a day for 2 days", 38_000, 2),
    ],
)
def test_everyday_ways_to_list_a_bill(message, total, room_days):
    charges, days = read.read_charges(message)
    assert sum(charges.values()) == R(total)
    assert days.get(Head.ROOM) == room_days


@pytest.mark.parametrize(
    ("message", "insured", "bill"),
    [
        (
            "Bill for knee replacement: implants 1.5L, surgeon 80k, room 7k x 4 days. SI 10 lakh. How much will I get",
            1_000_000,
            258_000,
        ),
        ("SI: 5L, room 4,000 a day for 2 days, surgeon 30,000", 500_000, 38_000),
        ("sum insured - 10 lakhs. Surgeon 30,000 and medicines 5,000", 1_000_000, 35_000),
    ],
)
def test_the_short_form_of_the_sum_insured_is_no_charge(message, insured, bill):
    assert read.read_sum_insured(message) == R(insured)
    assert sum(read.read_charges(message)[0].values()) == R(bill)


def test_a_deductible_may_follow_its_amount():
    assert read.read_figures("I have a 25,000 deductible")["deductible"] == R(25_000)
    assert read.read_figures("deductible: 1 lakh")["deductible"] == R(100_000)
    assert "deductible" not in read.read_figures("Is there a 25,000 deductible?")


def test_a_bare_treatment_after_a_cover_check_is_a_cover_check():
    talk = chat()
    talk.say("Is cataract covered after 2 years?")
    assert talk.say("dengue?").verdicts


def test_a_waiting_time_in_between_does_not_end_the_case():
    talk = chat()
    talk.say("Is my hernia operation covered? I bought this policy 14 months ago.")
    talk.say("And if I wait one more year?")
    assert talk.say("what if it was an accident").verdicts


BILLS = tomllib.loads((HERE / "bills.toml").read_text("utf-8"))["bill"]


@pytest.mark.parametrize(
    "case", [b for b in BILLS if not b.get("miss")], ids=lambda case: case["say"][:40]
)
def test_a_bill_told_in_everyday_words(case):
    assert whole_bill(case["say"]) == case["total"]
    days = read.read_charges(case["say"])[1]
    if "icu_days" in case:
        assert days.get(Head.ICU) == case["icu_days"]


def whole(turn):
    low = turn.estimates[0].simulation.low
    return low.insurer + low.person


def test_a_corrected_room_price_is_again_for_one_day():
    talk = chat()
    talk.say("SI 5L. Room 3k/day 2 days, medicine 8k. what do they pay?")
    turn = talk.say("my mistake, room was 4k")
    assert whole(turn) == R(16_000)
    turn = talk.say("the room was 9,000 for 2 days")
    assert whole(turn) == R(17_000)


def test_a_new_total_replaces_the_old_one():
    talk = chat()
    talk.say("Cover 10 lakh, bill 2,10,000 for dengue, room 4k x 2 days. what do I get")
    turn = talk.say("what if the bill was 3 lakh")
    assert whole(turn) == R(300_000)
    turn = talk.say("and what if the bill was 5,000")
    assert whole(turn) == R(5_000)


def test_a_bill_after_a_cover_check_is_a_claim_for_the_same_treatment():
    talk = chat()
    talk.say("Is dengue covered? I bought the policy 2 years ago")
    turn = talk.say("cover is 5 lakh, total bill 92,000")
    assert turn.estimates and "dengue" in turn.text


def test_a_later_time_changes_the_case():
    talk = chat()
    first = talk.say("Is hernia surgery covered after 1 year?")
    assert any(part.kind == "waiting" for part in first.parts)
    later = talk.say("After 5 years?")
    assert later.verdicts and not any(part.kind == "waiting" for part in later.parts)
    assert "not declared" in talk.say("I had it before the policy and did not tell them").text


@pytest.mark.parametrize(
    ("message", "days"),
    [
        ("kidney stone surgery 95,000. policy 18 months old. what will they give", 547),
        ("cataract, cover 3 lakh, policy 5 years. how much do i get?", 1826),
        ("had policy 26 months. what do I get", 791),
        ("Cancer bill 6 lakh, 2nd year of policy", 365),
        ("Does the policy 2 years waiting period apply?", None),
        ("a policy 3 year term", None),
    ],
)
def test_short_ways_to_say_how_long_the_policy_has_run(message, days):
    found = read.read_time_covered(message)
    assert found == days or (found and days and abs(found - days) <= 4)


def test_from_my_pocket_asks_for_a_claim():
    message = "ICU 2 days 25000 per day, medicines 30k. how much from my pocket?"
    assert read.understand(message).kind == "claim"


def test_a_claim_in_the_waiting_time_does_not_look_like_a_promise():
    talk = chat()
    turn = talk.say("5 lakh cover, hernia surgery 95,000, policy 18 months old. what will they pay")
    assert turn.parts[0].kind == "waiting" and "pays nothing yet" in turn.parts[0].text
    assert turn.parts[1].text.startswith("If an accident caused it: of your")


@pytest.mark.parametrize(
    ("message", "bill"),
    [
        ("Care Supreme 10L. Dengue, 5 nights, bill 1,45,000, all medical. What will they pay?", 145_000),
        ("My Medicare Premier 10 lakh. Bill Rs 71,000. In that telephone 900. What do I get?", 71_000),
        ("5L cover, bill total Rs 1,85,000 out of which gloves and laundry are 6,500. What do I get?", 185_000),
        ("5 lakh cover, total 54,000 with 2,000 for gloves and masks. How much do I get back?", 54_000),
        ("Three nights, room 4,500 a day. Whole bill with room 1,05,000. What will they pay?", 105_000),
        ("Bill 82,000. Before that, tests 6,000. After coming home medicines 9,000. What is payable?", 97_000),
        ("Hospital 3,10,000 for angioplasty, plus ambulance 8,000. How much will come?", 318_000),
        ("They already paid 2 lakh this year. Now the bill is 1,10,000. How much will they pay?", 110_000),
    ],
)  # fmt: skip
def test_the_whole_bill_in_everyday_words(message, bill):
    assert whole_bill(message) == bill


@pytest.mark.parametrize(
    ("message", "figures"),
    [
        ("Tata Medicare Premier 10 lakh, bill 71,000", {"sum_insured": R(1_000_000)}),
        ("my bill was 1,60,000, policy 18 months old", {}),
        ("5 lakh cover. They already paid 2 lakh in May.", {"sum_insured": R(500_000), "cover_used": R(200_000)}),
        ("the 15,000 per claim deductible on my policy", {"deductible": R(15_000)}),
    ],
)  # fmt: skip
def test_own_figures_in_everyday_words(message, figures):
    assert read.read_figures(message) == figures


@pytest.mark.parametrize(
    ("message", "months"),
    [
        ("Policy is 8 months old and paid up", 8),
        ("We have held Optima Secure for 4 years, the cataract was noticed last year", 48),
        ("Took it two and a half yrs back", 30),
        ("Her knee pain began a year ago. Policy is 2 years 8 months old", 32),
        ("He had a stroke 7 months after we took the policy", 7),
        ("Her pain began a year ago and she is 62 years old", None),
        ("There is a waiting period of 2 years", None),
        ("we are in the first year of the policy", None),
    ],
)
def test_the_time_of_the_cover_among_other_times(message, months):
    found = read.read_time_covered(message)
    assert (round(found / 30.44) if found else None) == months


@pytest.mark.parametrize(
    ("message", "had"),
    [
        ("Policy is 8 months old. Is dengue covered?", None),
        ("No heart problem, sugar or BP before I bought it", False),
        ("No, I had it before I bought the policy", True),
        ("The hernia showed up last year. I have had the policy for 3 years", False),
        ("The hernia showed up 4 years ago. I have had the policy for 3 years", None),
        ("The skin trouble started after I bought it", False),
        ("Asthma since childhood", True),
    ],
)
def test_whether_the_illness_was_there_before(message, had):
    assert read.read_situation(message).get("pre_existing") is had


def test_the_age_of_the_policy_is_no_old_illness():
    turn = chat().say("I got dengue. Policy is 8 months old. I do not drink. Am I covered?")
    assert outcomes(turn) != ["Not covered"]


def test_a_treatment_with_a_condition_puts_the_doubt_before_the_amount():
    turn = chat().say("5 lakh cover. Nose reshaped, 1,40,000, 3 years now. How much would I get?")
    assert turn.parts[0].text.startswith("It may pay nothing.")
    assert turn.parts[1].text.startswith("If it is covered: of your")


def test_a_used_up_cover_names_what_may_add_to_it():
    turn = chat().say(
        "5 lakh cover, dengue, bill 7,40,000, policy 3 years. How much will they pay?"
    )
    assert "Your cover may be larger than the ₹5,00,000 I used" in turn.text


def test_an_unnamed_treatment_is_said():
    turn = chat().say("5 lakh cover, bill 74,000. How much will they pay?")
    assert "I do not know what was treated" in turn.text


@pytest.mark.parametrize(
    ("message", "treatment"),
    [
        ("Dad needs both knees replaced", "joint_replacement"),
        ("Surgeon wants to take out the stone in my kidney", "kidney_stones"),
        ("My uterus must be removed", "hysterectomy"),
        ("I want to get my tubes tied", "infertility"),
        ("Laser to get rid of my glasses, will surgery be paid", "refractive"),
        ("I need a root canal", "dental"),
        ("He swallowed pesticide on purpose", "self_harm"),
        ("She lost her baby in the third month", "miscarriage"),
        ("We replaced the policy papers", None),
    ],
)
def test_treatments_in_everyday_words(message, treatment):
    assert find_treatment(message) == treatment


@pytest.mark.parametrize(
    ("message", "limit"),
    [
        (
            "My cover is 5 lakh and my room limit is 5,000 a day. The room was 8,000 a day.",
            R(5_000),
        ),
        ("My room rent cap is 6,500", R(6_500)),
        ("My room limit is 1% of my cover", None),
        ("Is my room limit 5,000?", None),
    ],
)
def test_a_room_limit_from_the_schedule_is_read(message, limit):
    assert read.read_own_covers(message).get("room_limit") == limit


@pytest.mark.parametrize(
    ("message", "accident"),
    [
        ("Hip replacement after a fall, my policy is 14 months old", True),
        ("She had a fall in the bathroom", True),
        ("After a fall in platelets he was admitted", None),
        ("He had a fall of blood pressure", None),
        ("After a fall in the platelet count she was admitted", None),
        ("He had a fall in the blood pressure", None),
        ("He had a fall in his sugar level", None),
        ("She had a fall in her kitchen", True),
        ("Is hair fall treatment covered?", None),
    ],
)
def test_a_fall_is_an_accident(message, accident):
    assert read.read_situation(message).get("accident") is accident


@pytest.mark.parametrize(
    ("message", "room", "days"),
    [
        ("Dengue, 5 days in a 4,500 room, doctor 25,000", 22_500, 5),
        ("3 nights in a 7k private room, tests 8,000", 21_000, 3),
        ("room 5,000 x 6, surgeon 1,10,000", 30_000, 6),
        ("room 12,000 for 4 days, doctor 9,000", 12_000, 4),
    ],
)
def test_a_room_is_named_by_its_price_for_one_day(message, room, days):
    charges, length = read.read_charges(message)
    assert (charges[Head.ROOM], length[Head.ROOM]) == (room * 100, days)


@pytest.mark.parametrize(
    ("message", "names"),
    [
        ("How much notice must I give to leave after eight months?", ["Contract"]),
        ("Write a short email to the owner that asks for the deposit back.", ["Contract"]),
        ("How long before a planned operation must I tell the hospital?", ["Policy", "Contract"]),
        ("What is not covered?", ["Policy", "Contract"]),
    ],
)
def test_a_policy_beside_a_contract_does_not_join_its_questions(message, names):
    shelf = Shelf(
        [doc(policy("arogya_digit"), "Policy"), doc(sample("rental_agreement"), "Contract")]
    )
    assert [d.id for d in shelf.about(message)] == names


@pytest.mark.parametrize("with_model", [False, True])
def test_a_new_price_for_one_day_counts_for_the_stay_on_the_bill(with_model):
    """The model reads the message, and the days stand only in the bill."""
    talk = chat(
        profile={"sum_insured": R(500_000)},
        others=[doc(read_pdf(pdf(sample("hospital_bill"))), "b")],
    )
    talk.say("Will this bill be paid?")
    if with_model:
        label = {"illness": "", "1: 4,000": "room_for_one_day", "wants": "amount"}
        talk.model = Scripted(label)  # pyright: ignore[reportAttributeAccessIssue]
    turn = talk.say("What if the room was 4,000 a day?")
    assert talk.session.money.charges[Head.ROOM] == R(20_000)
    # 1,40,350 less 2,350 of items that are not paid, less the 5% share
    assert "pays ₹1,31,100. You pay ₹9,250" in turn.parts[0].text


@pytest.mark.parametrize(
    "message",
    ["Typhoid, room 3,500 a night for 4 nights, pharmacy 14k. What comes back?", "Summarise it."],
)
def test_a_contract_never_takes_a_claim_or_a_summary_away_from_the_policy(message):
    talk = chat(others=[doc(sample("rental_agreement"), "r")])
    meaning = read.understand(message, policy=True, other=True, several=True)
    chosen = talk.shelf.about(message, by_search=meaning.kind not in ("claim", "cover"))
    assert len(chosen) == 2


@pytest.mark.parametrize("with_model", [False, True])
def test_a_new_claim_does_not_inherit_the_old_stay(with_model):
    talk = chat(profile={"sum_insured": R(500_000)})
    talk.say("Typhoid: room 6,000 a day for 5 days, medicines 20,000. What will I get?")
    if with_model:
        label = {"illness": "dengue", "1: 3,000": "room_for_one_day", "2: 5,000": "medicines"}
        talk.model = Scripted(label | {"wants": "amount"})  # pyright: ignore[reportAttributeAccessIssue]
    talk.say("A new claim: dengue, room 3,000 a day, medicines 5,000. What will I get?")
    assert talk.session.asking == "ward_days"
    turn = talk.say("4")
    assert talk.session.money.charges[Head.ROOM] == R(12_000)
    assert "Of your ₹17,000 bill" in turn.parts[0].text
