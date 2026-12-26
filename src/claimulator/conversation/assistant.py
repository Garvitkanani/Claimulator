"""One chat over the person's documents.

Every message takes one of a few ways, chosen by fixed rules: a question, a longer text, a comparison,
a calculation, a coverage check or a claim. The person never sees or picks a way. All of them end in
the same kind of reply: parts of text, each with the places that prove it.
"""

import re
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from claimulator.conversation import insurance
from claimulator.conversation import understanding as read
from claimulator.conversation.asks import ASKS, read_reply
from claimulator.conversation.bill import BillLine, ReadBill, added_up, biggest, label, read_bill
from claimulator.conversation.library import PROFILE_KEYS, Doc, Shelf, remembered
from claimulator.conversation.session import Session, Turn
from claimulator.conversation.telling import Told, by_rules, figures_in, tell, together
from claimulator.conversation.understanding import Meaning
from claimulator.knowledge.clauses import Clause, Kind
from claimulator.knowledge.nature import Nature
from claimulator.knowledge.terms import Evidence, checked_facts, find_treatment, locate, treatments
from claimulator.money import format_rupees
from claimulator.progress import Progress, Stopped
from claimulator.reasoning.answer import Fact, Part, Shape, answer, formal_terms
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.claim import Money
from claimulator.reasoning.compose import Written, compare, rewrite, write
from claimulator.reasoning.compute import work_out
from claimulator.reasoning.personal import Person, read_person
from claimulator.reasoning.runtime import LocalModel, ModelError
from claimulator.reasoning.verdict import Situation, waiting_answer
from claimulator.retrieval.encoders import Embedder
from claimulator.retrieval.search import BUDGET, Found, evidence_for
from claimulator.storage.vault import VaultError

_ACCIDENT = re.compile(r"\baccident|\binjur|\bcrash|\bfell\b|\bfall\b", re.IGNORECASE)
# The figure comes from docs/evaluation.md. Update both together.
UNCHECKED = (
    "This policy is not one that I know well. In our tests on such policies, about one answer"
    " in four was wrong, so please check the source."
)
NOTHING_YET = (
    "Drop a document here first, or add one with the plus sign. Then ask me anything about it."
)
WRITE_BUDGET = 11_000  # characters of evidence for a longer text
LONGEST_READ = 72_000  # characters of one document that a summary goes through
# What a person wants to know about any health policy. Used when a request names no subject.
TOPICS = (
    "room rent limit per day", "ICU limit", "co-payment share of each claim",
    "first 30 days waiting period", "waiting period for listed treatments",
    "pre-existing disease waiting period", "exclusions what is not covered",
    "restore or recharge of the sum insured", "cumulative bonus", "ambulance limit",
    "pre and post hospitalization days",
)  # fmt: skip


_LONG_NUMBER = re.compile(r"\d[\d,]{24,}")  # an account or a code, never an amount
# Words of an illness that say too little to look for.
_VAGUE = frozenset({
    "surgery", "operation", "treatment", "disease", "illness", "infection", "severe", "acute", "injury", "problem",
    "admission", "hospital", "stomach", "fever", "accident", "pain", "removal", "condition", "medical", "newly",
})  # fmt: skip
# Parts of a bill that stay the same when the person corrects its total.
_PARTS = frozenset({Head.ROOM, Head.ICU, Head.NON_MEDICAL, Head.AMBULANCE})


class Chat:
    def __init__(
        self,
        docs: Sequence[Doc],
        model: LocalModel | None,
        embedder: Embedder | None = None,
        save: Callable[[str, dict[str, Any]], object] = lambda document, values: None,
    ) -> None:
        self.model = model
        self.session = Session()
        self._left_out: list[str] = []  # costs of this claim that came too early or too late
        self._told: Told | None = None  # what the model read in the message at hand
        self._embedder = embedder
        self._save = save  # keeps values that the person confirmed
        self._bills: dict[str, ReadBill] = {}
        self._named: set[str] = set()  # documents whose saved figures we have named already
        self.lock = threading.RLock()  # one message at a time, so that replies cannot mix
        self.history: list[tuple[str, Turn]] = []
        self.traces: deque[dict[str, Any]] = deque(maxlen=20)  # how the last replies came about
        self.use(docs)

    def use(self, docs: Sequence[Doc]) -> None:
        """Change the documents of this chat. What was said before stays."""
        with self.lock:
            self.shelf = Shelf(docs, self._embedder)
            for doc in docs:
                self.session.apply_profile(doc.profile)

    def forget(self) -> None:
        """Drop everything the person said about themselves. The documents still count."""
        with self.lock:
            self.session.money = Money()
            self.session.situation = Situation()
            self.use(self.docs)

    @property
    def docs(self) -> list[Doc]:
        return self.shelf.docs

    def say(self, message: str, progress: Progress | None = None) -> Turn:
        progress = progress or Progress()
        with self.lock:
            topic = self.session.topic
            before = {doc.id: remembered(doc.profile) for doc in self.docs}
            try:
                turn = self._say(message.strip()[:4000], progress)
            except Stopped:
                self.session.topic = topic  # a stopped question leaves nothing behind
                raise
            finally:
                if progress.steps:
                    self.traces.append({"steps": progress.steps})
            if turn.verdicts or turn.estimates:
                self._name_figures(turn, before)
            self.history.append((message, turn))
            return turn

    def _name_figures(self, turn: Turn, before: Mapping[str, list[str]]) -> None:
        """A schedule may be misread or out of date, so the person sees what we took from it."""
        for doc in self.docs:
            # What the message itself has just told us needs no repeating.
            figures = [f for f in remembered(doc.profile) if f in before.get(doc.id, [])]
            if figures and doc.id not in self._named:
                self._named.add(doc.id)
                turn.notes.append(
                    f"From {doc.name}: {'; '.join(figures)}. Tell me if one is wrong."
                )

    def _say(self, message: str, progress: Progress) -> Turn:
        if not self.docs:
            return _text(HELLO if read.understand(message).kind == "chat" else NOTHING_YET)
        policies = self.shelf.of(Nature.POLICY)
        session = self.session
        self._told, self._left_out = None, []
        message = _LONG_NUMBER.sub(lambda m: m[0][:25], re.sub(r"[^\S\n]+", " ", message))
        if session.asking and _names_another(session.asking, message):
            session.asking = (
                None  # "the deductible is 25,000" does not answer "what is the co-payment?"
            )
        if session.asking and (reply := read_reply(session.asking, message)):
            if len(message.split()) > 2:  # "no, never, and I stayed two nights" holds more facts
                self._change(message)
            self._price_the_stay(*reply)
            return self._again(progress, self._learn(*reply))
        if session.asking and read.read_yes_no(message) is not None and len(message.split()) < 3:
            return _text(f"I did not get that. {ASKS[session.asking].text}")
        session.asking = None
        message = read.completed(read.in_english_units(message), session.topic)
        meaning = read.understand(
            message,
            policy=bool(policies),
            other=len(self.docs) > len(policies),
            several=len(self.docs) > 1,
            bill=bool(self.shelf.of(Nature.BILL)),
            before=session.last.text if session.last else "",
        )
        if meaning.kind == "chat":
            return _text(HELLO)
        if meaning.kind in ("ask", "cover", "claim", "compute") and self._tells_a_case(
            message, meaning
        ):
            meaning = self._read_message(message, meaning, progress)
        remembered = self._remember(message)
        if session.mode and meaning.kind in ("ask", "cover", "claim", "compute"):
            same = meaning.treatment in (None, session.situation.treatment)
            same = same and not self._new_illness(message)
            if same and read.changes_the_case(message) and self._change(message):
                return self._again(progress, remembered)
        turn = self._answer(message, meaning, progress)
        turn.notes += remembered
        if not meaning.again or len(turn.parts) > 1 or any(p.sources for p in turn.parts):
            session.last = turn
        return turn

    def _new_illness(self, message: str) -> bool:
        """Whether the message is about another case than the one at hand, although our list knows no
        treatment in it."""
        if read.ANOTHER_CASE.search(message):
            return True
        illness = self._told.illness.lower() if self._told and not self._told.treatment else ""
        named = [w for w in re.findall(r"[a-z]{5,}", illness) if w not in _VAGUE]
        known = self.session.illness.lower()
        return any(w in message.lower() and w not in known for w in named)

    def _tells_a_case(self, message: str, meaning: Meaning) -> bool:
        """Whether the message holds figures about the person's own claim, or a treatment in words that our
        list does not know. Only a checked policy can use them."""
        if self.model is None or not any(d.verified for d in self.shelf.of(Nature.POLICY)):
            return False
        if read.is_another_benefit(message):
            return False
        if any(figure.kind == "money" for figure in figures_in(message)):
            return bool(
                self.session.mode == "claim"
                or meaning.kind == "claim"
                or read.may_be_a_claim(message)
            )
        return meaning.kind == "ask" and not meaning.treatment and read.asks_for_cover(message)

    def _read_message(self, message: str, meaning: Meaning, progress: Progress) -> Meaning:
        assert self.model  # noqa: S101
        progress.tell("stage", "message")
        earlier = self.session.topic if self.session.mode else ""
        if not (told := tell(self.model, message, earlier, progress)):
            return meaning
        self._told = told = together(message, by_rules(message, self._stay_days()), told)
        treatment = told.treatment or meaning.treatment
        if (
            self.session.mode == "claim"
            and not told.total
            and treatment in (None, self.session.situation.treatment)
        ):
            return replace(meaning, treatment=treatment)
        if told.charges and told.wants != "other":
            return replace(meaning, kind="claim", treatment=treatment)
        if (
            treatment
            and not told.charges
            and meaning.kind == "ask"
            and read.asks_for_cover(message)
        ):
            return replace(meaning, kind="cover", treatment=treatment)
        return replace(meaning, treatment=treatment)

    def _facts_told(self, message: str) -> Told:
        """What this message says, read by the model if it was asked, else by the rules."""
        return self._told or by_rules(message, self._stay_days())

    def _answer(self, message: str, meaning: Meaning, progress: Progress) -> Turn:
        earlier = self._earlier(message) if meaning.kind != "write" else self.session.topic
        about_the_claim = (
            meaning.kind in ("claim", "cover")
            or _MY_SHARE.search(message)
            or (self._told and self._told.charges)
        )
        chosen = self.shelf.about(message, by_search=not about_the_claim)
        policies = [doc for doc in chosen if doc.nature is Nature.POLICY]
        checked = [doc for doc in policies if doc.verified]
        mode, self.session.mode = self.session.mode, ""
        if meaning.kind == "cover" and checked:
            self.session.new_case(meaning.treatment)
            self._change(message)
            turn = insurance.cover(checked, self.session)
            for doc in policies:
                if doc not in checked:
                    turn.notes.append(f"I know no checked rules for {doc.name}, so it is left out.")
            return turn
        bills = self.shelf.of(Nature.BILL)
        share = _MY_SHARE.search(message) and bills
        charges = read.read_charges(message)[0]
        priced = read.is_a_stay(message) and (
            charges.keys() - {Head.AMBULANCE} or (not charges and read.read_total(message))
        )
        if meaning.kind == "claim" and not checked and not bills and not priced:
            # An unchecked policy may have a limit for this one cost that the calculator cannot know.
            meaning = replace(meaning, kind="ask")
        if (meaning.kind == "claim" or share) and policies:
            self._new_claim(message, meaning.treatment)
            return self._claim(policies, progress)
        if turn := self._from_rules(message, meaning, chosen):
            return turn
        if (
            meaning.kind == "ask"
            and read.asks_wait(message)
            and (turn := self._waiting(message, earlier, policies))
        ):
            self.session.mode = mode  # "What if it was an accident?" may still follow
            return turn
        if self.model is None:
            return self._only_quotes(message, earlier, "The language model is not installed.")
        try:
            match meaning.kind:
                case "write":
                    return self._write(message, meaning, chosen, earlier, progress)
                case "compare" if len(chosen) > 1 or len(self.docs) > 1:
                    several = chosen if len(chosen) > 1 else self.docs
                    return self._compare(message, several, progress)
                case "compute" | "ask" if meaning.kind == "compute" or self._about_a_sum(message):
                    if turn := self._compute(message, chosen, earlier, progress):
                        return turn
            return self._ask(message, earlier, chosen, progress)
        except ModelError as error:
            progress.note("model failed", why=str(error))
            return self._only_quotes(message, earlier, str(error))

    def _about_a_sum(self, message: str) -> bool:
        """ "How much interest is that?" after a calculation asks for the next one."""
        last = self.session.last
        return bool(last and last.working and re.search(r"\bhow much\b.*\bthat\b", message, re.I))

    def _from_rules(self, message: str, meaning: Meaning, docs: Sequence[Doc]) -> Turn | None:
        """Requests that code can answer in full from what it has read. No model is needed."""
        bills = [doc for doc in docs if doc.nature is Nature.BILL]
        policies = [doc for doc in docs if doc.nature is Nature.POLICY]
        if len(bills) == 1 and (turn := _from_bill(bills[0], message)):
            return turn
        if len(policies) == 1 and _NOT_COVERED.search(message):
            turn = insurance.exclusions(policies[0])
            if turn:
                self._warn(turn)
            return turn
        if not policies or not all(doc.verified for doc in docs) or _WISHES.search(message):
            return None
        if _MY_SHARE.search(message):
            return insurance.overview(docs, insurance.OWN_SHARE)
        if meaning.again or _subject(message, docs):
            return None
        if meaning.form == "summary":
            return insurance.overview(docs)
        if meaning.kind == "compare" and len(docs) > 1:
            return insurance.side_by_side(docs)
        return None

    # --- What the person tells us ---------------------------------------------------------------

    def _earlier(self, message: str) -> str:
        """The last message that named a subject. This one may build on it."""
        earlier = self.session.topic
        if read.names_subject(message):
            self.session.topic = message
        return earlier

    def _learn(self, fact: str, value: Any) -> list[str]:
        """Store one fact, and save it with the policy if it belongs to the person."""
        self.session.learn(fact, value)
        policies = self.shelf.of(Nature.POLICY)
        if fact not in PROFILE_KEYS or value == "unsure" or len(policies) != 1:
            return []
        if policies[0].profile.get(fact) == value:
            return []
        try:
            self._save(policies[0].id, {fact: value})
        except VaultError:  # the answer counts more than the memory
            return ["I use this now, but I could not save it."]
        return [f"I will remember this for {policies[0].name}."]

    def _remember(self, message: str) -> list[str]:
        """ "My cover is 10 lakh" holds from now on. "If I had 10 lakh" does not."""
        if not _MINE.search(message):
            return []
        notes = []
        for fact, value in read.read_figures(message).items():
            if value != getattr(self.session.money, fact):
                notes += self._learn(fact, value)
        return list(dict.fromkeys(notes))

    def _price_the_stay(self, fact: str, days: Any) -> None:
        """ "Room 3,000 a day", and then "4" when we ask for how many days."""
        head = {"ward_days": Head.ROOM, "icu_days": Head.ICU}.get(fact)
        if head and head in self.session.one_day and isinstance(days, int) and days > 0:
            money = self.session.money
            charges = {**money.charges, head: money.charges.get(head, 0) * days}
            self.session.money = replace(money, charges=charges)
            self.session.one_day.discard(head)

    def _stay_days(self) -> dict[Head, int | None]:
        money = self.session.money
        return {Head.ROOM: money.ward_days, Head.ICU: money.icu_days}

    def _change(self, message: str) -> bool:
        """Take new facts for the case we are talking about. False if the message holds none."""
        session = self.session
        if session.mode == "claim":
            charges, days = self._corrected(message)
            told = self._facts_told(message)
            figures: dict[str, Any] = dict(told.figures)
            situation = told.situation
            time = situation.get("days_covered") if self._told else read.read_time_covered(message)
            if time is None and not (charges or days or figures):  # "what if I had it for 5 years"
                time = situation.get("days_covered")
            if time is not None:
                figures["days_covered"] = time
            figures |= {fact: situation[fact] for fact in ("accident",) if fact in situation}
            options = self._learn_options(told)
            for fact, value in figures.items():
                session.learn(fact, value)
            if charges or days:
                session.learn_bill(charges, days)
            return bool(charges or days or figures or options or self._left_out)
        found = dict(self._facts_told(message).situation)
        if session.situation.exact_time:
            found.pop("days_covered", None)
        for fact, value in found.items():
            session.learn(fact, value)
        return bool(found)

    def _learn_options(self, told: Told) -> bool:
        """ "No co-pay, and I have Safeguard". A share that the policy itself prints stays."""
        found = dict(told.options)
        rules = [doc.rules for doc in self.shelf.of(Nature.POLICY) if doc.rules]
        if any(r.term("copay").value.get("percent") for r in rules) and found.get("copay") == 0:
            del found["copay"]
        # The price of a shared room matters only where the policy pays for a kind of room.
        if "room_limit" in found and any(
            r.term("room_limit").value.get("kind") in ("percent", "tiers") for r in rules
        ):
            del found["room_limit"]
        if not any(r.term("room_limit").value.get("plans") for r in rules):
            found.pop("plan", None)
        self.session.room_told |= "room_limit" in found
        for fact, value in found.items():
            self.session.learn(fact, value)
        return bool(found)

    def _corrected(self, message: str) -> tuple[dict[Head, int], dict[Head, int]]:
        """New charges for the bill at hand. "No, the room was 6,000" is a price for one day again when
        the first one was, and "what if the bill was 12 lakh" is the new total."""
        money = self.session.money
        told = self._facts_told(message)
        charges, days = self._in_time(told), dict(told.days)
        stay = self._stay_days()
        for head in told.one_day & charges.keys():  # "what if the room was 4,000 a day?"
            charges[head] *= stay.get(head) or max(filter(None, stay.values()), default=1)
        if told.instead and not self.session.daily and len(charges) == 1:
            wrong, right = told.instead
            ((head, _),) = charges.items()
            head = next(
                (h for h in (head, *money.charges) if money.charges.get(h, 0) >= wrong), head
            )
            return {head: max(0, money.charges.get(head, 0) - wrong) + right}, days
        if self._told and told.total:  # a new whole bill. What we know of its parts stays.
            kept = {h: v for h, v in money.charges.items() if h in _PARTS and h not in charges}
            inside = sum(v for h, v in kept.items() if h is not Head.AMBULANCE)
            if inside < charges.get(Head.OTHER, 0):
                charges[Head.OTHER] -= inside
                charges |= kept
            self.session.money = replace(money, charges={})
            return charges, days
        if read.WHOLE_STAY.search(message):
            self.session.daily = False
        elif read.names_a_daily_price(message):
            self.session.daily = True
        elif self.session.daily and not days:
            for head, length in self._stay_days().items():
                if head in charges and length:
                    charges[head] *= length
        if not charges and (total := read.read_new_total(message)):
            rest = total - sum(v for head, v in money.charges.items() if head is not Head.OTHER)
            if rest <= 0:  # less than the charges we knew, so these no longer hold
                self.session.money = replace(money, charges={})
            charges = {Head.OTHER: rest if rest > 0 else total}
        return charges, days

    def _again(self, progress: Progress, remembered: list[str]) -> Turn:
        """The same case with the new facts."""
        policies = self.shelf.of(Nature.POLICY)
        if self.session.mode == "claim":
            turn = self._claim(policies, progress)
        else:
            turn = insurance.cover([d for d in policies if d.verified], self.session)
        turn.notes += remembered
        self.session.last = turn
        return turn

    # --- Claims -----------------------------------------------------------------------------------

    def _new_claim(self, message: str, treatment: str | None) -> None:
        session = self.session
        if (treatment and treatment != session.situation.treatment) or self._new_illness(message):
            session.new_case(treatment)
            session.money = replace(session.money, ward_days=None, icu_days=None)  # another stay
        told = self._facts_told(message)
        # What we know of the last hospital does not hold for the next one.
        session.money = replace(session.money, same_price=None, zone_copay=None)
        if session.room_told:
            session.money, session.room_told = replace(session.money, room_limit=None), False
        charges, days = self._in_time(told), told.days
        if not told.charges and told.total:
            charges = {Head.OTHER: told.total}
        if charges or told.charges or self.shelf.of(Nature.BILL):
            session.money = replace(session.money, charges={}, ward_days=None, icu_days=None)
        session.learn_bill(charges, days)
        session.daily = read.names_a_daily_price(message)
        open_ = {h for h in (Head.ROOM, Head.ICU) if h in charges and not days.get(h)}
        session.one_day = open_ & told.one_day if self._told else open_ if session.daily else set()
        for fact, value in told.figures.items():
            session.learn(fact, value)
        session.illness, session.named_in = told.illness, self._names(told.illness)
        self._learn_options(told)
        if "accident" in told.situation:
            session.learn("accident", told.situation["accident"])
        time = told.situation.get("days_covered") if self._told else read.read_time_covered(message)
        if time is not None:
            session.learn("days_covered", time)

    def _names(self, illness: str) -> Evidence | None:
        """The waiting list or exclusion that names an illness which our own list does not know."""
        words = [w for w in re.findall(r"[a-z]{5,}", illness.lower()) if w not in _VAGUE]
        if not words:
            return None
        for doc in self.shelf.of(Nature.POLICY):
            for clause in self.shelf.clauses(doc):
                text = clause.text.lower()
                if clause.kind in (Kind.WAITING, Kind.EXCLUSION) and all(w in text for w in words):
                    return _whole(clause)
        return None

    def _in_time(self, told: Told) -> dict[Head, int]:
        """The charges without tests and medicines that came too long before or after the stay."""
        charges = dict(told.charges)
        self._left_out.clear()
        policies = [doc for doc in self.shelf.of(Nature.POLICY) if doc.verified and doc.rules]
        if len(policies) != 1:
            return charges
        rules = policies[0].rules
        assert rules  # noqa: S101
        for amount, side, days in told.outside:
            term = rules.term("pre_days" if side == "before" else "post_days")
            if term.known and days > int(term.value["days"]) + 3:
                head = next((h for h, v in charges.items() if v == amount), Head.MEDICINES)
                charges[head] = charges.get(head, 0) - amount
                self._left_out.append(
                    f"I left out {format_rupees(amount)}. The policy pays costs {side} the stay only within"
                    f" {term.value['days']} days."
                )
        return {head: amount for head, amount in charges.items() if amount > 0}

    def _claim(self, policies: Sequence[Doc], progress: Progress) -> Turn:
        notes = []
        if not any(self.session.money.charges.values()):
            for doc in self.shelf.of(Nature.BILL):
                notes += self._read_bill(doc, progress)
        turn = insurance.claim(policies, self.session)
        if self._told and turn.estimates:
            turn.notes.append(_what_i_read(self.session))
        for text in self._left_out:
            turn.add("text", text)
        turn.notes = notes + turn.notes
        return turn

    def _read_bill(self, doc: Doc, progress: Progress) -> list[str]:
        if doc.id not in self._bills:
            progress.tell("stage", "bill")
            self._bills[doc.id] = read_bill(doc.document, self.model)
        bill = self._bills[doc.id]
        if not bill.lines:
            return [f"I could not read any charges in {doc.name}."]
        self.session.learn_bill(*bill.charges())
        note = (
            f"I read {len(bill.lines)} charges from {doc.name}, {format_rupees(bill.total)} in all."
        )
        if bill.printed_total and bill.printed_total != bill.total:
            note += (
                f" The bill itself says {format_rupees(bill.printed_total)}, so a line may be missing"
                " or misread. Tell me the right amount and I will use it."
            )
        return [note]

    # --- Questions --------------------------------------------------------------------------------

    def _ask(self, message: str, earlier: str, docs: Sequence[Doc], progress: Progress) -> Turn:
        """An unrelated earlier question spoils the answer. So it joins in only when this one seems
        to build on it, or when nothing was found without it. The person is told.
        """
        first = None
        if not earlier or not read.builds_on(message):
            first, shape = self._find(message, "", docs, progress)
            if shape is Shape.NOTHING and len(docs) < len(self.shelf.docs):
                first, shape = self._find(message, "", self.shelf.docs, progress)
            if not earlier or shape is not Shape.NOTHING:
                return first
        together, shape = self._find(message, earlier, docs, progress)
        if first and shape is Shape.NOTHING:
            return first
        together.notes.append(f"I read this together with your earlier question: “{earlier}”")
        return together

    def _find(
        self, message: str, earlier: str, docs: Sequence[Doc], progress: Progress
    ) -> tuple[Turn, Shape]:
        assert self.model  # noqa: S101
        found = self._search(message, earlier, docs, progress)
        subject = message if find_treatment(message) else earlier  # "What is the limit for it?"
        insured = self._sum_insured(message)
        person = Person()
        # In a policy that nobody has checked, our remarks made the model bolder and not more right.
        insurance = [doc for doc in docs if doc.nature is Nature.POLICY]
        if insurance and all(doc.verified for doc in insurance):
            person = read_person(
                message, (c for doc in insurance for c in self.shelf.clauses(doc)), insured
            )
        # "The sum insured is 5 lakh" leads the model astray in a question about a rental contract.
        facts = self.session.known_facts() if insurance else []
        result = answer(
            self.model, message, found.clauses, facts,
            self._facts(docs, subject, insured), earlier, progress, insured, self.shelf.names, person,
        )  # fmt: skip
        no_policy = all(doc.nature is not Nature.POLICY for doc in docs)
        if (
            result.tried_a_sum
            and no_policy
            and (turn := self._compute(message, docs, earlier, progress))
        ):
            return turn, Shape.WRITTEN  # it was a calculation after all, and code does those
        turn = Turn(result.parts(), working=list(result.sums))
        if names := result.optional:
            it = "it" if len(names) == 1 else "them"
            turn.notes.append(f"Only if your policy schedule lists {it}: {'; '.join(names)}.")
        if result.shape is Shape.NOTHING:
            turn.parts += [
                Part("quote", _opening(h.clause.text), (_whole(h.clause),)) for h in found.hits[:2]
            ]
            turn.notes.append("These are the closest passages. They may not answer your question.")
        elif result.in_words:
            self._warn(turn)
        treatment = find_treatment(message)
        if treatment and any(doc.verified for doc in docs):
            turn.suggestions.append(f"Is {treatments()[treatment].words[0]} covered?")
        return turn, result.shape

    def _search(
        self,
        message: str,
        earlier: str,
        docs: Sequence[Doc],
        progress: Progress,
        budget: int | None = None,
    ) -> Found:
        only = {doc.id for doc in docs} if len(docs) < len(self.docs) else set()
        # A checked policy is searched well without this, and a short document is shown whole.
        insurance = any(doc.nature is Nature.POLICY for doc in docs)
        long = sum(len(doc.document.text) for doc in docs) > BUDGET
        help_search = long and not any(doc.verified for doc in docs)
        terms, first = "", None
        if self.model and help_search:
            # The search itself takes 0.01 s and naming the terms 0.4 s. So the page has something now.
            hits = self.shelf.index.search(message, 3, earlier, only)
            first = [_whole(hit.clause) for hit in hits]
            progress.tell("looking", first)
            terms = formal_terms(self.model, message, insurance, progress)
        found = evidence_for(self.shelf.index, message, earlier, only, budget or BUDGET, terms)
        progress.note(
            "searched", earlier=earlier, packed=[c.id for c in found.clauses],
            hits=[(h.clause.id, round(h.score, 3), h.reason) for h in found.hits],
        )  # fmt: skip
        places = [_whole(hit.clause) for hit in found.hits[:3]]
        if places != first:
            progress.tell("looking", places)
        return found

    def _waiting(self, message: str, earlier: str, policies: Sequence[Doc]) -> Turn | None:
        """How long a treatment waits stands in a list, so code answers without the model."""
        treatment = find_treatment(message if read.names_subject(message) else earlier)
        if not treatment:
            return None
        turn = Turn()
        if _ACCIDENT.search(message) and not all(doc.verified for doc in policies):
            return None  # most waiting periods do not apply then, and the list does not say so
        for doc in policies:
            assert doc.rules  # noqa: S101
            found = waiting_answer(doc.rules, treatments()[treatment], read.had_before(message))
            if not found:
                return None  # a half of the answer would look like the whole
            if len(policies) > 1:
                turn.add("heading", doc.name)
            turn.add("text", *found)
        if not turn.parts:
            return None
        self._warn(turn)
        if any(doc.verified for doc in policies):
            turn.suggestions.append(f"Is {treatments()[treatment].words[0]} covered?")
        return turn

    def _facts(self, docs: Sequence[Doc], subject: str, insured: int | None) -> list[Fact]:
        return [
            fact for doc in docs if doc.rules for fact in checked_facts(doc.rules, subject, insured)
        ]

    def _sum_insured(self, message: str) -> int | None:
        """None when the person has not named it."""
        return read.read_sum_insured(message) or self.session.money.sum_insured

    # --- Longer texts and sums --------------------------------------------------------------------

    def _write(
        self, message: str, meaning: Meaning, docs: Sequence[Doc], earlier: str, progress: Progress
    ) -> Turn:
        assert self.model  # noqa: S101
        turn = Turn()
        show = _shower(turn, progress)
        insured = self._sum_insured(message)
        clauses: list[Clause] = []
        facts: list[Fact] = []
        if meaning.again and (last := self.session.last):
            if last.estimates and not meaning.form and re.search(r"\bshort|\bbrief", message, re.I):
                turn.parts = [p for p in last.parts if p.kind == "text"][:1]  # the two amounts
                turn.notes, turn.caution = list(last.notes), last.caution
                return turn
            written = rewrite(self.model, message, last.parts, show, meaning.form, progress)
            turn.parts = list(written.parts)  # a second try may have replaced what was shown
            return self._finish(turn, written, clauses)
        if meaning.form == "summary" and not _subject(message, docs):
            return self._summarise(message, docs, progress)
        if _subject(message, docs):
            earlier = earlier if read.builds_on(message) else ""
            clauses = list(self._search(message, earlier, docs, progress, WRITE_BUDGET).clauses)
            facts = self._facts(docs, message, insured)
        else:
            for doc in docs:
                own, proven = self._overall(doc, WRITE_BUDGET // len(docs), insured)
                clauses += own
                facts += proven
        written = write(
            self.model, message, clauses, show, self.session.known_facts(), facts,
            self.shelf.names, meaning.form, progress, insured,
        )  # fmt: skip
        return self._finish(turn, written, clauses)

    def _summarise(self, message: str, docs: Sequence[Doc], progress: Progress) -> Turn:
        """Each document on its own. A long one goes section by section, so nothing is skipped."""
        assert self.model  # noqa: S101
        turn, written = Turn(), Written()
        show = _shower(turn, progress)
        for doc in docs:
            if len(docs) > 1:
                show(Part("heading", doc.name))
            whole = self.shelf.clauses(doc)
            size = sum(len(c.text) for c in whole)
            if doc.nature is Nature.POLICY or size <= WRITE_BUDGET:
                clauses, facts = self._overall(doc, WRITE_BUDGET, self.session.money.sum_insured)
                groups, form = [clauses], "summary"
            else:
                facts, form = [], "part"
                groups = _groups(_shortened(whole, LONGEST_READ), WRITE_BUDGET)
                if size > LONGEST_READ:
                    turn.notes.append(f"{doc.name} is long, so I read the start of every section.")
            for number, group in enumerate(groups, start=1):
                if len(groups) > 1:
                    progress.tell("stage", f"part {number} of {len(groups)}")
                done = write(self.model, message, group, show, (), facts, None, form, progress)
                written.left_out += done.left_out
        return self._finish(turn, written, self.shelf.clauses(docs[0]))

    def _overall(
        self, doc: Doc, budget: int, insured: int | None
    ) -> tuple[list[Clause], list[Fact]]:
        """What stands for the whole document when no subject is named."""
        whole = self.shelf.clauses(doc)
        if sum(len(c.text) + len(c.heading) + 20 for c in whole) <= budget:
            return whole, []
        if doc.nature is not Nature.POLICY:
            return _shortened(whole, budget), []
        if facts := self._facts([doc], "", insured):
            return [], facts
        best: dict[int, Clause] = {}
        for topic in TOPICS:
            for hit in self.shelf.index.search(topic, 1, "", {doc.id}):
                best[hit.clause.id] = hit.clause
        return _shortened([best[i] for i in sorted(best)], budget), []

    def _compare(self, message: str, docs: Sequence[Doc], progress: Progress) -> Turn:
        assert self.model  # noqa: S101
        docs = docs[:4]
        turn = Turn()
        share = WRITE_BUDGET // len(docs)
        insured = self._sum_insured(message)
        columns: list[tuple[str, list[Clause], list[Fact]]] = []
        for doc in docs:
            clauses, facts = self._overall(doc, share, insured)
            if _subject(message, docs):
                clauses = evidence_for(self.shelf.index, message, "", {doc.id}, share).clauses
                facts = self._facts([doc], message, insured)
            columns.append((doc.name, clauses, facts))
        show = _shower(turn, progress)
        written = compare(
            self.model, message, columns, show, self.session.known_facts(), progress, insured
        )
        return self._finish(turn, written, columns[0][1])

    def _compute(
        self, message: str, docs: Sequence[Doc], earlier: str, progress: Progress
    ) -> Turn | None:
        assert self.model  # noqa: S101
        if read.names_subject(message) and not self._about_a_sum(message):
            earlier = ""
        found = self._search(message, earlier, docs, progress, WRITE_BUDGET)
        insured = self._sum_insured(message)
        question = f"{message}\n(Their question before was: {earlier})" if earlier else message
        if self._about_a_sum(message) and self.session.last:
            question += f"\n(You calculated: {'; '.join(self.session.last.working)})"
        result = work_out(
            self.model, question, found.clauses, self.session.known_facts(),
            self._facts(docs, message, insured), self.shelf.names, progress, insured,
        )  # fmt: skip
        if not result:
            return None
        turn = Turn(result.parts, working=result.working)
        self._warn(turn)
        return turn

    def _finish(self, turn: Turn, written: Written, clauses: Sequence[Clause]) -> Turn:
        if not turn.parts and not clauses:
            turn.add("text", "I could not put that into other words without changing its meaning.")
        elif not any(p.sources or p.cells for p in turn.parts) and clauses:
            turn.parts = [
                Part("text", "I could not write this safely. These are the passages about it:")
            ]
            turn.parts += [Part("quote", c.text, (_whole(c),)) for c in clauses[:3]]
        elif written.left_out:
            some = "one line" if written.left_out == 1 else f"{written.left_out} lines"
            turn.notes.append(f"I left out {some} that the documents did not clearly support.")
        self._warn(turn)
        return turn

    def _warn(self, turn: Turn) -> None:
        """Say how often we are wrong, when a reply rests on a policy without checked rules."""
        used = {
            e.document for p in turn.parts for e in (*p.sources, *(e for c in p.cells for e in c))
        }
        if any(d.nature is Nature.POLICY and not d.verified and d.id in used for d in self.docs):
            turn.caution = UNCHECKED

    def _only_quotes(self, message: str, earlier: str, why: str) -> Turn:
        found = evidence_for(self.shelf.index, message, earlier if read.builds_on(message) else "")
        turn = _text(f"{why} These passages fit best:")
        turn.parts += [Part("quote", h.clause.text, (_whole(h.clause),)) for h in found.hits[:3]]
        return turn


HELLO = (
    "Hello. Ask me anything about your documents. I can also summarise them, compare them, work out"
    " figures from them, or write a letter with their facts."
)
_MINE = re.compile(
    r"^(?!.*\b(?:if|would|suppose)\b).*\b(?:my|our|i have|we have|myself|i (?:pay|bear))\b",
    re.I | re.S,
)


_WISHES = re.compile(  # a wish for the form of a text, which only the model can follow
    r"\b(?:short|brief|simple|\d+|two|three|five|one|line|lines|sentences?|words|for my|hindi)\b",
    re.I,
)


_NOT_COVERED = re.compile(  # the whole list, and not "what is not covered for maternity?"
    r"^\W*(?:and |so |but )?(?:"
    r"what(?:'s| is| are)?(?: all)?(?: the)?(?: things| treatments)?(?: is| are)?"
    r" (?:not covered|excluded|exclusions)"
    r"|what (?:isn'?t|aren'?t) covered"
    r"|what (?:does (?:it|this|my policy|the policy|this policy) not|doesn'?t (?:it|this|my policy"
    r"|the policy|this policy)) cover"
    r"|(?:list|show|tell)(?: me)?(?: all)?(?: the)? exclusions)"
    r"(?: (?:in|by|under|from|of|with) (?:it|this|my|the)(?: \w+){0,2})?\W*$",
    re.I,
)
_MY_SHARE = re.compile(
    r"\bwhat (?:will|do|would|must|should) i (?:have to |need to )?pay (?:myself|for myself|on my own"
    r"|out of (?:my own )?pocket|from my (?:own )?pocket)\b",
    re.I,
)


def _from_bill(doc: Doc, message: str) -> Turn | None:
    """The biggest charges, or the sum of some of them. Code reads these from the lines."""
    turn = Turn()
    if lines := biggest(doc.document, message):
        kind = "bullet" if len(lines) > 1 else "text"
        for line in lines:
            text = f"{label(line)}: {format_rupees(line.amount)}"
            turn.add(kind, text, _place_of(doc, line))
        return turn
    if lines := added_up(doc.document, message):
        total = format_rupees(sum(line.amount for line in lines))
        places = [place for line in lines for place in _place_of(doc, line)]
        turn.add("text", f"Together they come to {total}.", places)
        items = " + ".join(f"{label(line)} {format_rupees(line.amount)}" for line in lines)
        turn.working = [f"{items} = {total}"]
        return turn
    return None


def _place_of(doc: Doc, line: BillLine) -> list[Evidence]:
    words = re.split(r"\s*\|\s*|\s{2,}", line.text)[0]
    found = locate(doc.document, line.text) or locate(doc.document, words)
    return [found] if found else []


def _text(text: str) -> Turn:
    return Turn([Part("text", text)])


def _opening(text: str, most: int = 180) -> str:
    """The first words of a passage. Its mark opens the rest."""
    flat = " ".join(text.split())
    return flat if len(flat) <= most else f"{flat[:most].rsplit(' ', 1)[0]} …"


def _whole(clause: Clause) -> Evidence:
    return Evidence(clause.text, clause.start, clause.end, clause.page, document=clause.document)


def _shower(turn: Turn, progress: Progress) -> Callable[[Part], None]:
    def show(part: Part) -> None:
        turn.parts.append(part)
        progress.tell("part", part)

    return show


_ASKING = frozenset(
    [
        "summary",
        "summarise",
        "summarize",
        "summarised",
        "overview",
        "key",
        "main",
        "important",
        "points",
        "terms",
        "facts",
        "things",
        "compare",
        "comparison",
        "difference",
        "differences",
        "differ",
        "different",
        "both",
        "better",
        "best",
        "versus",
        "side",
        "document",
        "documents",
        "file",
        "files",
        "paper",
        "papers",
        "policy",
        "policies",
        "agreement",
        "contract",
        "letter",
        "bill",
        "table",
        "list",
        "bullets",
        "bullet",
        "write",
        "make",
        "create",
        "show",
        "please",
        "tell",
        "know",
        "watch",
        "look",
        "out",
        "careful",
        "worry",
        "risks",
        "risk",
        "red",
        "flags",
        "flag",
        "catch",
        "downsides",
        "pros",
        "cons",
        "should",
        "must",
        "need",
        "short",
        "brief",
        "nutshell",
        "sentences",
        "lines",
        "line",
        "me",
        "it",
        "these",
        "those",
        "two",
        "three",
        "all",
        "everything",
        "about",
        "sign",
        "signing",
        "before",
        "anything",
        "whole",
        "each",
        "plan",
        "plans",
        "offer",
        "which",
    ]
)


def _subject(message: str, docs: Sequence[Doc]) -> bool:
    """Whether the request names what it is about, and not only the documents."""
    words = set(re.findall(r"[a-z]{3,}", message.lower())) - _ASKING
    for doc in docs:
        words -= set(re.findall(r"[a-z]{3,}", doc.name.lower()))
    return read.names_subject(" ".join(words)) if words else False


def _shortened(clauses: Sequence[Clause], budget: int) -> list[Clause]:
    """Every clause with the same share of its opening sentences, so that no section is lost."""
    size = sum(len(c.text) + len(c.heading) + 20 for c in clauses)
    if size <= budget:
        return list(clauses)
    out = []
    for clause in clauses:
        most = max(160, len(clause.text) * budget // size)
        end = clause.text.rfind(". ", 0, most) + 1 or clause.text.rfind("\n", 0, most)
        if len(clause.text) <= most or end <= 0:
            end = min(len(clause.text), most)
        out.append(replace(clause, text=clause.text[:end], end=clause.start + end))
    return out


def _groups(clauses: Sequence[Clause], budget: int) -> list[list[Clause]]:
    groups: list[list[Clause]] = [[]]
    size = 0
    for clause in clauses:
        cost = len(clause.text) + len(clause.heading) + 20
        if groups[-1] and size + cost > budget:
            groups.append([])
            size = 0
        groups[-1].append(clause)
        size += cost
    return groups


def starters(docs: Sequence[Doc]) -> list[str]:
    """First messages that fit the documents, for somebody who does not know where to begin."""
    kinds = [doc.nature for doc in docs]
    others = [d for d in docs if d.nature is Nature.OTHER]
    out = []
    if Nature.POLICY in kinds and Nature.BILL in kinds:
        out.append("How much of this bill will my policy pay?")
    if kinds.count(Nature.POLICY) > 1 or len(others) > 1:
        out.append("Compare them side by side")
    if Nature.POLICY in kinds:
        out += ["What will I have to pay myself?", "Is cataract surgery covered?"]
    elif Nature.BILL in kinds:
        out.append("What are the three biggest charges?")
        if any(re.search(r"medicine|pharmacy", d.document.text, re.I) for d in docs):
            out.append("Add up the medicines and tests")
    if others or Nature.POLICY in kinds:
        out += ["Summarise it", "What should I watch out for?"]
    return list(dict.fromkeys(out))[:4]


_FACT_WORDS = {
    "deductible": r"deductible",
    "copay": r"co-?\s?pay",
    "room_limit": r"\broom",
    "sum_insured": r"sum insured|\bsi\b|cover",
}


def _names_another(asked: str, message: str) -> bool:
    """Whether the message names another fact than the one we asked for."""
    if asked not in _FACT_WORDS or re.search(_FACT_WORDS[asked], message, re.I):
        return False
    return any(
        re.search(words, message, re.I) for fact, words in _FACT_WORDS.items() if fact != asked
    )


def _what_i_read(session: Session) -> str:
    """The figures behind a claim, so that a misread one is seen."""
    money, names = session.money, {Head.OTHER: "the rest of the bill", Head.ICU: "ICU"}
    said = [
        f"{names.get(head, head.value.replace('_', '-'))} {format_rupees(amount)}"
        for head, amount in money.charges.items()
        if amount
    ]
    if money.sum_insured:
        said.append(f"cover {format_rupees(money.sum_insured)}")
    if money.cover_used:
        said.append(f"used earlier this year {format_rupees(money.cover_used)}")
    if isinstance(money.deductible, int) and money.deductible:
        said.append(f"deductible {format_rupees(money.deductible)}")
    if session.situation.days_covered:
        said.append(f"policy held for about {round(session.situation.days_covered / 30.44)} months")
    return f"I read this from your message: {', '.join(said)}. Tell me if something is wrong."
