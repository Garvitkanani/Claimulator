"""Coverage and claims as chat replies. Fixed rules decide and calculate, and nothing here guesses.

Besides the usual parts it uses "verdict" (a few words), "passed", "waiting" and "open" (one check of
a verdict), "split" (the share of the policy in a bill: lowest | highest | bill, in paise) and "ask"
(one question back). A step of a claim is a "row" that starts with its name and the reason for it.

There is no interview. The reply uses what is known at once: a condition for every open point, or a
range for every open figure. Then it asks the one question that would sharpen it most.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from claimulator.conversation.asks import ASKS
from claimulator.conversation.library import Doc
from claimulator.conversation.session import Session, Turn
from claimulator.knowledge.clauses import Clause, Kind
from claimulator.knowledge.terms import (
    OVERVIEW,
    Evidence,
    PolicyRules,
    Treatment,
    limit_for,
    treatments,
)
from claimulator.money import format_rupees, rupees
from claimulator.reasoning.answer import Part
from claimulator.reasoning.calculator import Head, Settlement
from claimulator.reasoning.claim import CAUSES, UNSURE, Estimate, Money, estimate, next_figure
from claimulator.reasoning.verdict import Check, Outcome, State, Verdict, decide

ASSUMED_SUM = rupees(500_000)
NO_PROMISE = "This is a reading of your policy. The insurer still has to accept the claim."


def cover(docs: Sequence[Doc], session: Session) -> Turn:
    """Whether a treatment is covered, for every checked policy in the chat."""
    turn = Turn()
    session.mode = "cover"
    open_facts: list[str] = []
    treatment = treatments()[session.situation.treatment or ""]
    for doc in docs:
        assert doc.rules  # noqa: S101 - only checked policies come here
        verdict = decide(doc.rules, doc.document, session.situation)
        turn.verdicts.append(verdict)
        if len(docs) > 1:
            turn.add("heading", doc.name)
        _verdict(turn, doc, verdict, treatment, session)
        open_facts += [f for f in verdict.open_facts if f not in session.unsure]
    _ask(turn, session, next(iter(open_facts), None))
    if any(v.outcome is Outcome.COVERED for v in turn.verdicts):
        turn.notes.append(NO_PROMISE)
    return turn


def _verdict(
    turn: Turn, doc: Doc, verdict: Verdict, treatment: Treatment, session: Session
) -> None:
    name = _called(treatment)
    if verdict.outcome is Outcome.NOT_COVERED:
        failed = next(c for c in verdict.checks if c.state is State.FAIL and c.evidence)
        turn.add("verdict", "No")
        turn.add("text", verdict.reason, failed.evidence)
        return
    if verdict.outcome is Outcome.COVERED:
        turn.add("verdict", "Yes")
        turn.add("text", f"With what you told me, this policy covers {name}.")
        _passed(turn, verdict)
    elif not verdict.open_facts:
        blocking = next(c for c in verdict.checks if c.state is State.UNKNOWN and c.asks is None)
        turn.add("verdict", "Not certain")
        turn.add("text", verdict.reason, blocking.evidence)
        return
    else:
        turn.add("verdict", "It depends")
        # The person told us the time, and it is too short. Only an accident could change that.
        early = [c for c in verdict.checks if c.state is State.UNKNOWN and c.asks == "accident"]
        for check in early:
            turn.add("waiting", check.text, check.evidence)
        rest = [c for c in _conditions(doc, verdict, treatment, session) if c[1] not in
                [check.evidence for check in early]]  # fmt: skip
        if early:
            lead = "If an accident caused it, all of this must be true as well:"
        else:
            lead = f"This policy covers {name} if all of this is true:"
        if rest:
            turn.add("text", lead)
        for text, evidence in rest:
            turn.add("open", text, evidence)
        _passed(turn, verdict)
    assert doc.rules  # noqa: S101
    limit = doc.rules.sublimits.get(treatment.id)
    if limit and limit.known:
        turn.add("text", f"The most it pays: {limit.summary}", limit.evidence)


def _passed(turn: Turn, verdict: Verdict) -> None:
    for check in verdict.checks:
        proven = check.state is State.PASS and check.evidence
        if proven and check.key not in ("policy", "treatment"):
            turn.add("passed", check.text, check.evidence)


def _called(treatment: Treatment) -> str:
    """The name inside a sentence: "cataract surgery", but "IVF" as it is."""
    name = treatment.name
    return name if name[:2].isupper() else name[0].lower() + name[1:]


def _conditions(
    doc: Doc, verdict: Verdict, treatment: Treatment, session: Session
) -> list[tuple[str, tuple[Evidence, ...]]]:
    """Each open check as a condition in plain words."""
    assert doc.rules  # noqa: S101
    rules, situation = doc.rules, session.situation
    checks: dict[str, Check] = {c.key: c for c in verdict.checks if c.state is State.UNKNOWN}
    out: list[tuple[str, tuple[Evidence, ...]]] = []
    named = [r for r in rules.waits if treatment.id in {**r.listed, **r.maybe}]
    months = max((r.months for r in named), default=0)
    if (check := checks.get("specific_wait")) and months:
        exempt = all(r.accident_exempt for r in named)
        accident = exempt and rules.term("specific_wait").value.get("accident_exempt")
        time = "90 days" if months == 3 else f"{months} months"
        unless = ", or an accident caused it" if accident else ""
        out.append((f"Your cover has run for {time} without a break{unless}.", check.evidence))
    elif check := checks.get("initial_wait"):
        days = rules.term("initial_wait").value["days"]
        text = f"Your cover has run for more than {days} days, or an accident caused it."
        out.append((text, check.evidence))
    if check := checks.get("pre_existing"):
        term = rules.term("pre_existing_wait")
        wait = term.value.get("months")
        told = "you told the insurer about it when you applied"
        text = f"You did not have it before you bought the policy. If you did, {wait} months have passed and {told}."
        if situation.pre_existing:
            text = f"Your cover has run for {wait} months, and {told}."
        out.append((text, check.evidence))
    if check := checks.get("stay"):
        out.append(
            (
                f"You stay in hospital for at least {rules.term('min_hours').value.get('hours', 24)}"
                " hours, or it is a day care treatment.",
                check.evidence,
            )
        )
    if check := checks.get("special"):
        text = "It has nothing to do with alcohol, drugs, self-harm, a crime, war or paid sport."
        out.append((text, check.evidence))
    return out


def _ask(turn: Turn, session: Session, fact: str | None) -> None:
    session.asking = fact
    if fact:
        turn.add("ask", ASKS[fact].text)
        turn.suggestions += [label for label, _ in ASKS[fact].options]


@dataclass(frozen=True, slots=True)
class _Case:
    """The claim of one policy, with everything unknown filled in as "not sure"."""

    doc: Doc
    result: Estimate
    money: Money


def claim(docs: Sequence[Doc], session: Session) -> Turn:
    """What each policy pays of a bill."""
    session.mode = "claim"
    turn = Turn()
    treatment, accident = session.situation.treatment, session.situation.accident
    what = f" for {_called(treatments()[treatment])}" if treatment else ""
    years = (session.situation.days_covered or 0) // 365
    cases: list[_Case] = []
    for doc in docs:
        assert doc.rules  # noqa: S101
        if treatment and _refused(turn, doc, session, what, len(docs) > 1):
            continue
        money = session.money
        while fact := next_figure(doc.rules, money, treatment, accident):
            if fact == "charges":
                session.asking = None
                turn.add(
                    "text",
                    "Tell me what is on the hospital bill, or drop the bill here. For example:"
                    " “room 6,000 a day for 4 days, surgeon 60,000, medicines 25,000”.",
                )
                return turn
            if fact == "ward_days" and _within_the_limit(doc.rules, money):
                money = replace(money, ward_days=1)  # the days change nothing then
                continue
            if fact == "icu_days" and _within_the_limit(doc.rules, money, Head.ICU):
                money = replace(money, icu_days=1)
                continue
            if fact in ("ward_days", "icu_days"):
                _ask(turn, session, fact)
                return turn
            money = replace(money, **{fact: ASSUMED_SUM if fact == "sum_insured" else UNSURE})
        if not doc.verified and money.room_limit is None and not doc.rules.term("room_limit").known:
            money = replace(money, room_limit=UNSURE)
        try:
            cases.append(_Case(doc, estimate(doc.rules, money, treatment, accident, years), money))
        except ValueError as error:
            turn.add("text", f"{doc.name}: {error}")
    if not cases:
        return turn
    turn.estimates = [case.result for case in cases]
    insured = session.money.sum_insured
    total = cases[0].result.base.bill.total
    if len(cases) == 1:
        _single(turn, cases[0], total, what, session)
    else:
        _several(turn, cases, total, what)
    if treatment:
        for case in cases:
            _only_if(turn, case.doc, treatments()[treatment], session, len(docs) > 1)
    elif not accident and not session.named_in and all(case.doc.verified for case in cases):
        turn.add(
            "text",
            "I do not know what was treated. So I have not checked whether the policy covers it. Tell me the"
            " illness or the operation, and I will.",
        )
    if insured is None:
        turn.notes.append(f"I assumed a sum insured of {format_rupees(ASSUMED_SUM)}.")
    for note in dict.fromkeys(n for case in cases for n in case.result.notes):
        turn.notes.append(note)
    if not all(case.doc.verified for case in cases):
        turn.caution = (
            "I do not know every rule of this policy. The treatment may be excluded, still in its"
            " waiting time, or have a limit of its own. So take this as a rough guide."
        )
    turn.notes.append(NO_PROMISE)
    _ask(turn, session, _most_useful(session, cases))
    return turn


def _single(turn: Turn, case: _Case, total: int, what: str, session: Session) -> None:
    """The sum for one policy. A doubt comes first, so that the amount does not look like a promise."""
    early = _too_early(
        case.doc, session
    )  # the first days count for an illness we do not know as well
    doubt = None
    if session.situation.treatment and not early:
        doubt = _may_be_excluded(case.doc, session)
    if early:
        text = f"Unless an accident caused it, the policy pays nothing yet. {early.text}"
        turn.add("waiting", text, early.evidence)
    if doubt:
        turn.add("open", f"It may pay nothing. {doubt.text}", doubt.evidence)
    named = session.named_in if not session.situation.treatment else None
    if named and not session.situation.accident:
        text = (
            f"It may pay nothing. This part of the policy names it: {session.illness}. Check whether its"
            " waiting time is over and whether an exclusion applies."
        )
        turn.add("open", text, (named,))
        doubt = True
    only_if = "If an accident caused it" if early else "If it is covered" if doubt else ""
    _one(turn, case, total, what, only_if)
    _more_cover(turn, case)


def _more_cover(turn: Turn, case: _Case) -> None:
    """The sum insured stopped the payout, and this policy can add to it."""
    assert case.doc.rules  # noqa: S101
    if not any(s.key == "cover" and s.removed for s in case.result.simulation.low.steps):
        return
    terms = [t for key in ("bonus", "restore") if (t := case.doc.rules.term(key)).known]
    if terms and case.doc.verified:
        text = " ".join(term.summary for term in terms)
        proof = tuple(e for term in terms for e in term.evidence)
        turn.add(
            "text",
            f"Your cover may be larger than the {format_rupees(case.result.base.cover_left)} I used. {text}"
            " If you tell me the full amount you have, I use that.",
            proof,
        )


def _within_the_limit(rules: PolicyRules, money: Money, head: Head = Head.ROOM) -> bool:
    """One day's room rent that the policy pays in full, inside a bill whose total is known."""
    if not money.charges.get(Head.OTHER) or money.sum_insured is None:
        return False
    term = rules.term("room_limit" if head is Head.ROOM else "icu_limit")
    if head is Head.ROOM and isinstance(money.room_limit, int):
        cap = money.room_limit
    elif term.known and term.value.get("kind") in ("tiers", "amount", "percent"):
        cap = limit_for(term, money.sum_insured)
    else:
        return False
    return cap is not None and money.charges.get(head, 0) <= cap


def _too_early(doc: Doc, session: Session) -> Check | None:
    """The waiting period that is not over for certain, when only an accident could change that."""
    if not doc.rules or not doc.verified:
        return None
    checks = decide(doc.rules, doc.document, session.situation).checks
    return next(
        (
            c
            for c in checks
            if (c.state is State.UNKNOWN and c.asks == "accident")
            or (c.state is State.FAIL and c.key == "initial_wait")
        ),
        None,
    )


def _may_be_excluded(doc: Doc, session: Session) -> Check | None:
    """A rule that decides this treatment and that code cannot check, such as "only after an accident"."""
    if not doc.rules or not doc.verified:
        return None
    checks = decide(doc.rules, doc.document, session.situation).checks
    return next((c for c in checks if c.state is State.UNKNOWN and c.asks is None), None)


def _one(turn: Turn, case: _Case, total: int, what: str, only_if: str = "") -> None:
    result = case.result
    low, high = result.simulation.low, result.simulation.high
    exact = low.insurer == high.insurer
    pays = f"{format_rupees(high.person)}" + ("" if exact else f" to {format_rupees(low.person)}")
    of = f"{only_if}: of" if only_if else "Of"
    turn.add(
        "text",
        f"{of} your {format_rupees(total)} bill{what}, the policy pays {result.text}. You pay {pays}.",
    )
    turn.add("split", f"{low.insurer} | {high.insurer} | {total}", result.proof.get("cover", ()))
    columns = [low] if exact else [low, high]
    amounts = ["Amount"] if exact else ["Lowest", "Highest"]
    turn.add("columns", " | ".join(["From the bill to the payout", *amounts]))
    turn.add("row", " | ".join(["Hospital bill", *[format_rupees(total)] * len(columns)]))
    for key, detail in _steps(columns):
        removed = [next((s.removed for s in c.steps if s.key == key), 0) for c in columns]
        cells = [f"−\u00a0{format_rupees(r)}" if r else "none" for r in removed]
        name = _in_words(key, result) or detail
        turn.add("row", " | ".join([name, *cells]), result.proof.get(key, ()))
    turn.add("row", " | ".join(["The policy pays", *(format_rupees(c.insurer) for c in columns)]))
    if causes := [CAUSES[c.key] for c in result.simulation.causes]:
        open_things = "one thing is" if len(causes) == 1 else "several things are"
        turn.add("text", f"It is a range because {open_things} open: {', and '.join(causes)}.")


def _refused(turn: Turn, doc: Doc, session: Session, what: str, several: bool) -> bool:
    """No sum for a treatment that the policy does not cover."""
    if not doc.rules or not doc.verified:
        return False
    verdict = decide(doc.rules, doc.document, session.situation)
    if verdict.outcome is not Outcome.NOT_COVERED:
        return False
    turn.verdicts.append(verdict)
    failed = next(c for c in verdict.checks if c.state is State.FAIL and c.evidence)
    if not several:
        turn.add("verdict", "No")
    name = doc.name if several else "The policy"
    turn.add("text", f"{name} pays nothing of a bill{what}. {failed.text}", failed.evidence)
    turn.add("text", "If the bill is for something else, tell me what it was for.")
    return True


def _only_if(turn: Turn, doc: Doc, treatment: Treatment, session: Session, several: bool) -> None:
    """An amount is worth nothing if the treatment is not covered. So it names what is still open."""
    if not doc.verified:
        return
    assert doc.rules  # noqa: S101
    verdict = decide(doc.rules, doc.document, session.situation)
    turn.verdicts.append(verdict)
    lead = f"{doc.name}: " if several else ""
    if doubt := _may_be_excluded(doc, session):
        if several:
            turn.add("text", f"{lead}It may also pay nothing. {doubt.text}", doubt.evidence)
        return
    if early := _too_early(doc, session):
        if several:
            text = f"{lead}It pays this only after an accident. {early.text}"
            turn.add("waiting", text, early.evidence)
        return
    checks = tuple(c for c in verdict.checks if c.key not in ("stay", "special"))
    rest = _conditions(doc, replace(verdict, checks=checks), treatment, session)
    if rest:
        turn.add("text", f"{lead}It pays this only if:")
    for text, evidence in rest:
        turn.add("open", text, evidence)


def _in_words(key: str, result: Estimate) -> str:
    """A step as its name and the reason. It names only figures that hold for the whole range."""
    case = result.base
    match key:
        case "non_medical":
            return "Items the policy does not pay for: gloves, kits and other non-medical items."
        case "room_limit" if case.ward_cap is not None:
            return f"Room above the daily limit: {_per_day(case.ward_cap, case.bill.ward_days)}"
        case "icu_limit" if case.icu_cap is not None:
            return f"ICU above the daily limit: {_per_day(case.icu_cap, case.bill.icu_days)}"
        case "ambulance" if case.ambulance_cap is not None:
            most = format_rupees(case.ambulance_cap)
            return f"Ambulance above its limit: the policy pays at most {most} for it."
        case "proportionate":
            return (
                "Other charges, because of the room: the daily rate is above the limit, so the"
                " policy pays only a part of the charges that go with the room."
            )
        case "room_share":
            return (
                "Higher room: the daily rate is above the limit, so the policy takes a fixed share"
                " off the whole claim."
            )
        case "head_limit":
            most = [
                f"{format_rupees(cap)} for {name}"
                for name, heads, cap in case.head_caps
                if sum(case.bill[head] for head in heads) > cap
            ]
            return f"Limits for each kind of cost: the policy pays at most {' and '.join(most)}."
        case "deductible":
            return f"Deductible: you pay the first {format_rupees(case.deductible)} yourself."
        case "copay":
            open_share = any(cause.key == "zone_copay" for cause in result.simulation.causes)
            share = "a fixed share" if open_share else f"{float(case.copay_percent):g}%"
            return f"Your share (co-payment): you pay {share} of the claim yourself."
        case "sublimit" if case.sublimit is not None:
            most = format_rupees(case.sublimit)
            return f"Limit for this treatment: the policy pays at most {most} for it."
        case "cover":
            left = format_rupees(case.cover_left)
            return f"Limit of your cover: the policy pays at most {left} more this year."
        case _:
            return ""


def _per_day(cap: int, days: int) -> str:
    text = f"the policy pays at most {format_rupees(cap)} a day"
    return f"{text}, so {format_rupees(cap * days)} for {days} days." if days > 1 else f"{text}."


def _several(turn: Turn, cases: Sequence[_Case], total: int, what: str) -> None:
    best = max(cases, key=lambda case: case.result.simulation.low.insurer)
    worst = best.result.simulation.low.insurer
    clear = all(c is best or c.result.simulation.high.insurer < worst for c in cases)
    if clear:
        turn.add("text", f"For a bill of {format_rupees(total)}{what}, {best.doc.name} pays more.")
    else:
        turn.add(
            "text", f"For a bill of {format_rupees(total)}{what}, neither policy is clearly ahead."
        )
    turn.add("columns", "Policy | The policy pays | You pay")
    for case in cases:
        low, high = case.result.simulation.low, case.result.simulation.high
        you = format_rupees(high.person)
        if low.person != high.person:
            you += f" to {format_rupees(low.person)}"
        proof = dict.fromkeys(
            e for key, _ in _steps([low, high]) for e in case.result.proof.get(key, ())
        )
        turn.parts.append(
            Part("row", f"{case.doc.name} | {case.result.text} | {you}", tuple(proof)[:4])
        )


def _steps(columns: Sequence[Settlement]) -> list[tuple[str, str]]:
    return list(dict.fromkeys((s.key, s.detail) for column in columns for s in column.steps))


def _most_useful(session: Session, cases: Sequence[_Case]) -> str | None:
    """The one figure that would change the result most, among those the person can know."""
    if session.money.sum_insured is None and "sum_insured" not in session.unsure:
        return "sum_insured"
    for case in cases:
        for cause in sorted(case.result.simulation.causes, key=lambda c: -c.effect):
            if cause.key in ASKS and cause.key not in session.unsure:
                return cause.key
    for fact in ("room_limit", "icu_limit", "deductible", "copay"):
        if fact in session.unsure:
            continue
        if any(getattr(case.money, fact) == UNSURE for case in cases):
            return fact
    return None


OWN_SHARE = "What you pay yourself"
# The proven terms of a checked policy, in the order in which they matter to a person.
_GROUPS = {
    OWN_SHARE: (
        "room_limit", "icu_limit", "room_penalty", "head_limits", "copay", "deductible",
        "non_medical",
    ),
    "When cover starts": ("initial_wait", "specific_wait", "pre_existing_wait", "moratorium"),
    "What else it pays": (
        "pre_days", "post_days", "ambulance", "organ_donor", "bonus", "restore",
    ),
}  # fmt: skip


def overview(docs: Sequence[Doc], only: str = "") -> Turn:
    """A checked policy in short, or one group of it. Code has every fact, so no model is needed."""
    turn = Turn()
    for doc in docs:
        assert doc.rules  # noqa: S101
        if len(docs) > 1:
            turn.add("heading", doc.name)
        if not only:
            turn.add("text", f"{doc.rules.product} is a health policy from {doc.rules.insurer}.")
        for title, keys in _GROUPS.items():
            if only not in ("", title):
                continue
            terms = [(OVERVIEW[key], doc.rules.term(key)) for key in keys]
            turn.add("heading" if len(docs) == 1 else "text", title)
            for name, term in terms:
                if term.known:
                    turn.add("bullet", f"{name}: {term.summary}", term.evidence[:2])
    if only:
        turn.notes.append(
            "Give me a bill, or type its charges, and I will work out your share in rupees."
        )
    else:
        turn.suggestions = ["What is not covered?", "Is cataract surgery covered?"]
    return turn


def side_by_side(docs: Sequence[Doc]) -> Turn:
    """Checked policies in one table, from their proven terms."""
    turn = Turn()
    turn.add("columns", " | ".join(["", *(doc.name for doc in docs)]))
    for key, name in OVERVIEW.items():
        terms = [doc.rules.term(key) for doc in docs if doc.rules]
        if any(term.known for term in terms):
            cells = [term.summary if term.known else "Not found" for term in terms]
            text = " | ".join([name, *(cell.replace(" | ", " / ") for cell in cells)])
            turn.parts.append(Part("row", text, cells=tuple(term.evidence[:1] for term in terms)))
    return turn


_CODE = re.compile(r"\W*\(?\s*code\W*exc.*", re.IGNORECASE | re.DOTALL)
MOST_EXCLUSIONS = 20


def exclusions(doc: Doc) -> Turn | None:
    """What the policy lists as not covered, by its own headings. None if they cannot be read."""
    coded: list[Clause] = []
    other: list[Clause] = []
    for clause in doc.clauses:
        if (
            clause.kind is Kind.EXCLUSION
            and re.match(r"[\d(]", clause.name)
            and not re.search(r"exclusions\W*$", clause.name, re.IGNORECASE)  # a title, no entry
        ):
            is_coded = re.search(r"code\W*exc", clause.text[:200], re.IGNORECASE)
            (coded if is_coded else other).append(clause)
    if len(coded) < 5:  # the regulator prescribes far more, so the reader missed the list
        return None
    listed = [c for c in other if c.start > coded[0].start]  # the list goes on after the coded ones
    turn = Turn()
    turn.add("text", "The policy lists these as not covered:")
    shown = [*coded, *listed][:MOST_EXCLUSIONS]
    for clause in shown:
        found = Evidence(
            clause.text[:400], clause.start, clause.start + min(400, len(clause.text)),
            clause.page, document=clause.document,
        )  # fmt: skip
        turn.add("bullet", _plain_name(clause), [found])
    turn.add(
        "text", "Some of these are paid after all in special cases. Ask me about the one you need."
    )
    left = len(coded) + len(listed) - len(shown)
    more = f"{left} more entries" if left else "more"
    turn.notes.append(f"Waiting periods come on top, and the exclusions section may hold {more}.")
    return turn


def _plain_name(clause: Clause) -> str:
    """ "4.4.5 COSMETIC OR PLASTIC SURGERY (Code- Excl08)" as "Cosmetic or plastic surgery"."""
    name = re.sub(r"^\(?[\d.]+\)?\s*", "", " ".join(clause.text[:220].split()))
    name = re.split(r"(?<=[a-z]{3})\. ", _CODE.sub("", name))[0].strip(" :.,-")
    if name.isupper():
        name = name.lower()
    if len(name) > 90:
        name = f"{name[:90].rsplit(' ', 1)[0]} …"
    return name[:1].upper() + name[1:]
