"""Write longer replies: summaries, tables, comparisons, letters.

The model writes in small parts, and names the sentences behind each part first. Code checks a part
as soon as it is complete. Only a part that passed is handed on, so the person can read along
without ever seeing a line that is taken back later.
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from claimulator.knowledge.clauses import Clause, Kind
from claimulator.knowledge.terms import Evidence
from claimulator.progress import Progress
from claimulator.reasoning import prompts
from claimulator.reasoning.answer import (
    Answer,
    Fact,
    Part,
    Proof,
    Shape,
    check,
    has_condition,
    numbered,
    numbers_in,
    promises,
    review,
    tame,
)
from claimulator.reasoning.runtime import LocalModel


@dataclass(slots=True)
class Written:
    parts: list[Part] = field(default_factory=list)
    left_out: int = 0  # parts that did not pass


def write(
    model: LocalModel,
    request: str,
    clauses: Sequence[Clause],
    show: Callable[[Part], None],
    known: Sequence[str] = (),
    facts: Sequence[Fact] = (),
    names: Mapping[str, str] | None = None,
    form: str = "",
    progress: Progress | None = None,
    sum_insured: int | None = None,
) -> Written:
    progress = progress or Progress()
    text, pieces = numbered(clauses, facts, names)
    out = Written()
    taken = 0

    def on_text(so_far: str) -> None:
        nonlocal taken
        for raw in complete_parts(so_far)[taken:]:
            taken += 1
            raw = _without_pointers(raw)
            part = _checked(model, raw, request, pieces, known, progress, sum_insured)
            table = any(p.kind in ("columns", "row") for p in out.parts)
            if part and part.kind == "row" and not table and not numbers_in(part.text):
                part = Part(
                    "columns", part.text
                )  # column names state nothing, so they prove nothing
            if part and part.kind == "row" and table:
                wide = next(p.text.count("|") for p in out.parts if p.kind in ("columns", "row"))
                if part.text.count("|") != wide:
                    part = None  # its cells would stand under the wrong names
            if part is None:
                out.left_out += 1
                progress.note("left out", part=raw)
            elif part not in out.parts:
                out.parts.append(part)
                show(part)

    asked = "\n".join(line for line in (request, prompts.FORMS[form]) if line)
    progress.tell("stage", "writing")
    reply = model.ask(
        prompts.WRITE,
        prompts.answer_request(asked, text, known).replace("Question: ", "Request: "),
        prompts.write_schema(max(1, len(pieces)), form),
        1500,
        progress=progress,
        on_text=on_text,
    )
    progress.note(
        "wrote", reply=reply.text, finished=reply.finished, seconds=round(reply.seconds, 2),
        prompt_tokens=reply.prompt_tokens, parts=len(out.parts), left_out=out.left_out,
    )  # fmt: skip
    return out


def rewrite(
    model: LocalModel,
    request: str,
    last: Sequence[Part],
    show: Callable[[Part], None],
    form: str = "",
    progress: Progress | None = None,
) -> Written:
    """Our last reply again, shorter or as a letter. Each new part rests on parts of that reply and
    takes over their sources. So nothing new can come in."""
    progress = progress or Progress()
    lines = [p for p in last if p.text and p.kind not in ("split", "ask")]
    allowed = numbers_in("\n".join([request, *(p.text for p in lines)]))
    out = Written()
    taken = 0
    invented: set[str] = set()

    def on_text(so_far: str) -> None:
        nonlocal taken
        for raw in complete_parts(so_far)[taken:]:
            taken += 1
            rests_on = [lines[n - 1] for n in raw["sources"] if 1 <= n <= len(lines)]
            text = str(raw["text"]).strip()
            conditional = any(promises(p.text) and has_condition(p.text) for p in rests_on)
            condition_lost = promises(text) and conditional and not has_condition(text)
            invented.update(map(str, numbers_in(text) - allowed))
            if not text or numbers_in(text) - allowed or condition_lost:
                out.left_out += 1
                continue
            places = [e for p in rests_on for e in (*p.sources, *(e for c in p.cells for e in c))]
            kind = raw["kind"]
            if kind == "row" and not out.parts and not numbers_in(text):
                kind, places = "columns", []
            part = Part(kind, text, tuple(dict.fromkeys(places))[:4])
            out.parts.append(part)
            show(part)

    numbered_lines = "\n".join(f"{n}: {p.text}" for n, p in enumerate(lines, start=1))
    shape = prompts.REWRITE_TABLE if form == "table" else prompts.FORMS[form]
    asked = f"Your last reply:\n{numbered_lines}\n\nWhat the person wants now: {request}\n{shape}"
    progress.tell("stage", "writing")
    schema = prompts.write_schema(len(lines), "" if form == "table" else form)
    first: Written | None = None
    while True:
        reply = model.ask(prompts.REWRITE, asked, schema, 1200, progress=progress, on_text=on_text)
        progress.note("rewrote", reply=reply.text, seconds=round(reply.seconds, 2))
        if first:
            return out if out.left_out <= first.left_out else first
        if not invented:
            return out
        # A short text that lost its main line is no use. The final message replaces what was shown.
        numbers = ", ".join(sorted(invented))
        asked += f"\n\nYour last try was refused. These numbers are not in the last reply: {numbers}. Do not add up."
        first, out, taken, show = out, Written(), 0, lambda part: None


_ABSENT = re.compile(
    r"not (?:stated|mentioned|found|given|specified|applicable|listed)\W*$|n/?a$|-*$", re.I
)


def compare(
    model: LocalModel,
    request: str,
    documents: Sequence[tuple[str, Sequence[Clause], Sequence[Fact]]],
    show: Callable[[Part], None],
    known: Sequence[str] = (),
    progress: Progress | None = None,
    sum_insured: int | None = None,
) -> Written:
    """A table with one column for each document, given as its name, its clauses and its facts."""
    progress = progress or Progress()
    pieces: list[Proof] = []
    ranges: list[tuple[int, int]] = []
    blocks: list[str] = []
    for number, (name, clauses, facts) in enumerate(documents, start=1):
        block, own = numbered(clauses, facts, first=len(pieces) + 1)
        ranges.append((len(pieces) + 1, len(pieces) + max(1, len(own))))
        pieces += own
        blocks.append(f"# doc{number}: {tame(name)}\n{block}")
    out = Written([Part("columns", " | ".join(["", *(name for name, _, _ in documents)]))])
    show(out.parts[0])
    taken = 0

    def cell(raw: Mapping[str, Any], span: tuple[int, int]) -> tuple[str, tuple[Evidence, ...]]:
        """An unproven cell says so. The rest of its row can still be right."""
        text = str(raw["text"]).replace("|", "/").strip()
        picked = [n for n in raw["sources"] if span[0] <= n <= span[1]]
        if not picked or _ABSENT.match(text):
            return "Not found", ()
        own = pieces[: span[1]]
        result = check(picked, text, request, own, known, "", sum_insured)
        if result.shape is not Shape.WRITTEN:
            out.left_out += 1
            return "See the document", tuple(p.evidence for p in result.proof)
        return result.text, tuple(p.evidence for p in result.proof)

    def on_text(so_far: str) -> None:
        nonlocal taken
        for raw in complete_parts(so_far, "rows")[taken:]:
            taken += 1
            cells = [cell(raw[f"doc{n}"], span) for n, span in enumerate(ranges, start=1)]
            if any(places for _, places in cells):
                text = " | ".join(
                    [str(raw["point"]).replace("|", "/"), *(text for text, _ in cells)]
                )
                part = Part("row", text, cells=tuple(places for _, places in cells))
                out.parts.append(part)
                show(part)

    progress.tell("stage", "comparing")
    asked = prompts.answer_request(request, "\n\n".join(blocks), known)
    reply = model.ask(
        prompts.COMPARE, asked, prompts.compare_schema(ranges), 1500,
        progress=progress, on_text=on_text,
    )  # fmt: skip
    progress.note("compared", reply=reply.text, seconds=round(reply.seconds, 2))
    return out


_LIST = '"{}"\\s*:\\s*\\['
_DECODER = json.JSONDecoder()


def complete_parts(so_far: str, name: str = "parts") -> list[dict[str, Any]]:
    """The finished objects of a list in a reply that is still being written."""
    found: list[dict[str, Any]] = []
    if not (start := re.search(_LIST.format(name), so_far)):
        return found
    at = start.end()
    while opening := re.compile(r"[\s,]*(?=\{)").match(so_far, at):
        try:
            item, at = _DECODER.raw_decode(so_far, opening.end())
        except json.JSONDecodeError:
            break
        found.append(item)
    return found


def _without_pointers(raw: dict[str, Any]) -> dict[str, Any]:
    """A table row without the sentence numbers that the model sometimes puts into a last column."""
    cells = [cell.strip() for cell in str(raw["text"]).split("|")]
    pointer = re.fullmatch(r"sources?|sentences?", cells[-1], re.I) or (
        re.fullmatch(r"[\d, ]+", cells[-1])
        and {int(n) for n in re.findall(r"\d+", cells[-1])} <= set(raw["sources"])
    )
    if raw["kind"] != "row" or len(cells) < 3 or not pointer:
        return raw
    return {**raw, "text": " | ".join(cells[:-1])}


def _checked(
    model: LocalModel,
    raw: Mapping[str, Any],
    request: str,
    pieces: Sequence[Proof],
    known: Sequence[str],
    progress: Progress,
    sum_insured: int | None,
) -> Part | None:
    """The part, if its sentences support it."""
    kind, text = str(raw["kind"]), str(raw["text"]).strip()
    picked = raw["sources"]
    if kind != "row":
        text = re.sub(r"^(?:[-•*#]+|\d+[.)])\s+", "", text)
    if len(text) >= prompts.LONGEST_PART and not re.search(r"[.!?:)]$", text):
        text = text[: max(text.rfind(end) for end in ".!?") + 1]  # it ran out of room mid-sentence
    cells = [cell.strip() for cell in text.split("|")]
    if not text or (kind == "row" and len(cells) > 1 and all(map(_ABSENT.match, cells[1:]))):
        return None  # a row that says "not mentioned" everywhere says nothing
    if not picked:  # a greeting, column names or a closing line: it may not state anything
        stated = numbers_in(" ".join([request, *known]))
        if numbers_in(text) - stated or promises(text):
            return None
        return Part("columns" if kind == "row" else kind, text)
    result = check(picked, text, request, pieces, known, "", sum_insured)
    if result.shape is not Shape.WRITTEN:
        # The number may stand in one other sentence only. Then that one belongs to the proof too.
        shown = numbers_in(" ".join([request, *known, *(p.fact or p.quote for p in result.proof)]))
        for number in numbers_in(text) - shown:
            places = [n for n, p in enumerate(pieces, 1) if number in numbers_in(p.fact or p.quote)]
            if len(places) == 1:
                picked = [*picked, places[0]]
        result = check(picked, text, request, pieces, known, "", sum_insured)
    # The second look costs a second. Facts that were checked by hand do not need it.
    doubtful = any(p.clause.kind is not Kind.PLAIN and not p.fact for p in result.proof)
    if result.shape is Shape.WRITTEN and doubtful and promises(text):
        about = _subject(text)
        result = review(model, about, result, progress, tell=False)
    return _part(kind, text, result) if result.shape is Shape.WRITTEN else None


def _subject(text: str) -> str:
    """The second look judges one line, and the whole request would only confuse it."""
    return f"What does the policy say about this: {text.partition(':')[0][:80]}?"


def _part(kind: str, text: str, result: Answer) -> Part:
    return Part(
        kind, text if kind == "row" else result.text, tuple(p.evidence for p in result.proof)
    )
