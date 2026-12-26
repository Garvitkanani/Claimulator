"""Longer texts, tables and calculations with a stand-in for the model."""

import json
from datetime import date
from fractions import Fraction

import pytest
from tests.helpers import Scripted, doc, sample

from claimulator.money import rupees as R
from claimulator.reasoning.answer import Part, sentences
from claimulator.reasoning.compose import compare, complete_parts, rewrite, write
from claimulator.reasoning.compute import Unproven, _figures, evaluate, work_out

RENT = doc(sample("rental_agreement"), "rent").clauses
JOB = doc(sample("job_offer"), "job").clauses


def number_of(clauses, words):
    """The number under which the model sees the sentence with these words."""
    pieces = [s for clause in clauses for s in sentences(clause)]
    return next(n for n, piece in enumerate(pieces, start=1) if words in piece.quote)


def part(number, text, kind="text"):
    return {"sources": [number], "kind": kind, "text": text}


def test_a_line_with_an_invented_number_never_reaches_the_page():
    rent = number_of(RENT, "32,000")
    reply = {"parts": [part(rent, "The rent is Rs. 32,000."), part(rent, "It rises by 9%.")]}
    shown = []
    written = write(Scripted(reply), "Summarise it", RENT, shown.append)
    assert [p.text for p in shown] == ["The rent is Rs. 32,000."]
    assert written.left_out == 1
    assert "32,000" in shown[0].sources[0].quote


def test_parts_are_read_only_when_they_are_complete():
    whole = json.dumps({"parts": [part(1, "One, two."), part(2, "Three.")]})
    counts = [len(complete_parts(whole[:end])) for end in range(len(whole) + 1)]
    assert counts == sorted(counts)
    assert counts[whole.index("two")] == 0
    assert counts[-1] == 2


def test_a_cell_can_only_rest_on_its_own_document():
    rent, pay = number_of(RENT, "32,000"), number_of(JOB, "18,00,000")
    shift = len([s for clause in RENT for s in sentences(clause)])
    row = {
        "point": "Money",
        "doc1": {"sources": [rent], "text": "Rs. 32,000"},
        "doc2": {"sources": [rent], "text": "Rs. 32,000"},  # the wrong document
    }
    good = row | {"doc2": {"sources": [shift + pay], "text": "Rs. 18,00,000"}}
    shown = []
    documents = [("Rent", RENT, []), ("Job", JOB, [])]
    compare(Scripted({"rows": [row, good]}), "Compare", documents, shown.append)
    assert shown[1].text == "Money | Rs. 32,000 | Not found"
    assert shown[2].text == "Money | Rs. 32,000 | Rs. 18,00,000"
    assert [cell[0].document for cell in shown[2].cells] == ["rent", "job"]


def test_a_rewrite_adds_nothing_and_keeps_the_sources():
    source = sentences(RENT[1])[0].evidence
    last = [Part("text", "A late fee of Rs. 200 applies after the 10th.", (source,))]
    reply = {"parts": [part(1, "Pay by the 10th, or Rs. 200."), part(1, "Else Rs. 900.")]}
    written = rewrite(Scripted(reply, reply), "Shorter", last, lambda part: None)
    assert [p.text for p in written.parts] == ["Pay by the 10th, or Rs. 200."]
    assert written.parts[0].sources == (source,)


def test_a_rewrite_cannot_drop_the_condition_of_a_promise():
    last = [Part("text", "Hernia is covered only after 24 months.")]
    reply = {"parts": [part(1, "Hernia is covered.")]}
    assert not rewrite(Scripted(reply), "Shorter", last, lambda part: None).parts


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("32000 * 11", 352_000),
        ("32,000 + 3,500", 35_500),
        ("10% * 96000", 9_600),
        ("sum(200, 200) / 2", 200),
        ("days(2025-04-01, 2025-04-11)", 10),
    ],
)
def test_sums_are_exact(text, value):
    allowed = {Fraction(n) for n in (32_000, 11, 3_500, 10, 96_000, 200, 2)}
    dates = {date(2025, 4, 1), date(2025, 4, 11)}
    assert evaluate(text, allowed, {}, dates) == value


@pytest.mark.parametrize("text", ["999 * 2", "__import__('os')", "a.b", "2 ** 9", "[1][0]", "1/0"])
def test_only_proven_figures_and_plain_arithmetic_are_calculated(text):
    with pytest.raises(Unproven):
        evaluate(text, {Fraction(1), Fraction(2), Fraction(9)})


YES = {"meaning": "The rent for each month.", "correct": "yes"}
NO = {"meaning": "The rent is due for 11 months.", "correct": "no"}


def plan(number, total, answer="You pay {a}.", unit="₹"):
    step = {"sources": [number], "what": "rent for the term", "sum": total, "unit": unit}
    return {"steps": [step], "answer": answer}


def test_code_states_the_result_and_shows_its_working():
    rent = number_of(RENT, "32,000")
    result = work_out(Scripted(plan(rent, "32000 * 11"), YES), "Rent for 11 months?", RENT)
    assert result
    assert result.parts[0].text == "You pay ₹3,52,000."
    assert "32,000 × 11" in result.working[0]


def test_a_result_that_the_model_wrote_itself_is_replaced_by_ours():
    rent = number_of(RENT, "32,000")
    wrong = plan(rent, "32000 * 11", "You pay Rs. 999.")
    result = work_out(Scripted(wrong, YES), "Rent for 11 months?", RENT)
    assert result
    assert result.parts[0].text == "Rent for the term: ₹3,52,000."


def test_an_invented_figure_ends_the_calculation():
    rent = number_of(RENT, "32,000")
    bad = plan(rent, "77123 * 11")
    assert work_out(Scripted(bad, bad, bad), "Rent for 11 months?", RENT) is None


def test_a_share_of_the_cover_is_never_taken_from_the_bill():
    clauses = doc("The ambulance limit is 1% of the Sum Insured for each claim.").clauses
    share = plan(1, "1% * 200000")
    question = "My bill is 2,00,000. What is the ambulance limit?"
    assert (
        work_out(Scripted(share, share, share), question, clauses, sum_insured=R(500_000)) is None
    )
    right = plan(1, "1% * 500000")
    known = ["The sum insured is Rs. 500,000."]
    result = work_out(Scripted(right, YES), question, clauses, known, sum_insured=R(500_000))
    assert result
    assert "₹5,000" in result.parts[0].text


def test_a_doubted_plan_stands_when_the_second_one_agrees():
    rent = number_of(RENT, "32,000")
    good, other = plan(rent, "32000 * 11"), plan(rent, "32000 * 5")
    result = work_out(Scripted(good, NO, good), "Rent for 11 months?", RENT)
    assert result
    assert result.value == "₹3,52,000"
    result = work_out(Scripted(other, NO, good, YES), "Rent for 11 months?", RENT)
    assert result
    assert result.value == "₹3,52,000"
    assert work_out(Scripted(other, NO, good, NO), "Rent for 11 months?", RENT) is None


def test_a_large_result_from_money_is_not_a_time():
    rent = number_of(RENT, "32,000")
    odd = plan(rent, "32000 * 11")
    odd["steps"][0]["unit"] = "months"
    result = work_out(Scripted(odd, YES), "Rent for 11 months?", RENT)
    assert result
    assert result.value == "₹3,52,000"


def test_sentence_numbers_and_empty_rows_stay_out_of_a_table():
    rent = number_of(RENT, "32,000")
    rows = [
        {"sources": [rent], "kind": "row", "text": "Item | Amount | Source"},
        {"sources": [rent], "kind": "row", "text": f"Rent | Rs. 32,000 | {rent}"},
        {"sources": [rent], "kind": "row", "text": "Garage | Not mentioned"},
    ]
    result = write(Scripted({"plan": ["Rent"], "parts": rows}), "Costs as a table", RENT, print)
    assert [(p.kind, p.text) for p in result.parts] == [
        ("columns", "Item | Amount"),
        ("row", "Rent | Rs. 32,000"),
    ]


def test_a_rewrite_that_adds_up_is_tried_once_more():
    last = [Part("text", "You get 18 days of leave and 8 sick days. The pay is Rs. 50,000.")]
    line = {"sources": [1], "kind": "text"}
    wrong = {"parts": [{**line, "text": "The pay is Rs. 50,000, with 26 days off."}]}
    right = {"parts": [{**line, "text": "The pay is Rs. 50,000, with 18 days of leave."}]}
    result = rewrite(Scripted(wrong, right), "Shorter", last, lambda part: None)
    assert (result.left_out, [p.text for p in result.parts]) == (0, [right["parts"][0]["text"]])


def test_an_answer_may_not_hold_an_open_calculation():
    rent = number_of(RENT, "32,000")
    half = plan(rent, "32000 * 11")
    half["answer"] = "You pay {a} - 32,000."
    done = plan(rent, "32000 * 11")
    result = work_out(Scripted(half, done, YES), "Rent for 11 months?", RENT)
    assert result
    assert " - " not in result.parts[0].text


def test_code_finds_the_day_a_time_after_another():
    bought = doc("Date of purchase: 30/11/2026. You can return it within 3 months.").clauses
    ask, answer = "Until when can I return it?", "You can return it until {a}."
    result = work_out(Scripted(plan(1, "2026-11-30 + 3 months", answer, ""), YES), ask, bought)
    assert result
    assert result.parts[0].text == "You can return it until 28 February 2027."
    assert result.working[0].endswith("30 November 2026 + 3 months = 28 February 2027")
    invented = plan(1, "2026-11-30 + 45 days", answer, "")
    assert work_out(Scripted(*[invented] * 3), ask, bought) is None


def test_a_fraction_in_words_is_a_figure():
    seen = _figures("The quorum is one-fourth of the members or 50, whichever is less.")
    assert {Fraction(4), Fraction(1, 4), Fraction(50)} <= seen
    assert Fraction(2, 3) in _figures("two-thirds of the members")
    assert Fraction(3) not in _figures("the third instalment")
