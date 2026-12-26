"""Cut a policy into clauses at its own numbering, and link the clauses to each other.

Policies mix numbering styles freely: "C.", "I.", "1.", "1.1", "Def. 24.", "(a)", "ii)". A style is
the kind of marker together with its punctuation and its look. When a style that is already open
appears again, the text has moved back to that level. A new style opens a level below.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from claimulator.documents.model import Document, Line

MAX_CLAUSE = 1800  # characters, about 450 tokens
LEAD = 260  # characters of the parent's opening words kept with each child


class Kind(StrEnum):
    DEFINITION = "definition"
    WAITING = "waiting"
    EXCLUSION = "exclusion"
    BENEFIT = "benefit"
    CONDITION = "condition"
    ANNEXURE = "annexure"
    OTHER = "other"
    PLAIN = "plain"  # not from a policy, so none of the insurance rules apply to it


@dataclass(frozen=True, slots=True)
class Clause:
    id: int
    label: str  # the policy's own number, such as "3.2" or "Def. 24"
    title: str
    path: tuple[str, ...]  # headings above this clause
    lead: str  # opening words of the parent, which a list item needs to make sense
    kind: Kind
    start: int
    end: int
    page: int
    text: str
    links: tuple[int, ...] = ()  # numbered references and exclusion codes
    defines: tuple[str, ...] = ()
    document: str = ""  # the id of the document it stands in
    columns: tuple[str, ...] = ()  # titles of a table that began in an earlier clause

    @property
    def optional(self) -> bool:
        """True for a benefit that counts only when the person's schedule lists it."""
        if self.kind is Kind.PLAIN:
            return False
        return self._called_optional or bool(_OPTED.search(self.text))

    @property
    def _called_optional(self) -> bool:
        listed = any(_OPTIONAL.search(title) for title in (*self.path, self.name))
        return listed or bool(_ONLY_FOR.search(self.name))

    @property
    def optional_name(self) -> str:
        """If only the text says "this optional cover", the title above it may be of its neighbour."""
        if self.label and self._called_optional:
            return self.name
        return f"the optional cover on page {self.page}"

    @property
    def heading(self) -> str:
        return " › ".join([*self.path, self.name])

    @property
    def name(self) -> str:
        return " ".join(part for part in (self.label, self.title) if part)


@dataclass(slots=True)
class _Marker:
    style: tuple[str, ...]
    label: str
    ordinal: int
    decimal: tuple[int, ...] = ()
    options: tuple[tuple[tuple[str, ...], int], ...] = ()
    size: float = 0.0


@dataclass(slots=True)
class _Node:
    label: str
    title: str
    start: int
    page: int
    marker: _Marker
    strong: bool
    end: int = 0
    named: bool = False  # an item such as "G. Air Ambulance", which names a benefit
    children: list["_Node"] = field(default_factory=list)


# "3.2 Optional Benefits", "Section V ADD ON COVERS", "4 Unlimited Restore (Add on)"
_OPTIONAL = re.compile(
    r"^(?:section\s+)?(?:(?:\w[\d.]*|[IVX]+\.?)\s+)?(?:optional\s+(?:co|be)|add[-\s]?on\b)"
    r"|\((?:optional|if opted|add[-\s]?on)\b",
    re.IGNORECASE,
)
# "Worldwide Emergency Cover (Applicable only for ProHealth Select (A))"
_ONLY_FOR = re.compile(
    r"\(\s*(?i:(?:applicable|available|valid)\s+)?(?i:only)\s+(?i:for|under|in|with|to)\s+(?i:the\s+)?[A-Z]"
)
_OPTED = re.compile(
    r"\b(?:if|by choosing|on opting for|on availing)\s+this\s+optional\s+(?:cover|benefit)"
    r"|\bthis\s+optional\s+(?:cover|benefit),?\s+(?:if\s+opted|allows|provides|gives|waives|removes)\b"
    r"|\bif\s+(?:you\s+avail\s+)?this\s+(?:benefit|cover|option|add-?\s?on)(?:\s+is\s+(?:in\s+force|opted)|\s+by\b|,)"
    r"|\bon\s+payment\s+of\s+(?:an?\s+|the\s+|necessary\s+)*additional\s+premium",
    re.IGNORECASE,
)
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50}
_SECTION = re.compile(
    r"(?P<word>section|part|chapter|annexure|appendix|schedule)\s*[-–]?\s*"
    r"(?P<value>[A-Z]|[IVX]+|\d{1,2})\b[\s.:\-–)]*",
    re.IGNORECASE,
)
# The regulator's lists of unpaid items: "List I – Items for which coverage is not available".
_LIST = re.compile(r"List\s*[-–]?\s*(?P<value>[IVX]{1,3}|[1-4])\s*[-–—:.]\s*(?=[A-Z].{8,120}$)")
_QUOTED = re.compile(  # “Room rent” means the amount charged ...
    r"[“\"][A-Z][^”\"]{2,70}[”\"](?:\s*(?:/|or|and)\s*[“\"][^”\"]{2,70}[”\"])*\s*(?:\([^)]{1,40}\)\s*)?"
    r"(?:shall\s+)?(?:means?|refers?|includes?)\b"
)
_NAMED = re.compile(r"(?:[a-z][.)]\s)?[A-Z][\w/&()'’ –-]{3,60}:")  # "Air Ambulance: we pay ..."
_DEFINITION = re.compile(r"Def(?:inition)?\.?\s*(\d{1,3})\s*[.:]?\s+")
_DECIMAL = re.compile(  # "5.1.3. 30-day waiting period" is item 5.1.3 and not 5.1.3.30
    r"(\d{1,2}(?:\s?\.\s?\d{1,2}(?!\d|[- ]?(?:day|month|year|hour))){1,3})\.?\s*(?=\D|\d+[- ]?"
    r"(?:day|month|year|hour))(\(([a-z])\))?",
    re.IGNORECASE,
)
_SIMPLE = re.compile(
    r"(?P<open>[(\[]?)(?P<value>\d{1,2}|[A-Za-z]|[ivxIVX]{2,5})(?P<close>[.)\]]+)\s*"
)
_REFERENCE = re.compile(
    r"\b(?:sections?|clauses?|articles?|benefits?|covers?|points?|def\.?|definitions?|annexures?)"
    r"\s*[-–]?\s*((?:[A-Z][.\-– ]{0,2})?(?:\d{1,2}(?:\.\d{1,2})*|[IVX]{1,4}\b)(?:\s?\([a-z]{1,4}\))*"
    r"|[A-Z]\b(?![a-z]))",
    re.IGNORECASE,
)
_CODE = re.compile(r"\bExc?e?l\.?\s?-?\s?(\d{2})\b", re.IGNORECASE)
# A bold line such as "Note" explains the item above it. It does not end that item.
_REMARK = re.compile(
    r"(?:note|illustration|examples?|explanation|special conditions?|conditions?|year \d)\b",
    re.IGNORECASE,
)
_CONTENTS = re.compile(r"(?:\.{4,}|\||\s)\s*\d{1,3}$")


def cut(document: Document, plain: bool = False) -> list[Clause]:
    """`plain` is for a document that is no policy: no clause of it is an exclusion or a benefit."""
    lines = list(_useful_lines(document))
    roots = _tree(lines, len(document.text), plain)
    clauses: list[Clause] = []
    for root in roots:
        _emit(document, root, (), "", None, clauses)
    title = clauses[0].text[:60] if clauses else ""
    return [
        replace(
            clause,
            document=document.id,
            kind=Kind.PLAIN if plain else clause.kind,
            # The opening of a letter is no introduction to its paragraphs.
            lead="" if plain and clause.lead[:60] == title else clause.lead,
        )
        for clause in _with_columns(_link(clauses))
    ]


def _useful_lines(document: Document) -> Iterator[Line]:
    """Skip tables of contents, whose lines look like headings but hold no rules."""
    by_page: dict[int, list[Line]] = {}
    for line in document.lines():
        by_page.setdefault(line.page, []).append(line)
    for page, lines in by_page.items():
        ends = sum(1 for line in lines if _CONTENTS.search(line.text))
        if page <= 6 and len(lines) >= 8 and ends > 0.6 * len(lines):
            continue
        yield from lines


def _roman(value: str) -> int:
    total = 0
    digits = [_ROMAN[char] for char in value.lower()]
    for here, after in zip(digits, [*digits[1:], 0], strict=True):
        total += -here if here < after else here
    return total


def _read_marker(line: Line, body: float) -> tuple[_Marker, int] | None:
    """The numbering at the start of a line, and where the text after it begins."""
    text = line.text
    look = "bold" if line.bold else "plain"
    size = str(round(line.size)) if line.size > body + 0.6 else ""
    if match := _SECTION.match(text):
        rest = text[match.end() :]
        strong = line.bold or match["word"].isupper()
        if match["word"].lower() in (
            "annexure",
            "appendix",
        ):  # often in plain type, on its own line
            strong = strong or bool(re.match(r"\s*(?:$|[-–—:.])", text[match.end("value") :]))
        if strong and match["value"].isupper() | match["value"].isdigit() and len(rest) < 120:
            word = match["word"].lower()
            value = match["value"].upper()
            label = f"{match['word'].title()} {value}"
            return _Marker(("section", word), label, 0), match.end()
    if match := _LIST.match(text.replace(" | [merged]", "")):
        return _Marker(("heading", "list"), f"List {match['value']}", 0), match.end()
    if _QUOTED.match(text):
        return _Marker(("definition", "quoted"), "", 1), 0
    if match := _DEFINITION.match(text):
        return _Marker(("definition",), f"Def. {match[1]}", int(match[1])), match.end()
    row = " | " in text
    if row and not re.match(r"\d{1,2}(?:\.\d{1,2})+\.?\s?(?:\([a-z]\))?\s\|", text):
        return None
    if match := _DECIMAL.match(text):
        parts = tuple(int(p) for p in re.split(r"\s?\.\s?", match[1]))
        after = text[match.end() :].lstrip(" |")
        starts_text = (
            after[:1].isupper()
            or after[:1] in "“\"'‘"
            or line.bold
            or re.match(r"\d+[- ]?(?:day|month|year|hour)", after, re.IGNORECASE)
        )
        if starts_text and not re.match(r"(?:lakhs?|crores?|%)", after, re.IGNORECASE):
            label = ".".join(map(str, parts)) + (match[2] or "")
            return _Marker(("decimal", str(len(parts))), label, parts[-1], parts), match.end()
    if match := _SIMPLE.match(text):
        value, shape = match["value"], match["open"] + match["close"][:1]
        if match.end() == len(text) and len(value) > 3:
            return None
        options: list[tuple[tuple[str, ...], int]] = []
        case = "upper" if value.isupper() else "lower"
        if line.bold and _capitals(text[match.end() :]):  # a main heading, however it is dotted
            shape, look, size = "", "capitals", ""
        if value.isdigit():
            options.append((("number", shape, look, size), int(value)))
        else:
            if len(value) == 1:
                options.append((("letter", case, shape, look, size), ord(value.lower()) - 96))
            if set(value.lower()) <= set(_ROMAN):
                options.append((("roman", case, shape, look, size), _roman(value)))
        if options:
            label = text[: match.end()].strip().rstrip(".")
            style, ordinal = options[0]
            return _Marker(style, label, ordinal, options=tuple(options)), match.end()
    return None


def _capitals(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    return len(letters) > 3 and sum(char.isupper() for char in letters) > 0.8 * len(letters)


def _tree(lines: list[Line], length: int, plain: bool = False) -> list[_Node]:
    sizes = sorted(line.size for line in lines for _ in range(len(line.text)))
    body = sizes[len(sizes) // 2] if sizes else 0.0
    roots = [_Node("", "", 0, lines[0].page if lines else 1, _Marker(("root",), "", 0), True)]
    stack = [roots[0]]
    heading_open = False
    counts: list[_Marker] = []  # the last number of each open list "1.", "2.", ...

    for line in lines:
        found = _read_marker(line, body)
        text = line.text
        strong = line.bold or line.size > body + 0.6
        if found is None:
            short = (
                strong
                and len(text) < 100
                and not line.table
                and re.search(r"[A-Za-z]{3}", text)
                and text[0].isupper()  # "coverage" is the end of a sentence
                and not re.search(r"[a-z][.;]\s+[A-Z]", text)  # two sentences are no heading
                and not re.match(r"(?:Code\b|Excl)", text)
            )
            if heading_open and strong and not line.table and len(stack[-1].title) < 140:
                stack[-1].title += " " + text  # a heading that runs over two lines
                continue
            if not short:
                heading_open = False
                continue
            big = line.size > body + 0.6
            marker = _Marker(
                ("heading", str(round(line.size)) if big else ""), "", 0, size=line.size
            )
            offset = 0
        else:
            marker, offset = found
            marker.size = line.size
            if not _place(stack, marker, strong) and not (
                plain and _next_section(stack, marker, counts)
            ):
                heading_open = False
                continue
            if marker.style[:2] == ("number", "."):
                counts = [*counts[: _goes_on(marker, counts)], marker]
        if found is None:
            remark = bool(_REMARK.match(text)) or text.rstrip().endswith(":")
            while len(stack) > 1 and (
                stack[-1].marker.style == marker.style
                or not (stack[-1].strong or (remark and stack[-1].named))
                or (marker.style[1] and stack[-1].marker.style[0] != "section")
            ):
                stack.pop()
        node = _Node(
            marker.label, _title(text[offset:], strong), line.start, line.page, marker, strong
        )
        node.named = (
            bool(marker.decimal)
            or marker.style[:2] in (("letter", "upper"), ("definition", "quoted"))
            or (marker.style[0] == "number" and bool(_NAMED.match(text[offset:])))
        )
        stack[-1].children.append(node)
        stack.append(node)
        if plain and (inner := _FIRST_PART.match(text, offset)):  # "5. (1) Every tenancy ..."
            part = _read_marker(replace(line, text=text[inner.start(1) :]), body)
            if part:
                node.title, start = "", line.start + inner.start(1)
                title = _title(text[inner.start(1) + part[1] :], strong)
                stack.append(_Node(part[0].label, title, start, line.page, part[0], strong))
                node.children.append(stack[-1])
        # A heading may run over two lines, but not past its own full stop.
        heading_open = strong and not re.search(r"[A-Za-z)]{2}[.:]$", text.strip())
    _close(roots, length)
    return roots


_FIRST_PART = re.compile(r"\s*(\((?:1|a|i)\)\s)")


def _goes_on(marker: _Marker, counts: list[_Marker]) -> int:
    """Which of the open lists this number continues. The number of lists if it is none of them."""
    for index in range(len(counts) - 1, -1, -1):
        last = counts[index]
        if last.style == marker.style and 0 < marker.ordinal - last.ordinal <= 3:
            return index
    return len(counts)


def _next_section(stack: list[_Node], marker: _Marker, counts: list[_Marker]) -> bool:
    """The sections of a law or a contract count on through its chapters: chapter I ends with
    section 3, and chapter II begins with section 4."""
    if _goes_on(marker, counts) == len(counts):
        return False
    while len(stack) > 1 and stack[-1].marker.style[0] not in ("section", "heading"):
        stack.pop()
    return True


def _plain(style: tuple[str, ...]) -> tuple[str, ...]:
    """The style without its bold or plain look."""
    return tuple(part for part in style if part not in ("bold", "plain"))


def _below(style: tuple[str, ...], parent: tuple[str, ...]) -> bool:
    """True for "a)" or "i." right after "9.": such a list belongs to the number, bold or not."""
    return style[0] in ("letter", "roman") and style[1] == "lower" and parent[0] == "number"


def _place_decimal(stack: list[_Node], marker: _Marker) -> None:
    """Pop the stack to the level of a number such as 4.1.2."""
    parent = marker.decimal[:-1]
    for depth in range(len(stack) - 1, 0, -1):
        open_marker = stack[depth].marker
        if len(open_marker.decimal) == len(marker.decimal) and open_marker.decimal[:-1] == parent:
            del stack[depth:]
            return
    for depth in range(len(stack) - 1, 0, -1):
        open_marker = stack[depth].marker
        if open_marker.decimal == parent or (
            len(parent) == 1
            and open_marker.style[0] == "number"
            and open_marker.ordinal == parent[0]
        ):
            del stack[depth + 1 :]
            return
    for depth in range(len(stack) - 1, 0, -1):
        if len(stack[depth].marker.decimal) >= len(marker.decimal):
            del stack[depth:]
            return
    while len(stack) > 1 and stack[-1].marker.style[0] not in ("section", "heading"):
        stack.pop()


def _place_quoted(stack: list[_Node]) -> bool:
    """A quoted definition starts a new clause, but only in the part that holds the definitions."""
    for depth in range(len(stack) - 1, 0, -1):
        if stack[depth].marker.style == ("definition", "quoted"):
            del stack[depth:]
            return True
        heading = stack[depth].strong or stack[depth].marker.style[0] == "section"
        if heading and "definition" in stack[depth].title.lower():
            del stack[depth + 1 :]
            return True
    return False


def _place(stack: list[_Node], marker: _Marker, strong: bool) -> bool:
    """Pop the stack to where the marker belongs. False if it is not a believable marker."""
    top = marker.style[0] == "section"
    if top or marker.style == ("heading", "list"):
        while len(stack) > 1 and (top or stack[-1].marker.style[0] != "section"):
            stack.pop()
        return True
    if marker.style == ("definition", "quoted"):
        return _place_quoted(stack)
    if marker.decimal:
        _place_decimal(stack, marker)
        return True

    options = marker.options or ((marker.style, marker.ordinal),)
    if _resume(stack, options, marker):
        return True
    for depth in range(len(stack) - 1, 0, -1):
        for style, ordinal in options:
            other = stack[depth].marker
            restart = strong and ordinal == 1 and not any(n.marker.decimal for n in stack[depth:])
            if other.style == style and (0 < ordinal - other.ordinal <= 3 or restart):
                marker.style, marker.ordinal = style, ordinal
                del stack[depth:]
                return True
    # Some items of a list are bold and others are not. The next number still continues the list.
    for depth in range(len(stack) - 1, 0, -1):
        for style, ordinal in options:
            other = stack[depth].marker
            if _plain(other.style) == _plain(style) and ordinal == other.ordinal + 1:
                marker.style, marker.ordinal = style, ordinal
                del stack[depth:]
                return True
    for style, ordinal in sorted(options, key=lambda option: option[1]):
        if ordinal == 1 or strong:
            marker.style, marker.ordinal = style, ordinal
            if ordinal == 1 and _below(style, stack[-1].marker.style):
                return True
            if strong:  # a bold heading never belongs under an unbold item or a smaller heading
                while len(stack) > 1 and (
                    not stack[-1].strong
                    or (
                        stack[-1].marker.style[0] == "heading"
                        and stack[-1].marker.size <= marker.size
                    )
                    or (
                        "capitals" in style
                        and "capitals" not in stack[-1].marker.style
                        and stack[-1].marker.style[0] != "section"
                    )
                ):
                    stack.pop()
            return True
    return False


def _resume(
    stack: list[_Node], options: Sequence[tuple[tuple[str, ...], int]], marker: _Marker
) -> bool:
    """Continue a list of capital letters that a heading inside one of its items interrupted."""
    for style, ordinal in options:
        if style[:2] != ("letter", "upper"):
            continue
        for depth in range(len(stack) - 1, -1, -1):
            letters = [c for c in stack[depth].children if _plain(c.marker.style) == _plain(style)]
            if letters and ordinal == letters[-1].marker.ordinal + 1:
                marker.style, marker.ordinal = style, ordinal
                del stack[depth + 1 :]
                return True
    return False


def _title(text: str, strong: bool) -> str:
    text = re.sub(r"^[a-z][.)]\s(?=[A-Z])", "", text.strip(" |:-–"))  # "8. a. Cumulative Bonus"
    cut_at = re.search(r"\s(?:means|mean|refers to|is defined)\b|:|\s\|\s|[.;]\s", text)
    if cut_at and cut_at.start() > 2 and (not strong or cut_at.start() > 8):
        text = text[: cut_at.start()]
    elif not strong and len(text) > 70:
        text = text[:70].rsplit(" ", 1)[0] + "…"
    return text.strip(" |:-–")


def _close(nodes: list[_Node], end: int) -> None:
    for index, node in enumerate(nodes):
        node.end = nodes[index + 1].start if index + 1 < len(nodes) else end
        _close(node.children, node.end)


def _kind(names: list[str], text: str) -> Kind:
    trail = " ".join(names).lower()
    if re.search(r"non medical item|ombudsman", trail) or any(
        re.match(r"\W*annexure", name, re.IGNORECASE) for name in names
    ):
        return Kind.ANNEXURE
    if re.search(r"waiting period", trail) or re.search(r"Excl?0[123]\b", " ".join(names)):
        return Kind.WAITING
    if re.search(r"exclu(?!ding)|not (?:covered|cover|payable)", trail):
        return Kind.EXCLUSION
    if "definition" in trail or re.search(r"\bdef\. \d", trail):
        return Kind.DEFINITION
    if re.search(r"condition|terms|claim|grievance|procedure", trail):
        return Kind.CONDITION
    if re.search(
        r"cover|benefit|hospitali[sz]ation|treatment|expense|limit", trail + text[:200].lower()
    ):
        return Kind.BENEFIT
    return Kind.OTHER


def _emit(
    document: Document,
    node: _Node,
    path: tuple[str, ...],
    lead: str,
    inherited: Kind | None,
    out: list[Clause],
) -> None:
    name = " ".join(part for part in (node.label, node.title) if part)
    kind = _kind([*path, name], document.text[node.start : node.end])
    if inherited is not None and inherited in (Kind.ANNEXURE, Kind.DEFINITION):
        kind = inherited
    root = node.marker.style == ("root",)
    alone = [_stands_alone(child) for child in node.children]
    split = bool(node.children) and (root or node.end - node.start > MAX_CLAUSE or any(alone))
    children = node.children
    own_end = node.children[0].start if split else node.end
    if split and not root:  # short list items stay with the words that introduce them
        for index, child in enumerate(children):
            if child.strong or alone[index] or child.end - node.start > MAX_CLAUSE:
                children = children[index:]
                break
            own_end = child.end
    own = document.text[node.start : own_end].strip()
    marker = document.text[node.start : own_end]
    has_body = len(own) > len(name) + 12
    if own and (has_body or not split):
        shift = len(marker) - len(marker.lstrip())
        for start, end in _pieces(document.text, node.start + shift, own_end):
            text = document.text[start:end].strip()
            if len(text) < 3:
                continue
            defined = _defined_name(text, node, kind)
            out.append(
                Clause(
                    len(out), node.label, node.title, path, lead, kind, start, start + len(text),
                    document.page_at(start), text, (), (defined,) if defined else (),
                )
            )  # fmt: skip
    if split:
        below = own[len(node.label) :].strip()[:LEAD] if has_body else ""
        # The start of a sentence is no heading. The words are passed on as the lead instead.
        heading = name and not node.title.endswith("…")
        for child in _packed(children):
            _emit(document, child, (*path, name) if heading else path, below, kind, out)


def _stands_alone(node: _Node) -> bool:
    """A benefit with its own name gets its own clause. A bare name in a list does not."""
    return node.named and node.end - node.start > len(node.title) + 40


def _packed(children: list[_Node]) -> Iterator[_Node]:
    """Join runs of short list items, so that a list is not scattered over many clauses."""
    run: _Node | None = None
    for child in children:
        joinable = (
            not child.strong
            and child.marker.style[0] in ("letter", "roman", "number")
            and not _stands_alone(child)
        )
        if joinable and run and child.end - run.start <= MAX_CLAUSE // 2:
            run.end = child.end
            run.children = []
            continue
        if run:
            yield run
        run = child if joinable else None
        if not joinable:
            yield child
    if run:
        yield run


def _pieces(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Cut an over-long clause at line ends. Nothing is dropped."""
    while end - start > MAX_CLAUSE * 1.3:
        at = text.rfind("\n", start + MAX_CLAUSE // 2, start + MAX_CLAUSE)
        if at == -1:
            at = text.rfind(" ", start + MAX_CLAUSE // 2, start + MAX_CLAUSE)
        if at == -1:
            at = start + MAX_CLAUSE
        yield start, at
        start = at + 1
    yield start, end


_DEFINED = re.compile(
    r"^[\s\d.()A-Za-z]{0,9}?\s*[“\"']?(?P<name>[A-Z][A-Za-z/&()\- ’'.]{2,70}?)[”\"']?\s*"
    r"(?:\([^)]{1,40}\)\s*)?[:\-–]?\s*(?:means|mean|refers? to|shall mean|is defined as|is a|is an)\b"
)


def _defined_name(text: str, node: _Node, kind: Kind) -> str:
    if kind is not Kind.DEFINITION:
        return ""
    after = text[len(node.label) :].lstrip(" .:-–)") if node.label else text
    match = _DEFINED.match(after.replace("\n", " "))
    name = match["name"] if match else node.title
    return re.sub(r"\s+", " ", name).strip(" .:-–’'") if 2 < len(name) < 75 else ""


def codes(text: str) -> set[str]:
    return {f"Excl{number}" for number in _CODE.findall(text)}


def _compact(label: str) -> str:
    return re.sub(
        r"[^A-Z0-9()]", "", re.sub(r"(?i)^(section|def\.?|annexure)\s*", "", label).upper()
    )


def _link(clauses: list[Clause]) -> list[Clause]:
    """Resolve references. A reference is kept only when exactly one best target exists."""
    by_label: dict[str, list[int]] = {}
    by_code: dict[str, list[int]] = {}
    for clause in clauses:
        if clause.label:
            by_label.setdefault(_compact(clause.label), []).append(clause.id)
        for code in codes(clause.name) or codes(clause.text[:200]):
            by_code.setdefault(code, []).append(clause.id)
    linked = []
    for clause in clauses:
        targets: list[int] = []
        for match in _REFERENCE.finditer(clause.text):
            targets += _resolve(match[1], clause, clauses, by_label)
        for code in sorted(codes(clause.text)):
            targets += by_code.get(code, [])[:2]
        unique = tuple(dict.fromkeys(t for t in targets if t != clause.id))[:8]
        linked.append(
            Clause(
                clause.id, clause.label, clause.title, clause.path, clause.lead, clause.kind,
                clause.start, clause.end, clause.page, clause.text, unique, clause.defines,
                columns=clause.columns,
            )
        )  # fmt: skip
    return linked


# The first cell of a row that names the columns: "Sr. No", "Sum Insured", "Plan".
_TITLES = re.compile(
    r"^(?:s[rli]?\.? ?no\.?|plans?|cases?|years?|(?:type|name|category) of .{3,30}|particulars|age.{0,20}"
    r"|(?:base |basic |annual )?sum insured.{0,24}|benefits?|description|items?|surger\w+.{0,30}"
    r"|(?:plan|product|benefit) name|claim free year)$",
    re.IGNORECASE,
)


def cells_of(row: str) -> list[str]:
    return [re.sub(r"\[(?:blank|merged)\]", "", cell).strip() for cell in row.split("|")]


def names_columns(cells: Sequence[str]) -> bool:
    first = next((cell for cell in cells if cell), "")
    return len(cells) > 1 and bool(_TITLES.match(first))


def _with_columns(clauses: list[Clause]) -> list[Clause]:
    """A long table is cut into several clauses, and only the first holds the titles. Without them,
    "Not available | Not available | 5%" does not say which plan gets the 5%."""
    out: list[Clause] = []
    titles: tuple[str, ...] = ()
    end = 0
    for clause in clauses:
        rows = [cells_of(line) for line in clause.text.split("\n") if " |" in line]
        goes_on = clause.start - end < 400  # nothing but a page margin lies between
        if not rows:
            if not goes_on or len(clause.text) > 400:
                titles = ()
        elif titles and goes_on and not names_columns(rows[0]) and len(rows[0]) == len(titles):
            clause = replace(clause, columns=titles)
        for row in rows:
            if names_columns(row):
                titles = tuple(row)
            elif len(row) != len(titles) and len(row) > 2:
                titles = ()
        end = clause.end
        out.append(clause)
    return out


def _resolve(
    reference: str, source: Clause, clauses: list[Clause], by_label: dict[str, list[int]]
) -> list[int]:
    wanted = _compact(reference)
    while wanted:
        found = by_label.get(wanted)
        if not found and re.match(r"[A-Z]\d", wanted):  # "B-2.4" is item 2.4 of section B
            section, wanted_inner = wanted[0], wanted[1:]
            found = [
                i
                for i in by_label.get(wanted_inner, [])
                if any(re.search(rf"\b{section}\b", part[:12]) for part in clauses[i].path[:1])
            ] or by_label.get(section)
        if found:
            same = [i for i in found if clauses[i].path[:1] == source.path[:1]]
            pool = same or found
            return [min(pool, key=lambda i: abs(i - source.id))] if len(pool) <= 3 or same else []
        shorter = re.sub(r"\([A-Z]+\)$", "", wanted)
        if shorter == wanted:
            return []
        wanted = shorter
    return []
