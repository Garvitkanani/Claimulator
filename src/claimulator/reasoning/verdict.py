"""Decide Covered, Not covered or Unclear with fixed rules.

"Covered" is the dangerous answer, so it needs every check to pass. A failed check needs the exact
words of the policy. Everything else is "Unclear", together with the question that would settle it.
"""

from dataclasses import dataclass, replace
from enum import StrEnum

from claimulator.documents.model import Document
from claimulator.knowledge.terms import Evidence, PolicyRules, Term, Treatment, locate, treatments


class Outcome(StrEnum):
    COVERED = "Covered"
    NOT_COVERED = "Not covered"
    UNCLEAR = "Unclear"


class State(StrEnum):
    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Situation:
    """What the person told us about the treatment. None means not known yet."""

    treatment: str | None = None  # an id from treatments.toml
    treatment_text: str = ""  # the person's words, when the treatment is not on our list
    days_covered: int | None = None  # continuous cover
    exact_time: bool = False  # True when it was worked out from a date
    accident: bool | None = None
    pre_existing: bool | None = None
    declared: bool | None = None  # the existing condition was told to the insurer
    stay: str | None = None  # "full" (24 hours or more), "day_care" or "short"
    special: bool | None = None  # alcohol, crime, self-harm, paid sport, war


@dataclass(frozen=True, slots=True)
class Check:
    key: str
    state: State
    text: str
    evidence: tuple[Evidence, ...] = ()
    asks: str | None = None  # the fact that would settle this check


@dataclass(frozen=True, slots=True)
class Verdict:
    outcome: Outcome
    reason: str
    checks: tuple[Check, ...]

    @property
    def open_facts(self) -> tuple[str, ...]:
        """Facts still worth asking for. Empty once nothing can change the outcome."""
        if self.outcome is not Outcome.UNCLEAR:
            return ()
        if any(c.state is State.UNKNOWN and c.asks is None for c in self.checks):
            return ()  # no answer from the person can make this certain
        return tuple(dict.fromkeys(c.asks for c in self.checks if c.asks))


def decide(rules: PolicyRules, document: Document, situation: Situation) -> Verdict:
    treatment = treatments().get(situation.treatment or "")
    checks = [
        _policy(rules),
        _treatment(treatment, situation),
        _exclusion(rules, treatment, document),
        _first_days(rules, situation),
        _listed_wait(rules, treatment, situation),
        _existing(rules, situation),
        _stay(rules, situation),
        _special(document, situation),
    ]
    failed = next((c for c in checks if c.state is State.FAIL and c.evidence), None)
    if failed:
        return Verdict(Outcome.NOT_COVERED, failed.text, tuple(checks))
    # A failure without the policy's own words is not strong enough for "Not covered".
    checks = [replace(c, state=State.UNKNOWN) if c.state is State.FAIL else c for c in checks]
    unknown = [c for c in checks if c.state is State.UNKNOWN]
    if unknown:
        blocking = next((c for c in unknown if c.asks is None), unknown[0])
        return Verdict(Outcome.UNCLEAR, blocking.text, tuple(checks))
    return Verdict(
        Outcome.COVERED,
        "Every check passed, based on what you told me and the policy wording.",
        tuple(checks),
    )


def _months(days: int) -> float:
    return days / 30.4375


def _waited(situation: Situation, months: int) -> State:
    """Whether a waiting period is over. A rounded "2 years" cannot prove exactly 24 months."""
    if situation.days_covered is None:
        return State.UNKNOWN
    slack = 0.05 if situation.exact_time else 1.0 if months >= 12 else 0.5
    covered = _months(situation.days_covered)
    if covered >= months + slack:
        return State.PASS
    return State.UNKNOWN if covered >= months - slack else State.FAIL


def _policy(rules: PolicyRules) -> Check:
    cover = rules.term("covering_clause")
    if not rules.verified or not cover.known:
        return Check(
            "policy",
            State.UNKNOWN,
            "This policy is not one of the checked policies, so I cannot confirm cover."
            " The clauses below still show what it says.",
            cover.evidence,
        )
    return Check("policy", State.PASS, cover.summary, cover.evidence)


def _treatment(treatment: Treatment | None, situation: Situation) -> Check:
    if treatment:
        return Check("treatment", State.PASS, f"Treatment: {treatment.name}.")
    if situation.treatment_text:
        return Check(
            "treatment",
            State.UNKNOWN,
            f"I do not recognise “{situation.treatment_text}” well enough to check it against"
            " every list in the policy.",
        )
    return Check("treatment", State.UNKNOWN, "Which treatment is it?", asks="treatment")


def _exclusion(rules: PolicyRules, treatment: Treatment | None, document: Document) -> Check:
    partly = rules.limited.get(treatment.id) if treatment else None
    if partly:
        return Check("exclusion", State.UNKNOWN, partly.summary, partly.evidence)
    if treatment is None or not treatment.exclusion:
        return Check("exclusion", State.PASS, "No standard exclusion names this treatment.")
    found = next((e for q in treatment.quotes if (e := locate(document, q))), None)
    if found is None:
        return Check(
            "exclusion",
            State.UNKNOWN,
            f"{treatment.name} is usually excluded, but I could not find this policy's rule.",
        )
    if not rules.verified:  # a benefit that nobody has checked may pay for it all the same
        text = f"An exclusion names this: {treatment.name.lower()}. A benefit may still pay for it."
        return Check("exclusion", State.UNKNOWN, text, (found,))
    if treatment.exclusion == "always":
        text = f"The policy excludes this: {treatment.name.lower()}."
        return Check("exclusion", State.FAIL, text, (found,))
    text = f"{treatment.name} has a conditional exclusion. {treatment.condition}"
    return Check("exclusion", State.UNKNOWN, text, (found,))


def _first_days(rules: PolicyRules, situation: Situation) -> Check:
    term = rules.term("initial_wait")
    if not term.known:
        return _not_stated("initial_wait", "the first waiting period")
    days = int(term.value["days"])
    if situation.days_covered is not None and situation.days_covered > days:
        return Check("initial_wait", State.PASS, f"The first {days} days are over.", term.evidence)
    if situation.accident:
        text = f"The first {days} days do not matter for an accident."
        return Check("initial_wait", State.PASS, text, term.evidence)
    if situation.days_covered is None:
        text = f"Illness in the first {days} days is not covered."
        return Check("initial_wait", State.UNKNOWN, text, term.evidence, "days_covered")
    if situation.accident is None:
        text = f"You are inside the first {days} days. Only accidents are covered in that time."
        return Check("initial_wait", State.UNKNOWN, text, term.evidence, "accident")
    text = f"Illness in the first {days} days is not covered."
    return Check("initial_wait", State.FAIL, text, term.evidence)


def _listed_wait(rules: PolicyRules, treatment: Treatment | None, situation: Situation) -> Check:
    key = "specific_wait"
    term = rules.term(key)
    if not term.known or not rules.waits:
        return _not_stated(key, "the waiting list for named treatments")
    longest = max(rule.months for rule in rules.waits)
    if _waited(situation, longest) is State.PASS:
        text = f"You have passed the longest treatment waiting period ({longest} months)."
        return Check(key, State.PASS, text, term.evidence)
    names = treatment.id if treatment else ""
    strict = any(not r.accident_exempt and names in {**r.listed, **r.maybe} for r in rules.waits)
    if situation.accident and term.value.get("accident_exempt") and not strict:
        text = "The treatment waiting list does not apply to an accident."
        return Check(key, State.PASS, text, term.evidence)
    if treatment is None:
        text = "Some named treatments have a waiting period."
        return Check(key, State.UNKNOWN, text, term.evidence, "treatment")

    # A treatment can stand in two lists, such as arthritis at 24 and osteoarthritis at 36 months.
    # Every list has to be passed, so the first one that is not passed decides.
    passed = None
    for rule in sorted(rules.waits, key=lambda r: r.months):
        listed = rule.listed.get(treatment.id)
        maybe = rule.maybe.get(treatment.id)
        if not listed and not maybe:
            continue
        if situation.accident and rule.accident_exempt and term.value.get("accident_exempt"):
            continue
        proof = tuple(e for e in (listed or maybe, rule.heading) if e)
        state = _waited(situation, rule.months)
        time = _time(rule.months)
        if situation.days_covered is None:
            text = f"This treatment may need {time} of cover first."
            return Check(key, State.UNKNOWN, text, proof, "days_covered")
        if state is State.PASS:
            passed = Check(key, State.PASS, f"You have passed the {time} wait.", proof)
            continue
        if state is State.UNKNOWN:
            text = f"You are very close to the {time} limit. The exact start date decides it."
            return Check(key, state, text, proof, None if situation.exact_time else "start_date")
        if not rules.verified:  # read by a pattern, which is not enough for "Not covered"
            text = f"The {time} waiting list of this policy seems to name this treatment."
            return Check(key, State.UNKNOWN, text, proof)
        if maybe:
            text = f"The {time} waiting list may include this treatment. The wording is not clear."
            return Check(key, State.UNKNOWN, text, proof)
        if not rule.accident_exempt:
            text = f"This treatment is covered only after {time}."
            if not treatment.exclusion:  # nobody asks whether an accident caused a birth
                text += " The policy names no exception for an accident."
            return Check(key, State.UNKNOWN if situation.accident else State.FAIL, text, proof)
        if situation.accident is None:
            text = f"This treatment has a wait of {time}, and yours is not over. Only an accident changes that."
            return Check(key, State.UNKNOWN, text, proof, "accident")
        text = f"This treatment is covered only after {time}.{_may_differ(term)}"
        return Check(key, State.FAIL, text, proof)
    text = "This treatment is not on the policy's waiting list."
    return passed or Check(key, State.PASS, text, term.evidence)


def waiting_answer(
    rules: PolicyRules, treatment: Treatment, had_before: bool
) -> tuple[str, list[Evidence]] | None:
    """Say from what the policy lists how long a treatment waits. None if that is not certain."""
    first, existing = rules.term("initial_wait"), rules.term("pre_existing_wait")
    specific = rules.term("specific_wait")
    if treatment.exclusion or treatment.id in rules.limited:
        return None
    if not rules.verified and not existing.known:
        return None  # half of the answer is missing, and people often had the condition before
    listed = [rule for rule in rules.waits if treatment.id in rule.listed]
    maybe = [rule for rule in rules.waits if treatment.id in rule.maybe]
    longest = max(listed, key=lambda rule: rule.months, default=None)
    waited = longest.months if longest else 1
    before = int(existing.value["months"]) if existing.known else 0

    if had_before:
        if not before:
            return None
        text = (
            f"{treatment.name}, if you already had it when you bought the policy: covered after"
            f" {max(before, waited)} months of cover without a break, and only if you told the"
            " insurer about it when you applied."
        )
        return text, [existing.evidence[0], *([longest.listed[treatment.id]] if longest else [])]
    if longest:
        text = f"{treatment.name}: covered after {_time(waited)} of cover without a break."
        if specific.value.get("accident_exempt") and longest.accident_exempt:
            text += " This wait does not apply if an accident is the cause."
        proof = [longest.listed[treatment.id], longest.heading]
    elif rules.verified and rules.waits and first.known and not maybe:
        text = (
            f"{treatment.name} is not on this policy's waiting list."
            f" As for every illness, the first {first.value['days']} days are not covered."
        )
        proof = [specific.evidence[0], first.evidence[0]]
    else:
        return None
    for rule in maybe:
        if rule.months > waited:
            text += f" It may also be on the {_time(rule.months)} list. The wording is not clear."
            proof.append(rule.maybe[treatment.id])
    if before > waited:
        text += (
            " If you already had the condition before you bought the policy, the wait is"
            f" {before} months."
        )
        proof.append(existing.evidence[0])
    return text, proof


def _time(months: int) -> str:
    return "90 days" if months == 3 else f"{months} months"


def _existing(rules: PolicyRules, situation: Situation) -> Check:
    key = "pre_existing"
    term = rules.term("pre_existing_wait")
    if situation.pre_existing is False:
        return Check(key, State.PASS, "It is not linked to a condition you already had.")
    if situation.pre_existing is None and situation.accident:
        return Check(key, State.PASS, "An accident is no condition that you already had.")
    if not term.known:
        return _not_stated(key, "the wait for existing conditions")
    months = int(term.value["months"])
    if situation.pre_existing is None:
        text = f"Conditions you already had are covered only after {months} months."
        return Check(key, State.UNKNOWN, text, term.evidence, "pre_existing")
    state = _waited(situation, months)
    if situation.days_covered is None:
        text = f"Existing conditions need {months} months of cover first."
        return Check(key, State.UNKNOWN, text, term.evidence, "days_covered")
    if state is State.FAIL:
        text = f"Existing conditions are covered only after {months} months.{_may_differ(term)}"
        return Check(key, State.FAIL, text, term.evidence)
    if state is State.UNKNOWN:
        text = f"You are very close to the {months}-month limit. The exact start date decides it."
        return Check(
            key, state, text, term.evidence, None if situation.exact_time else "start_date"
        )
    most = term.value.get("max_months")
    if most and _waited(situation, int(most)) is not State.PASS:
        text = f"The {months} months are over, but your schedule may show a personal wait of up to {most} months."
        return Check(key, State.UNKNOWN, text, term.evidence)
    if term.value.get("permanent"):
        text = (
            f"The {months} months are over. But your schedule may list the condition as excluded for"
            " good, so look there first."
        )
        return Check(key, State.UNKNOWN, text, term.evidence)
    if situation.declared is None:
        text = "An existing condition is covered only if you told the insurer when you applied."
        return Check(key, State.UNKNOWN, text, term.evidence, "declared")
    if not situation.declared:
        text = "The condition was not declared, so the insurer may refuse this."
        return Check(key, State.UNKNOWN, text, term.evidence)
    text = f"The {months}-month wait is over and the condition was declared."
    return Check(key, State.PASS, text, term.evidence)


def _may_differ(term: Term) -> str:
    return " Your schedule may show another time." if term.value.get("schedule") else ""


def _stay(rules: PolicyRules, situation: Situation) -> Check:
    term = rules.term("min_hours")
    if situation.stay == "full":
        return Check("stay", State.PASS, "The stay is long enough.", term.evidence)
    if situation.stay == "day_care":
        text = "Day care treatment does not need a 24-hour stay."
        return Check("stay", State.PASS, text, term.evidence)
    hours = int(term.value.get("hours", 24))
    if situation.stay == "short" and hours < 24:
        text = f"The policy needs a stay of at least {hours} hours."
        return Check("stay", State.UNKNOWN, text, term.evidence)
    if situation.stay == "short":
        text = "A stay under 24 hours is covered only for day care treatment."
        return Check("stay", State.FAIL, text, term.evidence)
    text = f"The policy needs a stay of {hours} hours or a day care treatment."
    return Check("stay", State.UNKNOWN, text, term.evidence, "stay")


def _special(document: Document, situation: Situation) -> Check:
    if situation.special is False:
        return Check("special", State.PASS, "No special circumstance that the policy excludes.")
    found = locate(document, "commit a breach of law with criminal intent")
    proof = (found,) if found else ()
    if situation.special:
        text = "Alcohol, drugs, crime, self-harm, war or paid sport can remove the cover."
        return Check("special", State.UNKNOWN, text, proof)
    text = "Some circumstances remove the cover."
    return Check("special", State.UNKNOWN, text, proof, "special")


def _not_stated(key: str, what: str) -> Check:
    return Check(key, State.UNKNOWN, f"I could not confirm {what} in this policy.")
