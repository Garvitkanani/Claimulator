"""Open documents: read a file, understand it, and keep it encrypted when it may be kept.

Policies and schedules are saved. A bill stays in memory only. Any other document stays in memory
until the person asks to keep it.
"""

import contextlib
import json
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from claimulator.dates import read_date
from claimulator.documents.model import Document
from claimulator.documents.reader import read_pdf, to_pdf
from claimulator.knowledge import packs
from claimulator.knowledge.clauses import Clause, cut
from claimulator.knowledge.nature import Nature, nature
from claimulator.knowledge.terms import PolicyRules
from claimulator.money import AMOUNT, format_rupees, parse_amount
from claimulator.reasoning.extraction import read_terms
from claimulator.retrieval.encoders import MODEL, Embedder, load_embedder
from claimulator.retrieval.search import BUDGET, SHORT, ClauseIndex, passage, search_words
from claimulator.storage.vault import Vault, VaultError

# Values that belong to the person and count for every question. Money is in paise.
PROFILE_KEYS = ("sum_insured", "start_date", "room_limit", "deductible", "copay", "extras_covered")
KEPT = (Nature.POLICY, Nature.SCHEDULE)

# Raise this number whenever the reader, the clause cutter or the search model changes. A document
# that was saved by an older version is then read again from its file. Without this, old search
# vectors could belong to other clauses than the new cutter makes, and nobody would notice.
READING = 6

Step = Callable[[str, int, int], None]  # what is being done, how far, of how much


def _quiet(what: str, done: int, total: int) -> None:
    return


@dataclass(slots=True)
class Doc:
    """One open document."""

    id: str
    name: str
    nature: Nature
    document: Document
    clauses: list[Clause]
    vectors: NDArray[np.float32] | None = None
    rules: PolicyRules | None = None  # only a policy has rules
    profile: dict[str, Any] = field(default_factory=dict)
    kept: bool = False
    problem: str = ""  # why it could not be saved, in words for the person
    pdf: bytes = b""  # only while it is not saved
    password: str = ""

    @property
    def verified(self) -> bool:
        return self.rules is not None and self.rules.verified


def understand(document: Document, name: str = "") -> Doc:
    """Everything that code knows about a document without the language model."""
    checked = packs.load(document)
    # A schedule names the policy too. Only the policy itself holds the clause that promises cover.
    is_policy = checked is not None and checked.term("covering_clause").known
    kind = Nature.POLICY if is_policy else nature(document)
    clauses = cut(document, plain=kind is not Nature.POLICY)
    rules = checked or read_terms(document, clauses) if kind is Nature.POLICY else None
    profile = read_schedule(document) if kind is Nature.SCHEDULE else {}
    called = rules.product if rules and rules.verified else _name(name, kind, document)
    return Doc(document.id, called, kind, document, clauses, None, rules, profile)


class Library:
    def __init__(self, vault: Vault, models_dir: Path) -> None:
        self._vault = vault
        self._embedder_dir = models_dir / MODEL
        self._open: dict[str, Doc] = {}
        self._lock = threading.RLock()

    @property
    def embedder(self) -> Embedder | None:
        return load_embedder(self._embedder_dir)

    def add(
        self, files: Sequence[bytes], name: str = "", password: str = "", step: Step = _quiet
    ) -> Doc:
        pdf = to_pdf(files)
        if twin := self._saved_twin(pdf, password):
            return twin
        doc = self._read(uuid.uuid4().hex, pdf, password, name, step)
        if doc.nature in KEPT:
            try:
                self._save(doc)
            except VaultError as error:  # reading a scan takes minutes, so the chat goes on with it
                doc.problem = str(error)
        with self._lock:
            self._open[doc.id] = doc
        return doc

    def _saved_twin(self, pdf: bytes, password: str) -> Doc | None:
        """The saved document that is the same file. It still knows what the person said about it."""
        # ponytail: opens every saved file. Store a hash beside each when somebody keeps hundreds.
        with contextlib.suppress(VaultError):  # a locked database must not stop the reading
            for entry in self._vault.saved():
                with contextlib.suppress(
                    VaultError
                ):  # a damaged one is read again from the new file
                    if (
                        self._vault.get(entry.id, "pdf") == pdf
                        and self.pdf(entry.id)[1] == password
                    ):
                        return self.get(entry.id)
        return None

    def _read(self, key: str, pdf: bytes, password: str, name: str, step: Step) -> Doc:
        document = read_pdf(pdf, password, lambda page, of: step("page", page, of))
        document.id = key
        doc = understand(document, name)
        if embedder := self.embedder:
            texts, rows = [passage(clause) for clause in doc.clauses], []
            for at in range(0, len(texts), 64):  # in groups, so that the page can show progress
                step("search", at, len(texts))
                rows.append(embedder.encode(texts[at : at + 64]))
            doc.vectors = np.concatenate(rows) if rows else None
        doc.pdf, doc.password = pdf, password
        return doc

    def _save(self, doc: Doc) -> None:
        self._vault.add(
            {
                "pdf": doc.pdf,
                "password": doc.password.encode(),
                "profile": json.dumps(doc.profile).encode(),
                **_content(doc),
            },
            doc.id,
        )
        doc.kept, doc.pdf, doc.problem = True, b"", ""

    def keep(self, key: str) -> Doc:
        """Save a document that would otherwise be gone when the app closes. Never a bill."""
        doc = self.get(key)
        with self._lock:
            if not doc.kept and doc.nature is not Nature.BILL:
                self._save(doc)
        return doc

    def get(self, key: str) -> Doc:
        with self._lock:
            doc = self._open.pop(key, None) or self._load(key)
            self._open[key] = doc  # at the end again, so that `release` keeps it longest
            return doc

    def release(self, used: Set[str], spare: int) -> None:
        """Close all documents but the used ones and the `spare` last opened ones."""
        with self._lock:
            idle = [key for key in self._open if key not in used]
            for key in idle[: max(0, len(idle) - spare)]:
                del self._open[key]

    def _load(self, key: str) -> Doc:
        info = self._vault.get_json(key, "info")
        if info is None:
            raise VaultError("This document is no longer saved.")
        profile = self._vault.get_json(key, "profile")
        if info.get("reading") != READING:
            doc = self._read(key, *self.pdf(key), info.get("name", ""), _quiet)
            # "info" holds the version. It comes last, so that an interrupted update starts again.
            for name, part in _content(doc).items():
                self._vault.put(key, name, part)
            doc.kept, doc.pdf = True, b""
        else:
            document = Document.from_data(self._vault.get_json(key, "document"))
            document.id = key
            doc = understand(document, info["name"])
            doc.kept = True
            raw = np.frombuffer(self._vault.get(key, "vectors") or b"", np.float16)
            if len(raw) and len(raw) % len(doc.clauses) == 0:
                doc.vectors = raw.astype(np.float32).reshape(len(doc.clauses), -1)
        if profile is not None:  # what the person forgot must not come back from the file
            doc.profile = profile
        return doc

    def set_profile(self, key: str, values: dict[str, Any]) -> None:
        """Remember values that the person confirmed. None forgets one."""
        doc = self.get(key)
        doc.profile |= {k: v for k, v in values.items() if k in PROFILE_KEYS}
        doc.profile = {k: v for k, v in doc.profile.items() if v is not None}
        if doc.kept:
            self._vault.put_json(key, "profile", doc.profile)

    def pdf(self, key: str) -> tuple[bytes, str]:
        with self._lock:
            doc = self._open.get(key)
        if doc and doc.pdf:
            return doc.pdf, doc.password
        data = self._vault.get(key, "pdf")
        if data is None:
            raise VaultError("This document is no longer saved.")
        return data, (self._vault.get(key, "password") or b"").decode()

    def saved(self) -> list[dict[str, Any]]:
        """Name and size of every saved document, without opening any."""
        listed = []
        for entry in self._vault.saved():
            try:
                info = self._vault.get_json(entry.id, "info") or {}
            except VaultError:  # one damaged document must not hide the others
                info = {}
            name = info.get("name", "A damaged document")
            listed.append({"id": entry.id, "name": name, "pages": info.get("pages", 0)})
        return listed

    def delete(self, key: str) -> None:
        with self._lock:
            doc = self._open.get(key)
            if doc is None or doc.kept:
                self._vault.delete(key)
            self._open.pop(key, None)


def _content(doc: Doc) -> dict[str, bytes]:
    vectors = doc.vectors.astype(np.float16).tobytes() if doc.vectors is not None else b""
    info = {"name": doc.name, "pages": len(doc.document.pages), "reading": READING}
    return {
        "document": json.dumps(doc.document.to_data(), ensure_ascii=False).encode(),
        "vectors": vectors,
        "info": json.dumps(info).encode(),
    }


class Shelf:
    """The documents of one chat behind a single search.

    One list for all of them, because a rank inside one document says nothing about another: the
    best line of an unrelated file would tie with the right one.
    """

    def __init__(self, docs: Sequence[Doc], embedder: Embedder | None = None) -> None:
        self.docs = list(docs)
        clauses: list[Clause] = []
        for doc in docs:
            first = len(clauses)
            clauses += [
                replace(c, id=c.id + first, links=tuple(link + first for link in c.links))
                for c in doc.clauses
            ]
        vectors = [doc.vectors for doc in docs if doc.vectors is not None]
        complete = embedder is not None and len(vectors) == len(docs) and bool(docs)
        self.index = ClauseIndex(
            clauses, embedder if complete else None, np.concatenate(vectors) if complete else None
        )
        self.names = {doc.id: doc.name for doc in docs} if len(docs) > 1 else None

    def of(self, *natures: Nature) -> list[Doc]:
        return [doc for doc in self.docs if doc.nature in natures]

    def clauses(self, doc: Doc) -> list[Clause]:
        """With the numbers that they have in this chat, which no other clause shares."""
        return [clause for clause in self.index.clauses if clause.document == doc.id]

    def about(self, message: str, by_search: bool = True) -> list[Doc]:
        """The documents that a message is about. All of them when nothing says otherwise. A claim must
        never lose its policy, so there the best search result does not decide."""
        said = set(re.findall(r"[a-z0-9]{3,}", message.lower()))
        words = {doc.id: set(re.findall(r"[a-z0-9]{3,}", doc.name.lower())) for doc in self.docs}
        named = []
        for doc in self.docs:  # "in Care Supreme"
            others = set().union(*(w for key, w in words.items() if key != doc.id))
            if (words[doc.id] - others - _COMMON) & said:
                named.append(doc)
        # "Summarise the policy" leaves out the bill beside it.
        kinds = {word.lower() for word in _KIND.findall(message)}
        if not named and len(kinds) == 1 and _WHOLE.search(message):
            nature = Nature.BILL if "bill" in kinds else Nature.POLICY
            named = [doc for doc in self.docs if doc.nature is nature]
        if named or len(self.docs) < 2 or _INSURED.search(message):
            return named or self.docs
        other = all(doc.nature is not Nature.POLICY for doc in self.docs)
        if other and sum(len(doc.document.text) for doc in self.docs) <= BUDGET:
            return self.docs  # the model can read all of them, and the answer may need two
        # "What was the CT scan?" stands in the bill, and a long policy would bury it.
        subject = [w for w in search_words(message) if len(w) > 1 and w not in _ASKED]
        texts = [
            (doc, doc.document.text.lower()) for doc in self.docs if len(doc.document.text) < SHORT
        ]
        holds = [doc for doc, text in texts if all(re.search(rf"\b{w}", text) for w in subject)]
        if subject and len(holds) == 1:
            return holds
        if not by_search or _WHOLE.search(message):
            return self.docs
        # "How much notice must I give?" finds its answer in the contract. The policy beside it only
        # leads a small model astray.
        best = self.index.search(message, limit=1)
        own = [doc for doc in self.docs if best and doc.id == best[0].clause.document]
        contract = own and own[0].nature is Nature.OTHER and not _MEDICAL.search(message)
        return own if contract else self.docs


_WHOLE = re.compile(r"\b(?:summar\w+|overview|sum up|key points|main points)\b", re.IGNORECASE)
_KIND = re.compile(r"\b(policy|bill)\b", re.IGNORECASE)
_INSURED = re.compile(
    r"\b(?:cover\w*|insur\w+|polic(?:y|ies)|claim\w*|reimburs\w+|limit|waiting|they pay|both|each|compare)\b",
    re.IGNORECASE,
)
_MEDICAL = re.compile(
    r"\b(?:hospital\w*|doctors?|surger\w+|operat(?:ion|ed)\w*|treat\w*|premium|deductible|co-?pay\w*|ill|illness)\b",
    re.IGNORECASE,
)
_ASKED = frozenset(
    [
        "cost",
        "costs",
        "price",
        "charge",
        "charged",
        "charges",
        "amount",
        "total",
        "much",
        "rate",
        "date",
        "day",
        "days",
        "when",
        "who",
        "name",
        "number",
        "bill",
    ]
)
_COMMON = frozenset(
    [
        "the",
        "and",
        "for",
        "policy",
        "insurance",
        "health",
        "plan",
        "document",
        "agreement",
        "bill",
        "invoice",
        "letter",
        "schedule",
        "final",
        "copy",
        "scan",
        "pages",
        "photo",
        "new",
        "hospital",
        "cover",
        "claim",
        "medical",
        "sum",
        "care",
        "offer",
        "rental",
        "rent",
        "job",
        "phone",
    ]
)
_NO_NAME = re.compile(
    r"^(?:img|dsc|pxl|scan|scanned|whatsapp|image|photo|screenshot|document|doc|file|untitled|download)?"
    r"[\W\d_a-f]*$|^(?:whatsapp|img|dsc|pxl|screenshot)\b",
    re.IGNORECASE,
)
_CALLED = {
    Nature.POLICY: "Health policy", Nature.SCHEDULE: "Policy schedule", Nature.BILL: "Bill",
    Nature.OTHER: "Scanned pages",
}  # fmt: skip


def _name(file_name: str, kind: Nature, document: Document) -> str:
    """The person's own file name, unless a phone or a scanner made it up."""
    stem = re.sub(r"\.(?:pdf|png|jpe?g|webp|tiff?|bmp)$", "", file_name, flags=re.IGNORECASE)
    stem = re.sub(r"[_\s]+", " ", stem).strip()[:60]
    if stem and not _NO_NAME.match(stem):
        return stem[0].upper() + stem[1:]
    if kind is Nature.BILL and re.search(r"hospital", document.text, re.IGNORECASE):
        return "Hospital bill"
    return _CALLED[kind]


_SCHEDULE = {
    "sum_insured": r"(?:base |basic |total )?sum insured",
    "deductible": r"(?:aggregate )?deductible",
    "room_limit": r"room rent",
}
_START = r"(?:first (?:policy )?inception|inception date|policy start|start date|period from|insured since|from)"


def read_schedule(document: Document) -> dict[str, Any]:
    """The person's own values from a policy schedule. The chat names them, so that a misread one
    can be corrected."""
    lines = [line.text for line in document.lines()]
    found: dict[str, Any] = {}
    for at, line in enumerate(lines):
        near = " ".join(lines[at : at + 2])
        for key, words in _SCHEDULE.items():
            match = re.search(words, near, re.I)
            if key in found or not match or match.start() > len(line):
                continue
            amount = AMOUNT.search(near, match.end())
            value = parse_amount(near[match.end() :]) if amount else None
            if value and value >= 100_000:  # at least ₹1,000: skip serial numbers and dates
                found[key] = value
        start = re.search(_START, near, re.I)
        if "start_date" not in found and start and start.start() <= len(line):
            day = read_date(near[start.end() :])
            if day:
                found["start_date"] = day.isoformat()
    return found


def remembered(profile: Mapping[str, Any]) -> list[str]:
    """Saved values in words, so that a wrong one is seen."""
    names = {
        "sum_insured": "Sum insured", "room_limit": "Room limit a day", "deductible": "Deductible",
        "copay": "Co-payment", "start_date": "Cover since",
        "extras_covered": "Cover for non-medical items",
    }  # fmt: skip
    out = []
    for key, name in names.items():
        value = profile.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            text = "yes" if value else "no"
        elif key == "copay":
            text = f"{value}%"
        elif key == "start_date":
            day = date.fromisoformat(value)
            text = f"{day.day} {day:%B %Y}"
        else:
            text = format_rupees(value) if isinstance(value, int) else "none"
        out.append(f"{name}: {text}")
    return out
