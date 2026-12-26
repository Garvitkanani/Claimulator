"""Answer a policy question, and keep only what the policy's own words support.

The model never copies policy text. Every sentence it sees has a number, and it points to the
numbers it used. The shown words therefore always come from the document itself.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import pairwise

from claimulator.dates import in_other_units
from claimulator.knowledge.clauses import Clause, Kind, cells_of, names_columns
from claimulator.knowledge.terms import Evidence
from claimulator.progress import Progress
from claimulator.reasoning import prompts
from claimulator.reasoning.personal import (
    Person,
    in_band,
    named_column,
    own_column,
    remark,
    settles_no,
)
from claimulator.reasoning.runtime import LocalModel
from claimulator.reasoning.sums import (
    bonus_steps,
    days_left,
    more_than_the_bill,
    too_high,
    worked_out,
    years_as_months,
)

NOT_FOUND = "I could not find an answer to this in your documents."
WORDS_ONLY = "I could not put this into words of my own safely. This is what the document says:"
LONGEST = 700  # characters in one piece
_LIMITS_COVER = {Kind.EXCLUSION, Kind.WAITING}


@dataclass(frozen=True, slots=True)
class Proof:
    clause: Clause
    quote: str  # words of the policy
    start: int  # position in the document
    end: int
    fact: str = ""  # a checked fact that these words prove
    view: str = ""  # a table row with the title of its column beside each cell, for the model
    title: "Proof | None" = None  # the title row of that table

    @property
    def evidence(self) -> Evidence:
        """For the person: the words, their page, and what a sentence alone does not show."""
        kind = {Kind.EXCLUSION: "Not paid", Kind.WAITING: "Waiting period"}.get(self.clause.kind)
        only = "Only if your policy schedule lists it" if self.clause.optional else None
        marks = tuple(mark for mark in (kind, only) if mark)
        return Evidence(
            self.quote, self.start, self.end, self.clause.page, marks, self.clause.document
        )


@dataclass(frozen=True, slots=True)
class Part:
    """One piece of a reply as the page shows it, with the places that prove it."""

    kind: str  # "text", "run" (goes on in the same paragraph), "bullet", "heading", "columns", "row", "quote", and those of insurance.py
    text: str  # the cells of a row are separated by " | "
    sources: tuple[Evidence, ...] = ()
    cells: tuple[tuple[Evidence, ...], ...] = ()  # sources for each cell after the first


class Shape(StrEnum):
    WRITTEN = "written"  # words of the model that passed every check
    QUOTES = "quotes"  # only the policy's words, because the text was refused
    NOTHING = "nothing"  # no clause deals with the question


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    proof: tuple[Proof, ...]
    shape: Shape = Shape.WRITTEN
    refused: str = ""  # why the written text was taken out
    sums: tuple[str, ...] = ()  # how code reached an amount that the policy does not state

    @property
    def in_words(self) -> bool:
        return self.shape is Shape.WRITTEN

    @property
    def tried_a_sum(self) -> bool:
        """The text was refused only because it named a figure that no sentence states."""
        return self.shape is Shape.QUOTES and self.refused.startswith(_NO_PROOF)

    @property
    def optional(self) -> tuple[str, ...]:
        """Names of optional benefits behind this answer. Code says so, because models forget it."""
        return tuple(dict.fromkeys(p.clause.optional_name for p in self.proof if p.clause.optional))

    def parts(self) -> list[Part]:
        """The text with each place beside the sentence that it proves."""
        if self.shape is Shape.QUOTES:
            quotes = [Part("quote", p.quote, (p.evidence,)) for p in self.proof[:3]]
            return [Part("text", self.text), *quotes]
        said = [s for s in _SENTENCE.split(self.text) if s] or [self.text]
        proves: list[list[Evidence]] = [[] for _ in said]
        for proof in self.proof:
            words = set(re.findall(r"[a-z]{4,}|\d+", _with_heading(proof).lower()))
            shared = [len(words & set(re.findall(r"[a-z]{4,}|\d+", s.lower()))) for s in said]
            proves[shared.index(max(shared))].append(proof.evidence)
        kinds = ["text"] + ["run"] * len(said)  # sentences of one paragraph
        return [Part(k, s, tuple(e)) for k, s, e in zip(kinds, said, proves, strict=False)]


_SENTENCE = re.compile(r"(?<=[a-z0-9)%][.!?])\s+(?=[A-Z₹])")


def _nothing(why: str = "") -> Answer:
    return Answer(NOT_FOUND, (), Shape.NOTHING, why)


def _quotes(proof: Sequence[Proof], why: str) -> Answer:
    return Answer(WORDS_ONLY, tuple(proof), Shape.QUOTES, why)


# A new sentence, or a new line that starts a list item or a table row. A line that is only the end
# of a sentence, such as "days.", is no list item: a marker is one letter or a Roman number.
_ITEM = r"\(?(?:[a-z]|[ivx]{2,4})[.)]\s"
_BREAK = re.compile(
    r"(?<=[a-z0-9)\"”’][.;:])(?<!\bMr\.)(?<!\bMrs\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bNo\.)(?<!\bRs\.)"
    rf"\s+(?=[A-Z(“\"]|{_ITEM}|\d+[.)]\s)"
    rf"|\n(?=\s*(?:[•▪*-]|{_ITEM}|\(?\d+[.)]|[^\n]* \| ))"
)


NOBODY = Person()


def sentences(clause: Clause, person: Person = NOBODY) -> list[Proof]:
    """The clause in pieces small enough to point at. Together they hold the whole clause, except for
    the table rows of another sum insured than the person has."""
    cuts = [0, *(m.end() for m in _BREAK.finditer(clause.text)), len(clause.text)]
    for start, end in pairwise(list(cuts)):
        if end - start > LONGEST:  # a list without marks or full stops
            lines = [m.end() for m in re.finditer(r"\n", clause.text[start:end])]
            cuts += [start + line for line in lines]
    cuts = sorted(set(cuts))
    pieces: list[tuple[int, int]] = []
    for start, end in pairwise(cuts):
        if pieces and pieces[-1][1] - pieces[-1][0] < 25:  # "a." alone says nothing
            pieces[-1] = (pieces[-1][0], end)
        elif end > start:
            pieces.append((start, end))
    out = []
    for start, end in pieces:
        quote = clause.text[start:end].strip()
        first = clause.start + start + clause.text[start:end].find(quote)
        out.append(Proof(clause, quote, first, first + len(quote)))
    return _with_titles(out, person)


_COUNTER = re.compile(r"^s[rli]?\.? ?no\.?$", re.IGNORECASE)


def _with_titles(pieces: list[Proof], person: Person) -> list[Proof]:
    """Beside each cell of a table, the title of its column, and above it the line that opens the
    table. "1. | Cataract | Gall stones" alone does not say which of the two waits 12 months.

    Where the table has a column for each plan or sum insured, only the person's own column is shown.
    """
    out: list[Proof] = []
    title: Proof | None = None
    opening = ""
    # A table that began in an earlier clause brings its titles along.
    columns = list(pieces[0].clause.columns) if pieces else []
    own = _own(columns, person) if columns else None
    for before, piece in zip([None, *pieces], pieces, strict=False):
        rows = [cells_of(line) for line in piece.quote.split("\n") if " |" in line]
        if not rows:
            if len(piece.quote) > 300:  # a line that lost its cells does not end the table
                title, columns, own = None, [], None
        elif not columns or (
            names_columns(rows[0])
            and (len(rows[0]) != len(columns) or not re.search(r"\d", " ".join(rows[0])))
        ):
            title, columns = (piece, rows[0]) if names_columns(rows[0]) else (None, [])
            own = _own(columns, person)
            above = piece.quote.split(" |")[0].rpartition("\n")[0] or (
                before.quote if before else ""
            )
            above = " ".join(above.split())
            opening = above if above.endswith(":") and len(above) <= 160 else ""
        elif all(len(row) == len(columns) for row in rows):
            for row in rows:
                own = own or _own(row, person)
            if columns and person.sum_insured and _BY_COVER.search(columns[0]):
                held = [in_band(row[0], person.sum_insured, columns[0]) for row in rows]
                if not any(held) and False in held:
                    continue  # the limit for another sum insured
                rows = [row for row, mine in zip(rows, held, strict=True) if mine is not False]
            said = [
                "; ".join(
                    f"{t.rstrip(':')}: {c}"
                    for n, (t, c) in enumerate(zip(columns, row, strict=True))
                    if c
                    and t
                    and not _COUNTER.match(t)
                    and (not own or n == own[0] or n not in own[1])
                )
                for row in rows
            ]
            rest = [line for line in piece.quote.split("\n") if " |" not in line]
            view = " / ".join(filter(None, said))
            out.append(replace(piece, view=" ".join([opening, view, *rest]).strip(), title=title))
            continue
        out.append(piece)
    return out


_BY_COVER = re.compile(r"\bsum\s+insured\b|\bSI\b", re.IGNORECASE)


def _own(cells: list[str], person: Person) -> tuple[int, set[int]] | None:
    """The person's own column, by the plan in the question or by the sum insured."""
    named = named_column(cells, person.question) or named_column(cells, person.plan)
    return named or (own_column(cells, person.sum_insured) if person.sum_insured else None)


Fact = tuple[str, Evidence]


def numbered(
    clauses: Iterable[Clause],
    facts: Sequence[Fact] = (),
    names: Mapping[str, str] | None = None,
    first: int = 1,
    person: Person = NOBODY,
) -> tuple[str, list[Proof]]:
    """What the model sees, and what each number stands for. Checked facts come first. `names` are
    the names of the documents, given when there is more than one. Counting starts at `first`."""
    marks = {Kind.EXCLUSION: " [NOT PAID]", Kind.WAITING: " [WAITING PERIOD]"}
    lines: list[str] = []
    pieces: list[Proof] = []
    if facts:
        lines.append("## CHECKED FACTS about this policy")
    for text, evidence in facts:
        source = Clause(
            -1, "", "", (), "", Kind.BENEFIT, evidence.start, evidence.end, evidence.page, "",
            document=evidence.document,
        )  # fmt: skip
        pieces.append(Proof(source, evidence.quote, evidence.start, evidence.end, text))
        of = f"{tame(names[evidence.document])}: " if names else ""
        lines.append(f"{len(pieces) + first - 1}: {of}{text}")
    for clause in clauses:
        of = f"{tame(names[clause.document])} › " if names else ""
        optional = " [OPTIONAL: ONLY IF THE SCHEDULE LISTS IT]" if clause.optional else ""
        lines.append(
            f"\n## {of}{tame(clause.heading)}{marks.get(clause.kind, '')}{optional}{remark(clause, clause.heading, person)}"
        )
        if clause.lead:
            lines.append(f"(Under: {tame(clause.lead)})")
        for piece in sentences(clause, person):
            pieces.append(piece)
            shown = piece.view or piece.quote
            lines.append(f"{len(pieces) + first - 1}: {tame(shown)}{remark(clause, shown, person)}")
    return "\n".join(lines).strip(), pieces


# What only we may write: a heading, a numbered line, our marks in brackets, and the tags and titles
# that part the documents from the rest of the request.
_BREAKS = re.compile(r"[\r\v\f\x85\u2028\u2029]+")
_HIDDEN = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
_OURS = re.compile(
    r"\n\s*(?=#|\d+: )|checked\s*facts|what\s+the\s+person\s+told\s+us", re.IGNORECASE
)


def tame(text: str) -> str:
    """A document cannot pass its own words off as our headings, numbers, marks or checked facts."""
    text = _BREAKS.sub("\n", _HIDDEN.sub("", text)).translate({0xFF3B: "[", 0xFF3D: "]"})
    text = re.sub(
        r"\[(?!(?:blank|merged|as above)\])", "(", text
    )  # these three the table reader writes
    text = re.sub(r"<(?=[/|a-z])", "‹", text, flags=re.IGNORECASE)
    return _OURS.sub(" ", f"\n{text}")[1:]


def answer(
    model: LocalModel,
    question: str,
    clauses: Sequence[Clause],
    known: Sequence[str] = (),
    facts: Sequence[Fact] = (),
    earlier: str = "",
    progress: Progress | None = None,
    sum_insured: int | None = None,
    names: Mapping[str, str] | None = None,
    person: Person = NOBODY,
) -> Answer:
    """`earlier` is the question before this one, which this one may build on. The model reads it.
    The checks use it only to see that cover was asked about: a number that stands only there proves
    nothing."""
    if not clauses:
        return _nothing()
    progress = progress or Progress()
    text, pieces = numbered(clauses, facts, names, person=person)
    known = [*known, *person.known]
    insurance = any(p.clause.kind is not Kind.PLAIN for p in pieces)
    asked = question
    if earlier:
        asked += f"\n(Their question before was: {earlier} Use it only if this one builds on it.)"
    if same := in_other_units(question):
        asked += f"\n({'; '.join(same)})"
    request = prompts.answer_request(asked, text, list(known))

    def once(request: str) -> Answer:
        prompt = prompts.ANSWER if insurance else prompts.ANSWER_PLAIN
        reply = _ask(model, prompt, request, pieces, progress)
        result = _read(reply, question, pieces, known, earlier, sum_insured)
        progress.note("checked", shape=result.shape, refused=result.refused)
        cited = [(p.clause, p.view or p.quote) for p in result.proof if not p.fact]
        if facts and _PLAIN_NO.match(result.text) and settles_no(cited, person):
            # In a checked policy code found the same "no", and the second look sometimes doubts it.
            return result
        return review(model, asked, result, progress)

    result = once(request)
    if result.shape is not Shape.QUOTES:
        return result
    progress.tell("stage", "again")
    second = once(f"{request}\n\n{prompts.TRY_AGAIN.format(problem=result.refused)}")
    return second if second.shape is Shape.WRITTEN else result


def formal_terms(model: LocalModel, question: str, insurance: bool, progress: Progress) -> str:
    """What the document probably calls the thing in question: "filled again" is a reinstatement. It
    only helps the search, so a poor guess can do little harm."""
    prompt = prompts.TERMS if insurance else prompts.TERMS_PLAIN
    reply = model.ask(prompt, question, None, 28, slot=1, progress=progress)
    progress.note("terms", reply=reply.text, seconds=round(reply.seconds, 2))
    return reply.text


def _ask(
    model: LocalModel, prompt: str, request: str, pieces: Sequence[Proof], progress: Progress
) -> str:
    """The model's reply. The sentences it picked are shown as soon as their list is complete."""
    shown = False

    def on_text(so_far: str) -> None:
        nonlocal shown
        if not shown and (picked := _PICKED.search(so_far)):
            shown = True
            numbers = [int(n) for n in re.findall(r"\d+", picked[1])]
            progress.tell("picked", [p.evidence for p in _proof(numbers, pieces)])
            progress.tell("stage", "writing")

    progress.tell("stage", "reading")
    schema = prompts.answer_schema(len(pieces))
    reply = model.ask(prompt, request, schema, progress=progress, on_text=on_text)
    progress.note(
        "asked", reply=reply.text, finished=reply.finished, seconds=round(reply.seconds, 2),
        prompt_tokens=reply.prompt_tokens, reused_tokens=reply.reused_tokens,
    )  # fmt: skip
    return reply.text


_PICKED = re.compile(r'"evidence"\s*:\s*\[([\d,\s]*)\]')


def _proof(numbers: Sequence[int], pieces: Sequence[Proof]) -> list[Proof]:
    return [pieces[n - 1] for n in dict.fromkeys(numbers) if 1 <= n <= len(pieces)]


def review(
    model: LocalModel,
    question: str,
    result: Answer,
    progress: Progress | None = None,
    tell: bool = True,
) -> Answer:
    """A second look with only the clauses in view that the answer points to.

    With thousands of words in view the model sometimes reads a clause backwards. This stops about
    half of those answers and lets others pass. See docs/architecture.md for the counts.
    """
    if result.shape is not Shape.WRITTEN:
        return result
    progress = progress or Progress()
    if tell:
        progress.tell("stage", "checking")
    # The whole clause, not only the picked sentences: the one beside them often holds the rest.
    plain = all(p.clause.kind is Kind.PLAIN for p in result.proof)
    around = "\n".join(
        dict.fromkeys(tame(p.clause.text) if plain else _around(p) for p in result.proof)
    )
    lines = "\n".join([around[:5000], *result.sums])
    request = f"Sentences:\n{lines}\n\nQuestion: {question}\nAnswer: {result.text}"
    reply = model.ask(
        prompts.REVIEW_PLAIN if plain else prompts.REVIEW,
        request,
        prompts.review_schema(),
        120,
        slot=1,
        progress=progress,
    )
    progress.note("reviewed", reply=reply.text, seconds=round(reply.seconds, 2))
    try:
        view = json.loads(reply.text)
        if view["correct"] == "yes":
            return result
        problem = f"The sentences say: {view['meaning']}"
    except (json.JSONDecodeError, KeyError):  # an answer nobody could check is not shown
        problem = "The check could not be read."
    return _quotes(result.proof, problem)


def _around(proof: Proof) -> str:
    """The clause of a picked sentence, or as much of a long one as stands around it."""
    if proof.fact:
        return proof.fact
    clause = proof.clause
    start = max(0, min(proof.start - clause.start - 600, len(clause.text) - 1800))
    mark = " [NOT PAID]" if clause.kind is Kind.EXCLUSION else ""
    return f"## {tame(clause.heading)}{mark}\n{tame(clause.lead)}\n{tame(clause.text[start : start + 1800])}"


def _read(
    text: str,
    question: str,
    pieces: Sequence[Proof],
    known: Sequence[str],
    earlier: str = "",
    sum_insured: int | None = None,
) -> Answer:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return _nothing("The reply could not be read.")
    return check(data["evidence"], data["answer"], question, pieces, known, earlier, sum_insured)


# "Hernia is not covered after 24 months" turns the rule upside down.
_BACKWARDS = re.compile(
    r"\bnot (?:be )?(?:covered|paid|payable) after (?:the )?(?:first )?(?:\d+|one|two|three|four)\b",
    re.IGNORECASE,
)


def check(
    picked: Sequence[int],
    text: str,
    question: str,
    pieces: Sequence[Proof],
    known: Sequence[str] = (),
    earlier: str = "",
    sum_insured: int | None = None,
) -> Answer:
    """Keep the answer only if the sentences it points to support it."""
    text = text.strip()
    proof = _proof(picked, pieces)
    text = _NUMBERED.sub(  # our own sentence numbers mean nothing to a person
        lambda m: "The policy" if m[0][0].isupper() else "the policy", text
    )
    if not proof or not text:
        return _nothing()
    said = numbers_in(text)
    in_units = in_other_units(question)
    same = [line for line in in_units if line.split()[0] in said]
    stated = " ".join([question, *known, *same])
    missing = numbers_in(text) - numbers_in(" ".join([stated, *map(_with_heading, proof)]))
    if missing:
        # The number may stand in the next sentence of a clause that was already pointed to.
        # Then that sentence is part of the proof, and the person has to see it.
        cited = {p.clause.id for p in proof if not p.fact}
        for piece in pieces:
            if (
                piece.clause.id in cited
                and piece not in proof
                and numbers_in(piece.quote) & missing
            ):
                proof.append(piece)
                missing -= numbers_in(piece.quote)
    # "You waited 21 days, longer than the 15-day limit" compares. "The wait is 24 months" does not:
    # there the person's own 2 years would prove a wrong waiting time.
    if missing <= numbers_in(" ".join(in_units)) and said & numbers_in(
        " ".join(p.quote for p in proof)
    ):
        missing = set()
    titles = [p.title for p in proof if p.title and p.title not in proof]
    proof = [*proof, *dict.fromkeys(titles)][:5]
    quotes = [_with_heading(p) for p in proof]
    rules = " ".join(dict.fromkeys(p.clause.text for p in proof))
    sums = worked_out(text, missing, question, quotes, sum_insured, rules)
    sums |= bonus_steps(text, missing, question, [rules, *quotes])
    missing -= sums.keys() | years_as_months(text, missing, quotes)
    missing -= days_left(text, missing, question, quotes)
    if missing:
        # Taking out one sentence could leave a half that misleads, so the whole text goes.
        why = f"{_NO_PROOF} {', '.join(sorted(missing))}."
        if re.search(r"whichever is (?:higher|greater)", " ".join(quotes), re.IGNORECASE):
            why += " The limit is the higher of two amounts, so name both."
        return _quotes(proof, why)

    asks_limit = _OPEN.search(question) or re.search(r"\blimit\b", question, re.IGNORECASE)
    asks_limit = asks_limit and not _CLOSED.search(question)
    if (
        asks_limit and said and _MOST.search(question)
    ):  # "Which limit?" - "Yes, it is ₹5,000." This yes promises nothing
        text = _START.sub(lambda m: m[1].upper(), text)
    problem = (
        too_high(text, quotes, sum_insured)
        or more_than_the_bill(text, question, sum_insured)
        or _unknown_to_us(text, question, proof, known)
        or _false_promise(text, question, proof, quotes, earlier)
        or _false_refusal(text, question, proof, quotes, earlier)
    )
    if problem:
        return _quotes(proof, problem)
    if asks_limit:  # "How long is the wait?" - "No, it is long."
        text = _START.sub(lambda m: m[1].upper(), text)
    text = re.sub(r"^yes, (?=there (?:is|are) no\b)", "No, ", text, flags=re.IGNORECASE)
    gives = [p.clause for p in proof if p.clause.kind not in _LIMITS_COVER and not p.fact]
    good_news = _YES.match(text) or _SPARED.search(text)
    if good_news and gives and all(c.optional for c in gives) and not _TOOK.search(question):
        text = f"If your policy schedule lists this cover: {text[0].lower()}{text[1:]}"
    return Answer(text, tuple(proof), sums=tuple(dict.fromkeys(sums.values())))


def _unknown_to_us(text: str, question: str, proof: Sequence[Proof], known: Sequence[str]) -> str:
    """Why the text knows more than the documents say."""
    if (column := _says_no(question, proof)) and (_PROMISE.search(text) or _YES.match(text)):
        return f"In the table, {column}."
    # Nobody has seen the schedule: it is one of our lists of known facts, or a document here.
    policy = all(p.clause.kind is not Kind.PLAIN for p in proof)
    if policy and not known and _OWN_SCHEDULE.search(text):
        return "Nobody knows what their schedule says. Say what counts if it lists it."
    return ""


def _false_promise(
    text: str, question: str, proof: Sequence[Proof], quotes: Sequence[str], earlier: str
) -> str:
    """Why the text promises cover without proof. This is the dangerous mistake."""
    if _BACKWARDS.search(text) and not _BACKWARDS.search(" ".join(quotes)):
        return "A waiting period ends the exclusion. It does not begin it."
    # "Yes" is a promise only in reply to "is it covered?", not to "do I pay extra?".
    # "And cataract?" asks for cover too when the question before it did.
    asks_cover = _ASKS_COVER.search(f"{earlier} {question}")
    if not (_PROMISE.search(text) or (_YES.match(text) and asks_cover)):
        return ""
    if _NO.match(text) and asks_cover and not re.search(r"\bexclu", question, re.IGNORECASE):
        return ""  # "No. Only the Diamond plan pays for this."
    kinds = {p.clause.kind for p in proof}
    if not (_HAPPENED.search(question) and _meets_exception(text, quotes)):
        limited = kinds & _LIMITS_COVER or any(
            _NEGATIVE.search(_COUNT.sub(" ", p.fact or p.quote)) for p in proof
        )
        asks_most = _MOST.search(question) and not _CLOSED.search(question)
        if limited and not asks_most and not _LIMITED.search(text):
            return "It promises cover without the policy's condition."
        # One exclusion that does not apply leaves all others open: "Dengue is new, so yes."
        denies = _NO.match(text) or _REFUSAL.search(text)
        if (
            kinds & _LIMITS_COVER
            and kinds <= {*_LIMITS_COVER, Kind.DEFINITION}
            and not (denies or _CONDITION.search(text) or any(p.fact for p in proof))
        ):
            return "An exclusion that does not apply is no proof of cover. Find what pays."
    # A definition says what a word means. "Maternity Expenses shall include ..." promises nothing.
    only_defined = Kind.DEFINITION in kinds and kinds <= {Kind.DEFINITION, Kind.EXCLUSION}
    # Some policies print their benefits under the heading "Definitions". Those do give something.
    # One that is "applicable only in Diamond and Platinum Plan" gives nothing to everybody else.
    gives = any(map(_GIVES.search, quotes)) and not any(map(_GIVES_SOME.search, quotes))
    if only_defined and not gives and not _LEFT_OPEN.search(text):
        return "A definition alone does not promise cover."
    return ""


def _false_refusal(
    text: str, question: str, proof: Sequence[Proof], quotes: Sequence[str], earlier: str
) -> str:
    """Why the text says no although the policy leaves it open."""
    if not (_NO.match(text) or _REFUSAL.search(text)):
        return ""
    # Every Indian policy excludes dangerous sports only for people "participating as a professional".
    if not _PROFESSIONAL.search(text) and any(
        "as a professional" in q and not re.search(r"non-?\s?professional", q) for q in quotes
    ):
        return "That exclusion counts only for people who do it as a professional."
    only_tests = "admission primarily for diagnostics"
    admitted_for = re.search(r"\badmitted (?:only |just )?for\b", question, re.IGNORECASE)
    if (
        not admitted_for
        and _BEFORE_OR_AFTER.search(question)
        and all(only_tests in " ".join(q.lower().split()) for q in quotes)
    ):
        return (
            "That exclusion is about people admitted only for tests. Costs before or after a hospital"
            " stay have a benefit of their own."
        )
    if any(_HAS_EXCEPTION.search(q) for q in quotes) and not _NAMES_EXCEPTION.search(text):
        return "The exclusion names a benefit that still covers it in part. Say so."
    paid = any(p.fact.partition(": ")[2].startswith(PAID) for p in proof)
    if paid and _NO.match(text) and _ASKS_COVER.search(f"{earlier} {question}"):
        return "It says no, but a checked fact says this is paid."
    return ""


_NO_BENEFIT = {"payment", "copay", "copayment", "waiting", "deductible", "limit", "excess"}
_ABSENT = re.compile(r"no|nil|n\.?a\.?|[-–x✗✘]|not (?:covered|available|applicable|payable)", re.I)


def _says_no(question: str, proof: Sequence[Proof]) -> str:
    """The cell that denies a benefit to the plan the person named: "Enrich Healthline: NO"."""
    asked = set(re.findall(r"[a-z]{4,}", question.lower()))
    for piece in proof:
        cells = [cell.partition(": ") for cell in piece.view.split("; ")]
        words = [set(re.findall(r"[a-z]{4,}", title.lower())) for title, _, _ in cells]
        for (title, _, said), own in zip(cells, words, strict=True):
            others = set().union(*(w for w in words if w is not own))
            if (own - others) & asked and not own & _NO_BENEFIT and _ABSENT.fullmatch(said.strip()):
                return f"{title} says {said.strip()}"
    return ""


def _meets_exception(text: str, quotes: Sequence[str]) -> bool:
    """ "Yes, because an injury made it necessary" gives as its reason what stands after "unless".
    Words like "medical" stand everywhere, so they name nothing."""
    reason = re.search(r"\b(?:because|since|due to|as (?:it|this|the|your))\b(.*)", text, re.I)
    said = set(re.findall(r"[a-z]{5,}", reason[1].lower())) - _EVERYWHERE if reason else set()
    for quote in quotes:
        before, unless, after = quote.lower().partition("unless ")
        if unless and said & (
            set(re.findall(r"[a-z]{5,}", after)) - set(re.findall(r"[a-z]{5,}", before))
        ):
            return True
    return False


def promises(text: str) -> bool:
    """Whether the text says that something is covered or paid, or that it is not."""
    return bool(_PROMISE.search(text) or _REFUSAL.search(text))


def has_condition(text: str) -> bool:
    return bool(_LIMITED.search(text))


_TOOK = re.compile(  # "I added the Worldwide cover"
    r"\b(?:added|opted|bought|chose|took|have|with)\b[^.?!]{0,60}\b(?:cover|option\w*|add-?on|rider|booster)\b",
    re.IGNORECASE,
)
_NO_PROOF = "These numbers have no proof:"
PAID = "Paid: "  # a checked fact that starts like this rules out a plain "No"
_NUMBERED = re.compile(
    r"\b(?:Clause|Sentence)s? \d+(?:(?:,| and|, and) \d+(?!\s*[a-z%]))*\b(?!\.\d)", re.IGNORECASE
)
_NAMES_EXCEPTION = re.compile(r"\b(?:except|unless|only|but|however|if)\b", re.IGNORECASE)
_HAS_EXCEPTION = re.compile(  # "Except to the extent covered under Coverage 2(U)"
    r"\b(?:except|unless|other than)\b[^.;]{0,40}\bcovered (?:under|in|by|as per)\b", re.IGNORECASE
)
# "because your schedule specifies ...", but not "unless your schedule specifies ..."
_OWN_SCHEDULE = re.compile(
    r"(?:^|[.!?]\s)(?:(?!\b(?:if|unless|when|whether|until|where|as|whatever|what|depend\w*)\b)[^.!?])*?"
    r"\byour (?:policy )?schedule (?:specif|show|say|list|state|mention)",
    re.IGNORECASE,
)
_HAPPENED = re.compile(
    r"\b(?:accident|injur|broke|crash|fell|fall|slipp|tripp|burn|cancer|hit\b)", re.IGNORECASE
)
_COUNT = re.compile(r"\bs[rli]?\.? ?no\.?(?=\s*\|)|\bno\.? of\b", re.IGNORECASE)
_GIVES = re.compile(
    r"\b(?:shall|will) (?:pay|reimburse|indemnify)\b|\b(?:is|are) payable to\b"
    r"|\bmaximum (?:of )?(?:rs|inr|₹)",
    re.IGNORECASE,
)
_GIVES_SOME = re.compile(
    r"\b(?:applicable|available|payable)\s+only\s*(?:in|for|under|to)", re.IGNORECASE
)
_LEFT_OPEN = re.compile(
    r"\bnot (?:state|specif\w*|mention|give|say) (?:for )?how (?:many|much|long)\b"
    r"|\bnumber of (?:days|months|years)\b[^.]*\b(?:schedule|not (?:stated|given|specified|mentioned))\b",
    re.IGNORECASE,
)


def _with_heading(proof: Proof) -> str:
    return proof.fact or f"{proof.clause.name} {proof.clause.lead} {proof.view or proof.quote}"


_PROMISE = re.compile(
    r"\b(?:is|are|will be|it's|they are|be) (?:fully |also )?(?:covered|paid|payable|reimbursed)\b"
    r"|\b(?:policy|insurer|company|it) (?:covers|pays|will pay|will cover)\b"
    r"|\bwill (?:pay|cover|reimburse) (?:you )?(?:the |your )?(?:full|whole|entire)\b",
    re.IGNORECASE,
)
_REFUSAL = re.compile(
    r"\b(?:not|never|cannot|can't|won't) (?:be )?(?:covered|paid|payable|reimbursed)\b|\bexclud(?:ed|es)\b"
    r"|\b(?:does|will) not (?:cover|pay)\b",
    re.IGNORECASE,
)
_OPEN = re.compile(  # "How long is the wait?"
    r"(?:^|[.,?!;]\s+)(?:so |and |but )?(?:for |after |up ?to |by |until |on |at |in |from |within )?"
    r"(?:how (?:many|much|long|often|soon|late|do|does|can|should)|what(?! if)|when|which|who|where)\b",
    re.IGNORECASE,
)
_CLOSED = re.compile(  # "Will they pay?"
    r"(?:^|[.,?!;]\s+)(?:so |and |but |then )?(?:is|are|was|were|will|would|can|could|do|does|did"
    r"|has|have|should|must|may|am)\b",
    re.IGNORECASE,
)
# "No, it is 12 months", but never "No hospitals are named".
_START = re.compile(r"^(?:yes|no)\s*[,.:;–-]+\s*(\w)", re.IGNORECASE)
_BEFORE_OR_AFTER = re.compile(r"\b(?:before|after|prior|earlier)\b", re.IGNORECASE)
_COMMON = """health insured medical medically medicine necessary necessitated treatment treatments
hospital hospitalisation hospitalization policy policies expenses surgery covered cover doctor person
advised required caused direct immediate which under where these those their there claim"""
_EVERYWHERE = set(_COMMON.split())
_PROFESSIONAL = re.compile(r"\bprofessional", re.IGNORECASE)
_YES = re.compile(r"yes\b", re.IGNORECASE)
_NO = re.compile(r"no\b", re.IGNORECASE)
_SPARED = re.compile(  # "No, he does not have to pay a share"
    r"^no\b.{0,60}\bnot (?:have to|need to|be required to) (?:pay|bear)\b", re.IGNORECASE
)
_MOST = re.compile(r"\b(?:limit|maximum|max|most)\b", re.IGNORECASE)  # asks how much, not whether
_PLAIN_NO = re.compile(r"no\s*[.,;:–—-]", re.IGNORECASE)  # and not "No waiting period applies"
_ASKS_COVER = re.compile(
    r"\b(?:cover\w*|paid|pay for|they pay|payable|claim|allowed)\b", re.IGNORECASE
)
_LIMITED = re.compile(
    r"\b(?:not|no|never|only|unless|except|exclude[sd]?|excluding|after|until|if|once|when|without"
    r"|provided|cannot|can't|won't|isn't|aren't|doesn't|don't)\b",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"\b(?:only|unless|except|after|until|if|once|when|without|provided|as long as)\b",
    re.IGNORECASE,
)
_NEGATIVE = re.compile(
    r"\b(?:not|exclud\w*|no|except|unless|until|only|shall bear)\b", re.IGNORECASE
)
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10", "twelve": "12", "fifteen": "15", "twenty": "20",
    "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "ninety": "90", "hundred": "100",
}  # fmt: skip
_COMPOUND = re.compile(
    r"\b(twenty|thirty|forty|fifty|sixty|ninety)[- ](one|two|three|four|five|six|seven|eight|nine)\b"
)


def numbers_in(text: str) -> set[str]:
    text = re.sub(r"(\d)(months|days|years|hours)\b", r"\1 \2", text.lower())
    found = {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    for tens, ones in _COMPOUND.findall(text):  # "twenty-four" is 24, not 20 and 4
        found.add(str(int(_NUMBER_WORDS[tens]) + int(_NUMBER_WORDS[ones])))
    text = _COMPOUND.sub(" ", text)
    found |= {number for word, number in _NUMBER_WORDS.items() if re.search(rf"\b{word}\b", text)}
    return {n.split(".")[0] if n.endswith((".0", ".00")) else n for n in found} - {"1"}
