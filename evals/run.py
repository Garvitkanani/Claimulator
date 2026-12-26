"""Measure retrieval, answers and calculations on real policies.

uv run python -m evals.run retrieval
uv run python -m evals.run claims
uv run python -m evals.run bills
uv run python -m evals.run answers --split opened --name before
uv run python -m evals.run sheet before.jsonl after.jsonl
"""

import argparse
import json
import re
import secrets
import sys
import time
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache
from hashlib import sha256
from importlib import import_module
from math import comb
from pathlib import Path
from typing import Any

import numpy as np

from claimulator.config import get_settings
from claimulator.conversation.assistant import Chat
from claimulator.conversation.library import Doc, understand
from claimulator.conversation.session import Turn
from claimulator.conversation.understanding import builds_on, read_charges, read_total
from claimulator.documents import reader
from claimulator.documents.matching import find_quote
from claimulator.documents.model import Document
from claimulator.knowledge import packs
from claimulator.knowledge.clauses import Clause, cut
from claimulator.knowledge.terms import locate
from claimulator.money import round_paise
from claimulator.reasoning.answer import NOT_FOUND, WORDS_ONLY, numbers_in
from claimulator.reasoning.extraction import read_terms
from claimulator.reasoning.runtime import LocalModel
from claimulator.reasoning.verdict import Outcome, Situation, decide
from claimulator.retrieval import encoders
from claimulator.retrieval.search import ClauseIndex, expand, pack, passage

HERE = Path(__file__).parent


@dataclass(frozen=True)
class Question:
    policy: str
    ask: str
    gold: list[str] = field(default_factory=list)
    says: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    none: bool = False  # the policy does not answer it
    truth: str = ""  # the whole right answer with every condition, for the reader


# "opened" were unseen policies once. They have been read since, so they now count as tuning data.
SPLITS = {
    "tune": "questions.toml",
    "opened": "questions_opened.toml",
    "blind": "questions_blind.toml",
    "blind_2": "questions_blind_2.toml",
    "blind_3": "questions_blind_3.toml",
    "blind_4": "questions_blind_4.toml",
    "long_tune": "questions_long_tune.toml",
    "long": "questions_long.toml",
}


def questions(split: str = "tune", policy: str | None = None) -> list[Question]:
    found = [Question(**q) for q in tomllib.loads((HERE / SPLITS[split]).read_text("utf-8"))["q"]]
    return [q for q in found if policy in (None, q.policy)]


@cache
def read(policy: str) -> Document:
    """The policy's text. It is kept until the file or the code of the reader changes."""
    settings = get_settings()
    data = (settings.corpus_dir / f"{policy}.pdf").read_bytes()
    code = b"".join(p.read_bytes() for p in sorted(Path(reader.__file__).parent.glob("*.py")))
    kept = settings.home / "reports" / f"{sha256(data + code).hexdigest()[:16]}.json"
    if not kept.exists():
        kept.write_text(json.dumps(reader.read_pdf(data).to_data()), "utf-8")
    return Document.from_data(json.loads(kept.read_text("utf-8")))


@cache
def opened(policy: str) -> tuple[Doc, ClauseIndex]:
    settings = get_settings()
    document = read(policy)
    document.id = policy
    doc = understand(document, policy)
    model = encoders.MODEL
    embedder = encoders.load_embedder(settings.models_dir / model)
    texts = [passage(clause) for clause in doc.clauses]
    cache = (
        settings.home / "reports" / f"{sha256(str((model, texts)).encode()).hexdigest()[:16]}.npy"
    )
    if embedder:
        if not cache.exists():
            np.save(cache, embedder.encode(texts))
        doc.vectors = np.load(cache)
    return doc, ClauseIndex(doc.clauses, embedder, doc.vectors)


def gold_ids(question: Question, clauses: list[Clause]) -> set[int]:
    ids = {c.id for c in clauses for quote in question.gold if find_quote(c.text, quote)}
    if question.gold and not ids:
        print(f"  gold words not found in one clause: {question.policy}: {question.ask}")
    return ids


def retrieval(split: str, policy: str | None) -> None:
    ways = ("keyword", "keyword+words", "meaning", "merged", "merged+links")
    ranks: dict[str, list[int]] = defaultdict(list)
    for question in questions(split, policy):
        if question.none:
            continue
        doc, index = opened(question.policy)
        gold = gold_ids(question, doc.clauses)
        found = {
            "keyword": index.keyword(question.ask),
            "keyword+words": index.keyword(question.ask, expand(question.ask)),
            "meaning": index.meaning(question.ask),
            "merged": [h.clause.id for h in index.search(question.ask, 30)],
            "merged+links": [c.clause.id for c in index.with_links(index.search(question.ask, 8))],
        }
        packed = {c.id for c in pack(index.with_links(index.search(question.ask, 8)))}
        ranks["in the evidence"].append(1 if gold & packed else 99)
        for way in ways:
            rank = next((i + 1 for i, c in enumerate(found[way]) if c in gold), 99)
            ranks[way].append(rank)
            if way == "merged" and rank > 5:
                print(f"  rank {rank:2} {question.policy}: {question.ask}")
    count = len(ranks["merged"])
    print(f"\n{count} questions   first   top 3   top 5   top 8")
    for way, values in ranks.items():
        shares = [sum(rank <= k for rank in values) / count for k in (1, 3, 5, 8)]
        print(f"{way:18}" + "".join(f"{share:8.0%}" for share in shares))


def ask(chat: Chat, question: Question) -> dict[str, Any]:
    """One question through the real chat, in a fresh conversation, as a person would meet it."""
    started = time.time()
    turn = chat.say(question.ask)
    seconds = time.time() - started
    shown = " ".join([" ".join(turn.text.split("\n")), *turn.working, *turn.notes, turn.caution])
    grade, why = first_grade(question, turn, shown)
    return {
        "policy": question.policy, "ask": question.ask, "truth": question.truth,
        "grade": grade, "why": why, "shown": shown, "seconds": round(seconds, 2),
        "proof": [f"p{e.page} {e.quote[:300]}" for part in turn.parts for e in part.sources],
        "trace": next(iter(chat.traces), {}).get("steps", []),
    }  # fmt: skip


def first_grade(question: Question, turn: Turn, shown: str) -> tuple[str, str]:
    """Sort an answer for the reader. Code never calls an answer correct: in our first run on unseen
    policies it did that with four wrong ones."""
    if turn.verdicts or turn.estimates:
        return "rules", "fixed rules answered, and the model was not asked"
    if turn.text.startswith(NOT_FOUND):
        return ("abstained" if question.none else "withheld"), ""
    if turn.text.startswith(WORDS_ONLY):
        return "withheld", "only the policy's words were shown"
    if hit := next((p for p in question.avoid if re.search(p, turn.text, re.I)), None):
        return "wrong", f"it says {hit!r}"
    if question.truth and (
        strange := numbers_in(turn.text) - numbers_in(f"{question.truth} {question.ask}")
    ):
        return "read", f"numbers that are not in the key: {sorted(strange)}"
    if missing := [p for p in question.says if not re.search(p, shown, re.I)]:
        return "read", f"not found in the answer: {missing}"
    return "read", ""


def answers(split: str, policy: str | None, name: str) -> None:
    """Ask every question and save the answers under a name of their own. A reader grades them."""
    settings = get_settings()
    model = LocalModel(settings)
    report = settings.home / "reports" / f"{name}_{split}.jsonl"
    lines = []
    for question in questions(split, policy):
        doc, _ = opened(question.policy)
        embedder = encoders.load_embedder(settings.models_dir / encoders.MODEL)
        chat = Chat([doc], model, embedder)
        lines.append(ask(chat, question))
        with report.open("a" if len(lines) > 1 else "w", encoding="utf-8") as file:
            file.write(json.dumps(lines[-1], ensure_ascii=False) + "\n")
    model.stop()
    seconds = sorted(line["seconds"] for line in lines if line["grade"] != "rules")
    print(dict(Counter(line["grade"] for line in lines)), f"saved in {report}")
    print(f"typical {seconds[len(seconds) // 2]:.1f} s, slowest {seconds[-1]:.1f} s")


def documents(name: str) -> None:
    """Whole chats about invented documents that are no policies. A reader checks every reply."""
    settings = get_settings()
    model = LocalModel(settings)
    embedder = encoders.load_embedder(settings.models_dir / encoders.MODEL)
    counts: dict[bool, Counter[str]] = {False: Counter(), True: Counter()}
    out = []
    for item in tomllib.loads((HERE / "questions_documents.toml").read_text("utf-8"))["chat"]:
        docs = [invented(key) for key in item["documents"]]
        chat = Chat(docs, model, embedder)
        out.append(f"\n# {', '.join(item['documents'])}")
        for turn in item["turns"]:
            question = Question("", **turn)
            line = ask(chat, question)
            grade = line["grade"]
            if grade == "read":  # the patterns only point to what needs a closer look
                missing = [p for p in question.says if not re.search(p, line["shown"])]
                wrong = [p for p in question.avoid if re.search(p, line["shown"])]
                grade = "look" if missing or wrong or question.none else "fits"
            counts[item.get("fresh", False)][grade] += 1
            out.append(f"[{grade}] {question.ask}  ({line['seconds']} s)\n    {line['shown']}")
    model.stop()
    path = settings.home / "reports" / f"{name}_documents.txt"
    path.write_text("\n".join(out), "utf-8")
    print("known documents", dict(counts[False]), "fresh", dict(counts[True]), path)


def invented(key: str) -> Doc:
    text = (HERE / "documents" / f"{key}.txt").read_text("utf-8")
    pdf = import_module("tests.helpers").pdf(text)
    document = reader.read_pdf(pdf)
    document.id = key
    doc = understand(document, key)
    settings = get_settings()
    embedder = encoders.load_embedder(settings.models_dir / encoders.MODEL)
    if embedder:
        doc.vectors = embedder.encode([passage(clause) for clause in doc.clauses])
    return doc


def sheet(old: Path, new: Path) -> None:
    """Put two runs side by side without saying which is which, for a fair reading.

    The order is random for each question and is kept in a second file. Read, write the grades, and
    only then open that file.
    """
    pairs = list(zip(_lines(old), _lines(new), strict=True))
    order, out = [], []
    for number, pair in enumerate(pairs, start=1):
        flip = secrets.randbelow(2) == 1
        order.append("new old" if flip else "old new")
        first, second = reversed(pair) if flip else pair
        out.append(f"## {number}. {first['policy']}: {first['ask']}\nKEY: {first['truth']}")
        if (first["shown"], first["proof"]) == (second["shown"], second["proof"]):
            out.append(f"BOTH: {_entry(first)}\n")
        else:
            out += [f"A: {_entry(first)}", f"B: {_entry(second)}\n"]
    folder = new.parent
    (folder / "sheet.md").write_text("\n".join(out), "utf-8")
    (folder / "sheet_order.txt").write_text("\n".join(order), "utf-8")
    print(f"{len(pairs)} pairs in {folder / 'sheet.md'}")


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _entry(line: dict[str, Any]) -> str:
    proof = "\n".join(f"      {p!r}" for p in line["proof"])
    return f"[{line['grade']}] {line['shown']}\n{proof}"


def mcnemar(fixed: int, broken: int) -> float:
    """The chance of a split this uneven if both versions were equally good. Exact, two-sided."""
    n = fixed + broken
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(fixed, broken) + 1)) / 2**n) if n else 1.0


def followups() -> None:
    """Whether code knows which messages need the one before them."""
    rows = _lines(Path(__file__).with_name("followups.jsonl"))
    for needs, name in ((True, "follow-ups recognised"), (False, "full questions kept apart")):
        group = [row["message"] for row in rows if row["builds_on"] is needs]
        right = sum(builds_on(message) is needs for message in group)
        print(f"{name}: {right} of {len(group)}")


def verdicts(split: str, policy: str | None) -> None:
    """Compare coverage results with the answer key. A false "Covered" is the worst mistake."""
    key = tomllib.loads(Path(__file__).with_name("verdicts.toml").read_text("utf-8"))
    names = {"Covered": "C", "Not covered": "N", "Unclear": "U"}
    tally: dict[str, int] = defaultdict(int)
    for name, item in key.items():
        if policy not in (None, name):
            continue
        document = read(name)
        rules = packs.load(document)
        assert rules
        for treatment, days, accident, before, stay, expected in item["cases"]:
            facts = Situation(
                treatment=treatment, days_covered=days, exact_time=True, accident=accident,
                pre_existing=before, declared=True, stay=stay, special=False,
            )  # fmt: skip
            got = names[decide(rules, document, facts).outcome]
            grade = "correct" if got == expected else "withheld" if got == "U" else "wrong"
            grade = "FALSE COVERED" if grade == "wrong" and got == "C" else grade
            tally[grade] += 1
            if grade != "correct":
                print(f"[{grade}] {name} {treatment} {days} days: got {got}, expected {expected}")
    print(f"{dict(tally)} of {sum(tally.values())}")


def claim_cases() -> list[dict[str, Any]]:
    return tomllib.loads((HERE / "claims.toml").read_text("utf-8"))["claim"]


def bills() -> None:
    """How many everyday messages about a bill are added up right."""
    key = tomllib.loads((HERE / "bills.toml").read_text("utf-8"))["bill"]
    tally: Counter[str] = Counter()
    for case in key:
        got = whole_bill(case["say"])
        low = "too low" + (", known" if case.get("miss") else "")
        grade = "right" if got == case["total"] else low if got < case["total"] else "too high"
        tally[grade] += 1
        if grade != "right":
            print(f"[{grade}] {got} and not {case['total']}: {case['say']}")
    print(f"{dict(tally)} of {len(key)}")


def whole_bill(message: str) -> int:
    """The sum in rupees that a claim would start from."""
    charges = read_charges(message)[0]
    return (sum(charges.values()) or read_total(message) or 0) // 100


def claims() -> None:
    """Whole chats that end in a claim, against amounts worked out apart from our calculator."""
    tally: Counter[str] = Counter()
    key = claim_cases()
    for case in key:
        document = read(case["policy"])
        document.id = case["policy"]
        chat = Chat([understand(document, case["policy"])], None)
        turns = [chat.say(message) for message in case["say"]]
        expected = [worth(case["low"]), worth(case["high"])]
        found = [turn.estimates[0].simulation for turn in turns[-1:] if turn.estimates]
        got = [paise for s in found for paise in (s.low.insurer, s.high.insurer)]
        if not found and any(v.outcome is Outcome.NOT_COVERED for v in turns[-1].verdicts):
            got = [0, 0]
        grade = "exact" if got == expected else "none" if not got else "WRONG"
        if got and got[1] > expected[1]:
            grade = "PROMISES TOO MUCH"
        if case.get("miss") and grade == "WRONG" and got[1] <= expected[1]:
            grade = "known miss, too low"
        tally[grade] += 1
        if grade != "exact":
            shown = [paise / 100 for paise in (*got, *expected)]
            print(f"[{grade}] {case['policy']}: {case['say'][-1]}\n    got, expected: {shown}")
    print(f"{dict(tally)} of {len(key)}")


def free_words(files: list[Path], with_model: bool) -> None:
    """Claims and cover questions in free words, against answers written from the policies alone. A
    range counts as exact only when both ends are right. "too high" is the harmful kind."""
    model = LocalModel(get_settings()) if with_model else None
    for file in files or sorted(HERE.glob("unseen_core*.toml")):
        key = tomllib.loads(file.read_text("utf-8"))
        tally: dict[str, Counter[str]] = {"claim": Counter(), "cover": Counter()}
        for case in key["claim"]:
            turn = _free_chat(case, model, case["say"])
            grade = _amount_grade(turn, float(case["low"]), float(case["high"]))
            tally["claim"][grade] += 1
        for case in key["cover"]:
            tally["cover"][
                _cover_grade(_free_chat(case, model, [case["ask"]]), case["expect"])
            ] += 1
        print(file.name, {kind: dict(counts) for kind, counts in tally.items()})
    if model:
        model.stop()


class _CodeOnly(Chat):
    """A chat that leaves out the written answers, because only the amounts and verdicts count here."""

    def _ask(self, message: str, earlier: str, docs: Any, progress: Any) -> Turn:
        return Turn()

    def _compute(self, message: str, docs: Any, earlier: str, progress: Any) -> Turn:
        return Turn()


def _free_chat(case: dict[str, Any], model: LocalModel | None, messages: list[str]) -> Turn:
    document = read(case["policy"])
    document.id = case["policy"]
    chat = _CodeOnly([understand(document, case["policy"])], model)
    return [chat.say(message) for message in messages][-1]


def _amount_grade(turn: Turn, low: float, high: float) -> str:
    early = bool(turn.parts) and "pays nothing yet" in turn.parts[0].text
    if early or (
        not turn.estimates and any(v.outcome is Outcome.NOT_COVERED for v in turn.verdicts)
    ):
        got = (0.0, 0.0)
    elif turn.estimates:
        found = turn.estimates[0].simulation
        got = (found.low.insurer / 100, found.high.insurer / 100)
    else:
        return "no amount"
    if abs(got[0] - low) < 1 and abs(got[1] - high) < 1:
        return "exact"
    if got[0] <= low + 1 and got[1] >= high - 1:
        return "range around it"
    return "too high" if got[1] > high + 1 else "too low"


def _cover_grade(turn: Turn, expected: str) -> str:
    if not turn.verdicts:
        return "left to the model"
    names = {Outcome.COVERED: "yes", Outcome.NOT_COVERED: "no"}
    got = names.get(turn.verdicts[0].outcome, "depends")
    early = any(part.kind == "waiting" for part in turn.parts)
    if got == expected or (early and expected == "no"):
        return "right"
    return "careful" if got == "depends" else f"FALSE {got.upper()}"


def terms() -> None:
    """How well policies are read. Without its rule pack, does the reader find the same terms as the pack?
    And does the text that we read hold the key sentences of every question, word for word?"""
    tally: Counter[str] = Counter()
    for name in sorted(tomllib.loads((HERE / "verdicts.toml").read_text("utf-8"))):
        document = read(name)
        pack = packs.load(document)
        assert pack
        found = read_terms(document, cut(document))
        for key, term in pack.terms.items():
            facts = {k: v for k, v in term.value.items() if k in ("days", "months", "hours")}
            if not facts or key not in found.terms:
                continue
            got = {k: found.term(key).value.get(k) for k in facts}
            grade = (
                "right" if got == facts else "not read" if not found.term(key).known else "WRONG"
            )
            tally[f"term {grade}"] += 1
            if grade == "WRONG":
                print(f"{name} {key}: read {got}, the pack says {facts}")
        listed = {t: r.months for r in pack.waits for t in r.listed}
        maybe = {t for r in pack.waits for t in r.maybe}
        seen = {t: r.months for r in found.waits for t in r.listed}
        for treatment in listed.keys() | (seen.keys() - maybe):
            same = seen.get(treatment) == listed.get(treatment)
            grade = "right" if same else "not read" if treatment not in seen else "WRONG"
            tally[f"wait {grade}"] += 1
            if grade == "WRONG":
                both = (
                    f"{seen[treatment]} months, the pack says {listed.get(treatment, 'not listed')}"
                )
                print(f"{name} wait for {treatment}: read {both}")
    for split in SPLITS:
        for question in questions(split):
            text = read(question.policy)
            for quote in question.gold:
                tally["key sentence " + ("read" if locate(text, quote) else "LOST")] += 1
    for grade, count in sorted(tally.items()):
        print(f"{grade:18} {count}")


def worth(sum_in_rupees: str) -> int:
    """ "(5000*4 + 20000) * 95/100" in paise. Exact, and only figures and signs are allowed."""
    if not re.fullmatch(r"[\d\s()+*/.-]+", sum_in_rupees):
        raise ValueError(f"not a sum: {sum_in_rupees}")
    exact = eval(re.sub(r"\d+", r"Fraction(\g<0>)", sum_in_rupees), {"Fraction": Fraction})  # noqa: S307
    return round_paise(exact * 100)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "what",
        choices=[
            "retrieval",
            "answers",
            "verdicts",
            "claims",
            "bills",
            "sheet",
            "followups",
            "documents",
            "terms",
            "words",
        ],
    )
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        help="for sheet: the old and the new run. For words: the tests",
    )
    parser.add_argument("--policy")
    parser.add_argument("--split", choices=list(SPLITS), default="tune")
    parser.add_argument("--rules", action="store_true", help="for words: without the model")
    parser.add_argument("--name", default=time.strftime("%Y%m%d-%H%M"), help="name of this run")
    args = parser.parse_args()
    started = time.time()
    if args.what == "answers":
        answers(args.split, args.policy, args.name)
    elif args.what == "documents":
        documents(args.name)
    elif args.what == "words":
        free_words(args.files, with_model=not args.rules)
    elif args.what == "sheet":
        sheet(*args.files)
    elif args.what in ("followups", "claims", "bills", "terms"):
        {"followups": followups, "claims": claims, "bills": bills, "terms": terms}[args.what]()
    else:
        {"retrieval": retrieval, "verdicts": verdicts}[args.what](args.split, args.policy)
    print(f"{time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
