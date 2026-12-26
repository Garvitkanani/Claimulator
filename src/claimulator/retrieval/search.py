"""Find the clauses that answer a question.

Keyword search finds exact policy terms. Meaning search finds clauses worded differently from the
question. The two lists are merged by rank, then clause links add the definitions and exceptions
that change the meaning of what was found.
"""

import re
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from claimulator.knowledge.clauses import Clause, Kind
from claimulator.knowledge.terms import treatments
from claimulator.retrieval.encoders import Embedder

RANK_OFFSET = 5  # small, so the top of each list counts most; see docs/adr/0003-retrieval.md
FIGURE = 0.025  # for a clause that holds an amount for the very thing that was asked about
_HOW_MUCH = re.compile(
    r"\b(?:how much|most|maximum|limits?|get back|pay|what (?:will|do|can) i get)\b", re.IGNORECASE
)
_MONEY = re.compile(r"(?:₹|rs\.?|inr)\s*\d|\d\s*%")
MEANING = 0.6  # keywords with the word list are right more often than the meaning model

ABROAD = r"abroad|overseas|foreign|outside india|another country|\b(?:usa|uk|america|london|dubai|singapore|nepal|bangkok|thailand)\b"
# What people say, and the words policies use for it.
EVERYDAY: dict[str, str] = {
    r"room|bed": "room rent boarding accommodation",
    r"better room|costlier|expensive room|higher room|upgrade": "proportionate deduction associate medical expenses higher room category",
    r"icu|intensive": "intensive care unit ICCU",
    r"sugar|diabet": "diabetes pre-existing disease",
    r"\bbp\b|blood pressure": "hypertension pre-existing disease",
    r"already ha[ds]|old (?:problem|illness|disease)|existing|before (?:i|we) bought|had .* before": "pre-existing disease waiting period 36 months Excl01",
    r"(?:after|since) (?:i |we )?(?:buy|bought|taking|took)|new policy|(?:days?|weeks?) ago|last week|yesterday": "first thirty days waiting period illness within 30 days first policy commencement date Excl03",
    r"wait|how (?:long|soon)|from day one|when will": "waiting period months continuous coverage",
    r"pregnan|baby|delivery|c-section|childbirth": "maternity childbirth new born",
    r"new\s?born|new baby": "new born baby cover",
    r"part of (?:the|every|each) (?:\w+ )?(?:bill|claim)|pay (?:extra|a? ?part|a? ?share|myself)|my share|co-?pay": "co-payment",
    r"pay first|deductible": "aggregate deductible",
    r"us(?:e|ed|ing) up|runs? out|exhaust|refill|restore": "reinstatement recharge restore sum insured exhausted",
    r"bonus|don'?t claim|without (?:a )?claim|no claim|cover grow": "cumulative bonus claim free year",
    r"after (?:discharge|i go home)|follow-?up|post": "post-hospitalization medical expenses days discharge",
    r"before (?:the |my )?(?:admission|surgery|operation|hospital)|pre-?hosp": "pre-hospitalization medical expenses days prior admission",
    r"glove|mask|syringe|consumable|kit|non-?medical": "non-medical expenses items not payable list consumables",
    r"at home|home treatment": "domiciliary hospitalization home health care",
    ABROAD: "outside geographical limits of India global",
    r"donor|donat|transplant": "organ donor harvesting",
    r"heart|cardiac": "cardiac conditions",
    r"tooth|teeth|root canal|dentist|cavity|braces": "dental treatment",
    r"helicopter|air ambulance|flight": "air ambulance airplane helicopter",
    r"lasik|specs|spectacle|eye power": "refractive error dioptres",
    r"\bivf\b|fertility": "sterility infertility assisted reproduction",
    r"ayurved|homeopath|homoeopath|unani|yoga": "AYUSH treatment",
    r"depress|mental|anxiety|psychiatr": "mental illness",
    r"hair": "alopecia hair fall baldness",
    r"papers|documents|submit|send the claim": "documents submitted within days claim intimation",
    r"check-?up": "health check-up preventive",
    r"how many hours|24 hours|one day|same day": "minimum period 24 consecutive hours day care treatment",
    r"accident": "accident injury",
    r"drunk|drinking|alcohol|whisky|liquor": "alcoholism intoxicating substance abuse",
    r"cancel": "cancellation refund premium",
    r"switch|port": "portability migration",
    r"complain|dispute|reject": "grievance ombudsman redressal",
}  # fmt: skip
_STOP = frozenset(
    ["a", "an", "and", "any", "are", "as", "at", "be", "been", "by", "can", "did", "do", "does", "for", "from", "get", "got", "had", "has", "have", "how", "i", "if", "in", "is", "it", "its", "me", "much", "my", "of", "on", "or", "our", "per", "so", "that", "the", "their", "them", "they", "this", "to", "us", "was", "we", "what", "when", "which", "will", "with", "would", "you", "your", "policy", "insurance", "cover", "covered", "covers", "pay", "paid", "claim", "many", "long", "there", "after", "before", "into", "am", "not", "no", "but"]
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Hit:
    clause: Clause
    score: float
    reason: str  # "match" or "linked"


def expand(question: str) -> str:
    """Policy words for everyday words in the question."""
    lowered = question.lower()
    extra = [words for pattern, words in EVERYDAY.items() if re.search(pattern, lowered)]
    extra += [t.name for t in treatments().values() if any(_has(lowered, word) for word in t.words)]
    return " ".join(extra)


def _has(text: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(word)}", text) is not None


class ClauseIndex:
    """Search over one policy. It lives in memory and is rebuilt when the policy is opened."""

    def __init__(
        self,
        clauses: Sequence[Clause],
        embedder: Embedder | None = None,
        vectors: NDArray[np.float32] | None = None,
    ) -> None:
        self.clauses = list(clauses)
        self._embedder = embedder
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE clause USING fts5(heading, body, tokenize='porter unicode61')"
        )
        self._db.executemany(
            "INSERT INTO clause(rowid, heading, body) VALUES (?, ?, ?)",
            [(c.id + 1, c.heading, c.text + extra) for c, extra in _split_words(self.clauses)],
        )
        if vectors is None and embedder:
            vectors = embedder.encode([passage(c) for c in self.clauses])
        self.vectors = vectors
        self._definitions = {
            (clause.document, name.lower()): clause.id
            for clause in self.clauses
            for name in clause.defines
        }
        # The insurance word list only makes sense where there is a policy.
        self._insurance = any(clause.kind is not Kind.PLAIN for clause in self.clauses)

    def keyword(self, question: str, expansion: str = "") -> list[int]:
        own = search_words(question)
        extra = [term for term in search_words(expansion) if term not in own]
        if not own and not extra:
            return []
        scores: dict[int, float] = {}
        for terms, weight in ((own, 1.0), (extra, 0.6)):
            if not terms:
                continue
            query = " OR ".join(f'"{term}"' for term in terms)
            for rowid, score in self._db.execute(
                "SELECT rowid, bm25(clause, 2.0, 1.0) FROM clause WHERE clause MATCH ?"
                " ORDER BY 2 LIMIT 80",
                (query,),
            ):
                scores[rowid - 1] = scores.get(rowid - 1, 0.0) - weight * score
        return sorted(scores, key=lambda i: -scores[i])

    def meaning(self, question: str) -> list[int]:
        if self._embedder is None or self.vectors is None:
            return []
        similarity = self.vectors @ self._embedder.encode([question])[0]
        return [int(i) for i in np.argsort(-similarity)]

    def search(
        self,
        question: str,
        limit: int = 8,
        earlier: str = "",
        only: Collection[str] = (),
        terms: str = "",
    ) -> list[Hit]:
        """The best clauses first. `only` holds the ids of the documents to look in; empty is all.
        `terms` are the policy's own words for the question, as the language model guessed them.

        After an earlier question we search twice, with it and without it, and add the scores. No
        rule has to guess whether "Singapore too?" builds on it. A clause that fits the whole
        conversation wins, and a complete question still finds its own clause.
        """
        scores = self._scores(question, terms)
        if earlier:
            for clause_id, score in self._scores(f"{earlier} {question}").items():
                scores[clause_id] = scores.get(clause_id, 0.0) + score
        if only:
            scores = {i: s for i, s in scores.items() if self.clauses[i].document in only}
        best = sorted(scores, key=lambda i: -scores[i])[:limit]
        return [Hit(self.clauses[i], scores[i], "match") for i in best]

    def _scores(self, question: str, terms: str = "") -> dict[int, float]:
        ranked = [
            (self.keyword(question, expand(question) if self._insurance else ""), 1.0),
            (self.meaning(question), MEANING),
        ]
        if terms:  # a guess, so it counts half
            ranked.append((self.keyword(terms), 0.5))
        scores: dict[int, float] = {}
        for ranking, trust in ranked:
            for rank, clause_id in enumerate(ranking):
                scores[clause_id] = scores.get(clause_id, 0.0) + trust / (RANK_OFFSET + rank)
        for clause_id in self._with_a_figure(question):
            scores[clause_id] = scores.get(clause_id, 0.0) + FIGURE
        return {i: score * _weight(self.clauses[i], question) for i, score in scores.items()}

    def _with_a_figure(self, question: str) -> Iterator[int]:
        """ "How much for the ambulance?" needs the row with the ambulance and its limit. It counts for
        each word of the question that few clauses hold."""
        if not _HOW_MUCH.search(question):
            return
        texts = [clause.text.lower() for clause in self.clauses]
        for word in search_words(question):
            have = [n for n, text in enumerate(texts) if len(word) > 4 and _has(text, word)]
            if len(have) <= 12:
                yield from (n for n in have if _MONEY.search(texts[n]))

    def with_links(self, hits: Sequence[Hit], limit: int = 4) -> list[Hit]:
        """Add clauses that the strongest hits point to, and definitions of the terms they use."""
        have = {hit.clause.id for hit in hits}
        added: list[Hit] = []
        for hit in hits[:4]:
            defined = [
                clause_id
                for (document, name), clause_id in self._definitions.items()
                if document == hit.clause.document
                and len(name) > 8
                and name in hit.clause.text.lower()
                and name not in _COMMON
            ]
            for clause_id in [*hit.clause.links, *defined[:2]]:
                if clause_id not in have and self.clauses[clause_id].kind is not Kind.ANNEXURE:
                    have.add(clause_id)
                    added.append(Hit(self.clauses[clause_id], hit.score / 2, "linked"))
        return [*hits, *added[:limit]]


_COMMON = frozenset(
    [
        "insured person",
        "sum insured",
        "policy schedule",
        "policy period",
        "policy year",
        "hospital",
        "hospitalization",
        "hospitalisation",
        "medical expenses",
        "medical practitioner",
        "company",
    ]
)


def _split_words(clauses: Sequence[Clause]) -> Iterator[tuple[Clause, str]]:
    """With each clause, the two halves of words that ran together in the file. "Ambulanceservice" was
    never found by "ambulance". Both halves must be words of the same document."""
    words = [re.findall(r"[a-z]+", clause.text.lower()) for clause in clauses]
    count = Counter(word for row in words for word in row)
    known = {word for word, times in count.items() if times > 1 and len(word) > 3}
    halves: dict[str, str] = {}
    for word in count:
        if len(word) > 10 and count[word] < 3:
            cuts = [n for n in range(4, len(word) - 3) if {word[:n], word[n:]} <= known]
            if cuts:
                halves[word] = f" {word[: cuts[-1]]} {word[cuts[-1] :]}"
    for clause, row in zip(clauses, words, strict=True):
        yield clause, "".join(halves[word] for word in dict.fromkeys(row) if word in halves)


def passage(clause: Clause) -> str:
    """What the meaning model reads. The headings above a clause are the same for all its
    neighbours, so they make the vectors alike. Keyword search still uses them."""
    return clause.text


def search_words(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return list(dict.fromkeys(w for w in words if w not in _STOP and (len(w) > 1 or w.isdigit())))


def _weight(clause: Clause, question: str) -> float:
    """Address lists and contents rarely answer anything. Definitions seldom come first."""
    lowered = question.lower()
    if clause.kind is Kind.ANNEXURE:
        return 1.0 if re.search(r"ombudsman|annexure|list|glove|consumable", lowered) else 0.5
    if clause.kind is Kind.DEFINITION:
        return 1.0 if re.search(r"\bmean|definition|what is (?:a|an|the)\b", lowered) else 0.6
    return 1.0


BUDGET = 10_000  # characters of evidence for one answer
FIRST = 10  # best clauses, which come before the clauses they point to
DEPTH = 24  # clauses that may fill the room which the best ones leave
SHORT = 3000  # characters; a document up to this size is always shown to the model as a whole


def _cost(clause: Clause) -> int:
    return len(clause.text) + len(clause.heading) + 20


def pack(hits: Sequence[Hit], budget: int = BUDGET) -> list[Clause]:
    """Choose whole clauses up to a size in characters, and put them in document order."""
    chosen: list[Clause] = []
    size = 0
    for hit in hits:
        cost = _cost(hit.clause)
        if size + cost <= budget:
            chosen.append(hit.clause)
            size += cost
    return sorted(chosen, key=lambda clause: clause.id)


@dataclass(frozen=True, slots=True)
class Found:
    hits: list[Hit]  # best first, then the clauses they point to
    clauses: list[Clause]  # those that fit into the size limit, in document order


def evidence_for(
    index: ClauseIndex,
    question: str,
    earlier: str = "",
    only: Collection[str] = (),
    budget: int = BUDGET,
    terms: str = "",
) -> Found:
    """The whole search: best clauses, then what they point to, inside the size limit. A few short
    documents are handed over whole, because searching could only lose something."""
    ranked = index.search(question, DEPTH, earlier, only, terms)
    hits = index.with_links(ranked[:FIRST])
    have = {hit.clause.id for hit in hits}
    hits += [hit for hit in ranked[FIRST:] if hit.clause.id not in have]
    asked = [c for c in index.clauses if not only or c.document in only]
    size: dict[str, int] = {}
    for clause in asked:
        size[clause.document] = size.get(clause.document, 0) + _cost(clause)
    if sum(size.values()) <= budget:
        return Found(hits, asked)
    # A bill or a schedule beside a long policy: its few lines would never win a place by rank.
    short = {key for key, cost in size.items() if cost <= SHORT}
    room = budget - sum(size[key] for key in short)
    if short and room >= budget // 2:
        always = [c for c in asked if c.document in short]
        others = [hit for hit in hits if hit.clause.document not in short]
        return Found(hits, [*always, *pack(others, room)])
    return Found(hits, pack(hits, budget))
