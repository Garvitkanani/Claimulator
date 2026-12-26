"""Clauses, links and rule packs."""

from pathlib import Path

import pytest
from tests.helpers import document, pack, pdf, policy

from claimulator.documents.reader import read_pdf
from claimulator.knowledge import packs
from claimulator.knowledge.clauses import Clause, Kind, cut
from claimulator.knowledge.terms import treatments
from claimulator.retrieval.search import ClauseIndex

POLICY = """
SECTION A. DEFINITIONS
Def. 1. Hospital means a place with beds.
Def. 2. Room Rent means the amount charged by a Hospital for the bed.
SECTION B. BENEFITS
1.1 Hospital stay
We pay for treatment in a Hospital, subject to Section C.1.
a. Room Rent up to the limit
b. Doctor fees
SECTION C. EXCLUSIONS
1. Existing disease (Code- Excl01)
Not paid for 36 months.
"""
PACKS = sorted(f.stem for f in (Path(packs.__file__).parent / "rule_packs").glob("*.toml"))


def test_clauses_keep_all_text_and_their_headings():
    doc = document(POLICY)
    clauses = cut(doc)
    kept = " ".join(f"{c.heading} {c.text}" for c in clauses).lower()
    assert all(word in kept for word in doc.text.lower().replace(".", " ").split())
    stay = next(c for c in clauses if "We pay for treatment" in c.text)
    assert "BENEFITS" in stay.heading
    assert "Doctor fees" in stay.text  # a short list stays with the words that introduce it
    kinds = {c.kind for c in clauses}
    assert {Kind.DEFINITION, Kind.EXCLUSION} <= kinds


def heading_of(text, words):
    return next(c for c in cut(document(text)) if words in c.text).heading


LONG = " and more words about it" * 12


def test_every_named_benefit_keeps_its_own_heading():
    text = f"""
    SECTION B. BENEFITS
    A. Room Rent{LONG}
    1. Rooms of any kind{LONG}
    2. The bed of a parent{LONG}
    B. Road Ambulance: up to 750{LONG}
    C. Air Ambulance: up to 10 percent{LONG}
    """
    assert heading_of(text, "750").endswith("B Road Ambulance")
    assert heading_of(text, "10 percent").endswith("C Air Ambulance")


def test_a_number_that_starts_the_title_is_not_part_of_the_item_number():
    text = f"""
    5.1.2. Specified disease waiting period{LONG}
    5.1.3. 30-day waiting period{LONG}
    a. This does not apply after twelve months{LONG}
    """
    assert "5.1.3 30-day waiting period" in heading_of(text, "twelve months")


def test_quoted_definitions_are_cut_one_by_one():
    text = f"""
    SECTION A. DEFINITIONS
    “Room rent” means the amount for the bed{LONG * 3}
    “Surgery” means an operation{LONG * 3}
    """
    names = [name for c in cut(document(text)) for name in c.defines]
    assert names == ["Room rent", "Surgery"]


def test_a_reference_becomes_a_link():
    long = POLICY.replace("Doctor fees", "Doctor fees " + "and more words " * 200)
    clauses = cut(document(long))
    stay = next(c for c in clauses if "subject to Section C.1" in c.text)
    assert any("Existing disease" in clauses[i].text for i in stay.links)


def test_clause_positions_point_at_their_text():
    doc = document(POLICY)
    for clause in cut(doc):
        assert doc.text[clause.start : clause.end] == clause.text


@pytest.mark.parametrize("name", PACKS)
def test_every_pack_proves_itself_on_its_own_words(name):
    doc = policy(name)
    rules = packs.load(doc)
    assert rules is not None
    assert rules.problems == ()
    assert rules.verified


@pytest.mark.parametrize("name", PACKS)
def test_packs_use_only_known_treatments(name):
    for wait in pack(name).get("waits", ()):
        assert set(wait["listed"]) | set(wait["maybe"]) <= set(treatments())


def test_a_changed_document_loses_the_term_and_the_checked_mark():
    doc = policy("arogya_digit", without="for a fixed period of 60 days from the date of discharge")
    rules = packs.load(doc)
    assert rules is not None
    assert not rules.verified
    assert not rules.term("post_days").known
    assert rules.term("pre_days").known


def test_a_pack_is_matched_by_uin_and_not_by_name():
    doc = document("Arogya Sanjeevani Policy", margins="UIN: SBIHLIP20180V011920")
    assert packs.load(doc) is None
    assert packs.load(document("Arogya Sanjeevani Policy")) is None


def test_an_earlier_question_helps_a_follow_up_and_does_not_hide_a_new_subject():
    text = (
        "1. Cataract\nThe limit for each eye is Rs. 40,000.\n"
        "2. Ambulance\nThe limit for one trip is Rs. 2,000.\n"
        "3. Dental care\nTreatment after an accident only.\n"
    )
    index = ClauseIndex(cut(document(text)))
    earlier = "Is cataract covered?"
    assert "each eye" in index.search("And the limit?", earlier=earlier)[0].clause.text
    assert (
        "one trip" in index.search("What is the ambulance limit?", earlier=earlier)[0].clause.text
    )


def test_the_lists_of_unpaid_items_get_their_own_heading():
    text = """
    99. Operations on the glands
    Only 24 hours in hospital are not needed.
    Annexure-A
    List I – Items for which coverage is not available in the policy
    Sl No | Item
    1 | BABY FOOD
    2 | GLOVES
    """ + "\n".join(f"    {n} | ANOTHER ITEM THAT NOBODY PAYS" for n in range(3, 60))
    found = next(c for c in cut(document(text)) if "GLOVES" in c.text)
    assert found.heading.endswith("List I Items for which coverage is not available in the policy")
    assert "glands" not in found.heading
    assert found.kind is Kind.ANNEXURE


def test_the_policys_own_words_find_what_everyday_words_miss():
    index = ClauseIndex([
        Clause(n, "", "", (), "", Kind.BENEFIT, 0, len(text), 1, text)
        for n, text in enumerate([
            "Reinstatement happens once.",
            *[f"Case {n}: the hospital is there again after a claim." for n in range(12)],
        ])
    ])  # fmt: skip

    def place(terms):
        hits = index.search("Is the hospital there again after a claim?", 30, terms=terms)
        return next((n for n, h in enumerate(hits) if h.clause.id == 0), 99)

    assert place("reinstatement") < place("")


def test_the_sections_of_a_law_count_on_through_its_chapters():
    filler = " It shall be read together with the rules made under this Act by the State." * 9
    law = (
        "CHAPTER I PRELIMINARY\n1. (1) This Act may be called the Rent Act.\n"
        f"2. In this Act a tenant is a person who pays rent.{filler}\n"
        f"CHAPTER II RENT\n3. (1) Every tenant shall pay rent on time.{filler}\n"
        f"(2) A tenant who stays on pays more, as section 5 provides.{filler}\n"
        f"4. The papers are:\n1. the agreement,\n2. a photo.\n{filler}\n"
        f"CHAPTER III EVICTION\n5. A tenant who stays on pays twice the rent.{filler}{filler}{filler}\n"
    )
    clauses = cut(read_pdf(pdf(law)), plain=True)
    by_label = {c.label: c for c in clauses}
    assert "EVICTION" in by_label["5"].path[0]
    assert "a photo" in by_label["4"].text
    staying = next(c for c in clauses if "as section 5 provides" in c.text)
    assert staying.links == (by_label["5"].id,)


def test_a_question_about_an_amount_finds_the_row_with_the_figure():
    rows = [f"{n}. Rule {n}\nThe ambulance rules number {n} apply to a claim." for n in range(1, 9)]
    rows.append("9. Table\nService | Limit\nAmbulance charges | Rs. 1,000 for each illness")
    index = ClauseIndex(cut(document("\n".join(rows))))
    best = index.search("How much do I get for the ambulance?", 1)[0]
    assert "1,000" in best.clause.text
