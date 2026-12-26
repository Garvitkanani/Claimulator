"""What the chat remembers, and what one reply holds. Both live in memory only."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from claimulator.conversation.asks import SITUATION
from claimulator.knowledge.terms import Evidence
from claimulator.reasoning.answer import Part
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.claim import UNSURE, Estimate, Money
from claimulator.reasoning.verdict import Situation, Verdict


@dataclass(slots=True)
class Turn:
    """One reply. `parts` is the reply itself, everything else is small print around it."""

    parts: list[Part] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    working: list[str] = field(default_factory=list)  # how code reached the figures
    suggestions: list[str] = field(default_factory=list)  # ready-made next messages
    caution: str = ""  # how far this reply can be trusted
    verdicts: list[Verdict] = field(default_factory=list)
    estimates: list[Estimate] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(part.text for part in self.parts)

    def add(self, kind: str, text: str, sources: Iterable[Any] = ()) -> None:
        self.parts.append(Part(kind, text, tuple(sources)))


@dataclass(slots=True)
class Session:
    """Facts are kept as facts, not as old messages, so that a long chat cannot distort them."""

    situation: Situation = field(default_factory=Situation)
    money: Money = field(default_factory=Money)
    mode: str = ""  # "cover" or "claim" while the last reply was about one
    asking: str | None = None  # the fact we asked for last
    unsure: set[str] = field(default_factory=set)
    illness: str = ""  # what the model called it, when our list of treatments does not know it
    named_in: Evidence | None = None  # the waiting list or exclusion of the policy that names it
    room_told: bool = False  # the room limit came from the prices of one hospital
    daily: bool = False  # the room was given as a price for one day
    # Prices for one day that count once so far, because we still ask for the number of days.
    one_day: set[Head] = field(default_factory=set)
    topic: str = ""  # the last message that named a subject; the next one may build on it
    last: Turn | None = None  # our last reply, for "make it shorter"

    def new_case(self, treatment: str | None) -> None:
        """Another treatment. How long the cover has run stays, the facts of the old case do not."""
        old = self.situation
        self.situation = Situation(
            treatment=treatment, days_covered=old.days_covered, exact_time=old.exact_time
        )
        self.unsure -= SITUATION - {"days_covered", "start_date"}

    def apply_profile(self, profile: Mapping[str, Any]) -> None:
        """Take over the values from the schedule and from earlier chats."""
        keys = ("sum_insured", "room_limit", "deductible", "copay", "extras_covered")
        self.money = replace(self.money, **{k: profile[k] for k in keys if k in profile})
        if start := profile.get("start_date"):
            self.learn("start_date", start)

    def learn(self, fact: str, value: Any) -> None:
        """Store one fact. "Not sure" is an answer too, and it is not asked again."""
        if value == UNSURE:
            self.unsure.add(fact)
            if fact not in SITUATION and fact != "sum_insured":
                self.money = replace(self.money, **{fact: UNSURE})
        elif fact == "start_date":
            days = (date.today() - date.fromisoformat(value)).days
            self.situation = replace(self.situation, days_covered=max(0, days), exact_time=True)
        elif fact == "days_covered":
            self.situation = replace(self.situation, days_covered=value, exact_time=False)
        elif fact in SITUATION:
            self.situation = replace(self.situation, **{fact: value})
        else:
            self.money = replace(self.money, **{fact: value})
            if other := {"cover_used": "cover_left", "cover_left": "cover_used"}.get(fact):
                self.money = replace(self.money, **{other: None})  # the later sentence counts

    def learn_bill(self, charges: Mapping[Head, int], days: Mapping[Head, int]) -> None:
        self.money = replace(
            self.money,
            charges={**self.money.charges, **charges},
            ward_days=days.get(Head.ROOM, self.money.ward_days),
            icu_days=days.get(Head.ICU, self.money.icu_days),
        )

    def known_facts(self) -> list[str]:
        """Confirmed facts in words, for the model."""
        facts = []
        if self.situation.exact_time and self.situation.days_covered is not None:
            months = int(self.situation.days_covered / 30.4375)
            facts.append(f"The policy has run for {months} months without a break.")
        if self.money.sum_insured:
            facts.append(f"The sum insured is Rs. {self.money.sum_insured // 100:,}.")
        return facts
