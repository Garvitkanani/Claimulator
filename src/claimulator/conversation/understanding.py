"""Work out what a message means, with fixed rules."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from claimulator.dates import read_duration
from claimulator.knowledge.terms import find_treatment
from claimulator.money import AMOUNT, parse_amount
from claimulator.reasoning.calculator import Head
from claimulator.reasoning.claim import UNSURE
from claimulator.reasoning.personal import time_covered
from claimulator.retrieval.search import ABROAD, search_words


@dataclass(frozen=True, slots=True)
class Meaning:
    """What a message wants. "ask" is a question, "write" a longer text, "compute" a sum."""

    kind: str  # "chat", "cover", "claim", "ask", "write", "compare" or "compute"
    treatment: str | None = None
    form: str = ""  # for "write": "summary", "table", "list" or "letter"
    again: bool = False  # the message is about our last reply


_GREETING = re.compile(
    r"^\W*(hi|hello|hey|namaste|thanks?|thank you|ok(?:ay)?|good (?:morning|evening)|bye|great|cool|nice"
    r"|perfect|got it)\b(?:\W+(?:there|a lot|so much|very much|you|that helps?))*\W*$",
    re.I,
)
_ABOUT_US = re.compile(
    r"^\W*(?:what can you do|who are you|what are you|help|how does this work|how do you work)\W*$",
    re.I,
)
_CLAIM = re.compile(
    r"\b(?:simulate|estimate)\b|\bcalculate (?:a|my|the) claim\b"
    r"|\bmy (?:hospital )?bill\b.*\d|\bbill (?:is|was|of)\b.*\d|\bbill\s*:?\s*(?:₹|rs\.?)?\s*\d"
    r"|\bbill\b.*\bhow much\b.*\b(?:pay|get|receive|give)|\bhow much\b.*\b(?:pay|get|receive|give)\b.*\bbill\b"
    r"|\bhow much (?:of|from)\b.*\bbill\b|\b(?:claim|get back) (?:for|from|on) (?:this|the|my) bill\b"
    r"|\bhow much\b.*\b(?:insur\w+|policy|they|it)\b.*\bpay\b.*\b(?:this|the bill|my claim|of it)\b"
    r"|\b(?:what|how much) (?:will|would|do|can) i (?:get|receive)(?: back)?\W*$",
    re.I,
)
# With a bill in the chat this asks for a claim. Without one it asks about the policy: "Will gloves
# in my bill be paid?"
_THIS_BILL = re.compile(
    r"\b(?:this|the|my) (?:hospital )?bill\b(?: (?!not\b)\w+){0,4} (?:paid|covered|reimbursed)\b"
    r"|\b(?:pay|pays|cover|covers|reimburse) (?:for )?(?:this|the|my) (?:hospital )?bill\b",
    re.I,
)
# With charges beside it, this is a claim, also when nobody says "bill".
_WHAT_IS_PAID = re.compile(
    r"\b(?:how much|what)\b[^.?!]*\b(?:pay|pays|paid|get|give|receive|reimburse[ds]?|bear|owe|covers?|covered"
    r"|(?:out of|from) (?:my |our )?(?:own )?pocket|my share|cost me)\b",
    re.I,
)
# These have limits and conditions of their own, so the rules for a hospital bill do not fit them.
_APART = re.compile(
    r"\b(?:at home|home (?:care|treatment)|add-?on|optional|rider|spectacles?|glasses|(?:contact )?lens(?:es)?"
    r"|hearing aid|opd|out-?patient|consultation|check-?up|daily (?:hospital )?cash|air ambulance|vaccin\w*)\b",
    re.I,
)
_SUMMARY = re.compile(
    r"\bsummar\w+|\bsum (?:it|this|that|them) up\b|\boverview\b|\btl;?\s?dr\b|\b(?:key|main|important) (?:points|terms|facts|things)\b"
    r"|\bwhat(?:'s| is| are) (?:this|these|the) (?:document|file|paper|letter|pdf)s?(?: about)?\W*$"
    r"|\bwhat does (?:this|it|the document) say\W*$|\bexplain (?:this|the|my) (?:\w+ )?(?:document|policy|agreement|contract|letter|bill|file)\W*$"
    r"|\bin (?:short|a nutshell|brief)\b",
    re.I,
)
_LETTER = re.compile(
    r"\b(?:write|draft|compose|prepare|make|create)\b.*\b(?:e-?mail|mail|letter|message|reply|complaint|appeal|note|request|application)\b",
    re.I,
)
_TABLE = re.compile(
    r"\b(?:in|as|make|create|into) a table\b|\btable (?:of|with)\b|\btabulate\b", re.I
)
_LIST = re.compile(
    r"^\W*(?:please )?(?:list|name all|give me all|show me all)\b|\b(?:give me|as|in|make) a list\b|\bwhat are (?:all|the) (?!.*\blimit\b)\w+s\b"
    r"|\b(?:watch out|look out|be careful|red flags?|worry about|risks?|catch(?:es)?|downsides?|pros and cons|drawbacks?)\b"
    r"|\bwhat (?:should|must|do) i (?:know|check|do)\b|\bsteps?\b.*\bto\b|\bbullet",
    re.I,
)
_COMPARE = re.compile(
    r"\bcompar\w+|\bdiffer(?:ence|ences|ent|s)?\b|\bversus\b|\bvs\b|\bwhich (?:one|of (?:them|these|the)|policy|plan|offer|document)\b"
    r"|\bbetter\b|\bboth\b|\beach (?:of|policy|document)\b|\bside by side\b",
    re.I,
)
_AGAIN = re.compile(
    r"\b(?:short(?:er)?|simpl(?:er|ify)|re-?(?:write|phrase|word)|translate|longer|formal|polite(?:r|ly)?|friendl(?:y|ier)"
    r"|in (?:hindi|marathi|tamil|gujarati|bengali|telugu|english|simple words|plain words|one line|one sentence|two lines)"
    r"|(?:as|into|in) (?:an? )?(?:e-?mail|letter|table|list|bullets?|bullet points)|more detail\w*|expand|like i(?:'m| am))\b",
    re.I,
)
_SUM = re.compile(  # clear requests for arithmetic
    r"\b(?:add (?:up|all|the|everything|together)|calculate|compute|work out|average|multipl\w+|subtract|divide|split"
    r"|what (?:percent(?:age)?|share|fraction)|how many (?:days|weeks|months) (?:between|from|was|were|did|until|are there))\b"
    r"|\d\s*%\s*of\b|\d\s*[-+*/x×]\s*\d",
    re.I,
)
_SUM_MAYBE = re.compile(  # arithmetic too, unless the document is a policy and may simply say it
    r"\b(?:total|altogether|in all|sum of|how much (?:more|less|is left|remains)|remaining|left over|per (?:day|week|month|year)"
    r"|a (?:day|month|year)|each month|monthly|yearly|in rupees|what (?:do|will|would|did|should) i (?:have to )?(?:pay|owe)|how much (?:\w+ )?(?:do|will|would|did|should) i (?:pay|owe|earn|save|get))\b",
    re.I,
)
_DEADLINE = re.compile(  # "90 days from the purchase" needs a sum with a date
    r"\b(?:until|till|by) (?:when|(?:what|which) (?:date|day))\b|\b(?:last|final) (?:day|date)\b"
    r"|\b(?:what|which) date\b|\bwhen (?:does|do|will|is|did) .{0,40}\b(?:end|expire|run out|over|due)\b",
    re.I,
)
_COVER = re.compile(
    r"\b(?:cover(?:ed|s|age)?|pa(?:y|id) for|claim(?:able)?|allowed|eligible"
    r"|(?:will|would|do|does) (?:they|it|you|the (?:insurer|company|policy)) (?:still )?pay)\b",
    re.I,
)
_DETAIL = re.compile(
    r"\b(?:how (?:much|long|many|soon|do|does)|when|limit|maximum|max|wait|waiting|which|what|why"
    # The treatment is only the occasion. The question is about another benefit.
    rf"|{ABROAD}"
    r"|refill\w*|restor\w*|recharge\w*|reload\w*|doubled?|used up|at home)\b",
    re.I,
)
_YES = re.compile(r"^\W*(?:yes|yeah|yep|y|haan|ha|correct|right|true|sure)\b", re.I)
_NO = re.compile(r"^\W*(?:no|nope|n|nahi|none|not|never|false|nothing)\b", re.I)
_UNSURE = re.compile(
    r"not sure|unsure|don'?t know|do not know|no idea|can'?t say|dunno|skip|maybe", re.I
)


def understand(
    message: str,
    policy: bool = True,
    other: bool = False,
    several: bool = False,
    before: str = "",
    bill: bool = False,
) -> Meaning:
    """Fixed rules only, so that the same message always takes the same way.

    `policy`, `bill` and `other`: the chat holds a health policy, a bill, or any other document. `before` is our last
    reply. A treatment that our list does not know gets a clause answer, never a verdict, so a
    model's guess about it would add risk and no value.
    """
    if _GREETING.match(message) or _ABOUT_US.match(message):
        return Meaning("chat")
    words = len(message.split())
    form = next(
        (
            name
            for name, pattern in (
                ("letter", _LETTER), ("summary", _SUMMARY), ("table", _TABLE), ("list", _LIST),
            )
            if pattern.search(message)
        ),
        "",
    )  # fmt: skip
    if (
        before
        and words <= 12
        and _AGAIN.search(message)
        and (form != "summary" or _SHORTER.search(message))
        and not _names_its_own(message, form)
    ):
        return Meaning("write", form="" if form == "summary" else form, again=True)
    if form == "letter":
        return Meaning("write", form=form)
    treatment = find_treatment(message) if policy else None
    # "Summarise both" wants two summaries. "Summarise the differences" wants a comparison.
    apart = form == "summary" and not re.search(r"compar|differ|versus|\bvs\b", message, re.I)
    if several and not apart and _COMPARE.search(message):
        return Meaning("compare", treatment)
    if form:
        return Meaning("write", form=form)
    if policy and (
        _CLAIM.search(message)
        or (bill and _THIS_BILL.search(message))
        or (_WHAT_IS_PAID.search(message) and _has_a_bill(message, treatment))
    ):
        return Meaning("compute" if _is_apart(message) else "claim", treatment)
    if treatment and _COVER.search(message) and not _DETAIL.search(message):
        return Meaning("cover", treatment)
    if _SUM.search(message) or (
        other and not treatment and (_SUM_MAYBE.search(message) or _asks_a_date(message))
    ):
        return Meaning("compute", treatment)
    return Meaning("ask", treatment)


def _has_a_bill(message: str, treatment: str | None) -> bool:
    """Two charges, or the price of a treatment that we know: "cataract 60,000"."""
    return len(read_charges(message)[0]) > 1 or bool(treatment and read_total(message))


def _asks_a_date(message: str) -> bool:
    """ "How much and until when?" asks for two things, and a sum would give only one."""
    return bool(_DEADLINE.search(message)) and not re.search(r"\bhow much\b", message, re.I)


def _is_apart(message: str) -> bool:
    """A lens or a consultation among the charges of a stay is a part of that bill."""
    heads = read_charges(message, {})[0]
    in_hospital = len(heads) > 1 or Head.ROOM in heads or Head.ICU in heads
    in_hospital = in_hospital or bool(
        re.search(r"\b(?:my|hospital) bill\b|\badmitted\b|\bsurgery\b", message, re.I)
    )
    return bool(re.search(ABROAD, message, re.I) or (_APART.search(message) and not in_hospital))


def is_a_stay(message: str) -> bool:
    """Whether the message tells of a hospital bill, and not of one cost such as a wheelchair."""
    heads = read_charges(message)[0]
    return len(heads) > 1 or bool(
        _HOSPITAL_BILL.search(message) or heads.keys() & {Head.ROOM, Head.ICU}
    )


_HOSPITAL_BILL = re.compile(
    r"\bbills?\b|\badmi(?:tted|ssion)\b|\bsurger(?:y|ies)\b|\boperat(?:ion|ed)\b|\bhospitali[sz]"
    r"|\b(?:simulate|estimate|calculate)\b",
    re.I,
)
_SHORTER = re.compile(r"\bshort|\b(?:that|it|again)\b", re.I)


def _names_its_own(message: str, form: str) -> bool:
    """ "What are the deadlines? Put them in a table" is not about our last reply, "Put it in a
    table" is."""
    if form not in ("table", "list"):
        return False
    first, _, rest = message.partition("?")
    if rest.strip():
        return names_subject(first)
    if re.search(r"\b(?:that|this|it|these|those|them|above)\b", message, re.I):
        return False
    return names_subject(
        re.sub(rf"{_AGAIN.pattern}|\b(?:now|put|points?)\b", " ", message, flags=re.I)
    )


# Words that ask something about a subject without naming one.
_NO_SUBJECT = frozenset(
    [
        "again",
        "also",
        "always",
        "amount",
        "applies",
        "apply",
        "begin",
        "both",
        "claim",
        "cover",
        "coverage",
        "covered",
        "day",
        "days",
        "each",
        "else",
        "end",
        "ends",
        "even",
        "every",
        "explain",
        "get",
        "gets",
        "give",
        "given",
        "happen",
        "happens",
        "hour",
        "hours",
        "lakh",
        "least",
        "limit",
        "limits",
        "long",
        "many",
        "max",
        "maximum",
        "mean",
        "meaning",
        "means",
        "money",
        "month",
        "months",
        "more",
        "most",
        "much",
        "need",
        "often",
        "ok",
        "one",
        "only",
        "paid",
        "pay",
        "payable",
        "pays",
        "per",
        "percent",
        "period",
        "please",
        "really",
        "reason",
        "rupees",
        "same",
        "start",
        "starts",
        "still",
        "sure",
        "tell",
        "their",
        "them",
        "then",
        "they",
        "time",
        "times",
        "too",
        "wait",
        "waiting",
        "week",
        "weeks",
        "why",
        "work",
        "works",
        "year",
        "years",
    ]
)


_ANOTHER = re.compile(
    r"\s*(?:and|or|also|what about|how about)\b((?:\W+\w+){1,4})\W*$", re.IGNORECASE
)


def completed(message: str, earlier: str) -> str:
    """ "And cataract?" after "Is hernia covered?" means "Is cataract covered?"."""
    another = _ANOTHER.match(message)
    if not another and len(message.split()) <= 3 and find_treatment(message):
        another = re.match(r"\W*(.+?)\W*$", message)  # "dengue?"
    if not another or understand(earlier).kind != "cover":
        return message
    full = f"Is {another[1].strip()} covered?"  # with every word, such as "after two years"
    return full if understand(full).kind == "cover" else message


def asks_wait(message: str) -> bool:
    """The question is how long cover for a treatment has to run first."""
    return bool(_WAIT.search(message)) and not _OTHER_TIME.search(message)


def had_before(message: str) -> bool:
    return bool(_HAD_BEFORE.search(message))


_WAIT = re.compile(
    r"\bwait|\bhow (?:soon|long)\b|\b(?:from )?when (?:is|will|can|does)\b|\bafter how\b", re.I
)
_OTHER_TIME = re.compile(
    r"\bdischarge|\badmi(?:t|ssion)|\bstay|\bhours?\b|\bpapers|\bdocuments|\bsubmit|\bshorten"
    r"|\breduce|\bbill|\bmoney|\bpaid back|\broom",
    re.I,
)
_HAD_BEFORE = re.compile(
    r"\b(?:had|has|have)\b.*\bbefore\b|\balready (?:had|have|has)\b|\bold\b|\bpre-?\s?existing\b"
    r"|\bsince before\b"
    r"|\bha(?:s|d|ve)\b(?:(?!policy|cover|insur).)*\bfor\b(?:(?!policy|cover|insur).){1,20}\byears\b",
    re.I,
)


def names_subject(message: str) -> bool:
    """False for "And for how many days?", which only makes sense after an earlier question."""
    words = set(search_words(message)) - _NO_SUBJECT
    return any(not word.isdigit() for word in words)


_QUESTION = re.compile(
    r"(?:is|are|was|were|do|does|did|can|could|will|would|should|must|may|has|have|am|what|which|who"
    r"|whose|when|where|why|how|tell|show|explain|define|give|name|list)\b(?! (?:about|abt|if)\b)",
    re.IGNORECASE,
)


def builds_on(message: str) -> bool:
    """Whether the message needs the one before it: "Second year?", "what about ICU", "how much?".

    Such a message names no subject, or it is short and does not start like a full question.
    """
    short = len(re.findall(r"[\w']+", message)) <= 6
    return not names_subject(message) or (short and not _QUESTION.match(message.strip()))


def read_yes_no(message: str) -> bool | str | None:
    if _UNSURE.search(message):
        return UNSURE
    if _YES.match(message):
        return True
    return False if _NO.match(message) else None


_HEAD_WORDS: dict[Head, str] = {
    Head.ICU: r"icu|iccu|intensive",
    Head.ROOM: r"room|ward|bed|rm\b",
    Head.DOCTOR: r"doctor|dr\b|surgeon|consult\w*|physician|specialist|\w+ologist|anaesthe\w*|anesthe\w*",
    Head.THEATRE: r"theatre|theater|\bot\b|procedure|surger(?:y|ies)|operations?\b",
    Head.AMBULANCE: r"ambulance",
    Head.NURSING: r"nurs\w*",
    Head.MEDICINES: r"medic(?!al)\w*|meds?\b|pharmacy|drugs?",
    Head.CONSUMABLES: r"consumables?|disposables?",
    Head.IMPLANTS: r"implants?|stents?|lens",
    Head.DIAGNOSTICS: r"diagnostics?|tests?|labs?|x-?rays?|scans?|mri|ct\b",
    Head.NON_MEDICAL: r"non-?medical|gloves?|masks?|kits?|toiletries",
    Head.OTHER: r"others?|misc\w*|remaining|rest",
}


_COUNT = r"(?:\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten)"
_FOR_DAYS = re.compile(
    rf"\b{_COUNT}\s*(?:days?|nights?)\b|\b(?:a|one)\s+week\b(?!\s+(?:ago|back))", re.I
)
_A_DAY = re.compile(
    r"(?:\b(?:a|per|each|every)\s+|/\s?)(?:day|night)\b|\bdaily\b|\bfor each of\b(?= \w+ (?:day|night)s)",
    re.I,
)
_IN_HOSPITAL = re.compile(  # "I was in hospital for 4 days", "stayed 2 nights", "5 days in hospital", "1 night,"
    rf"\b(?:hospital|admitted|stay(?:ed)?|discharged[^.;]{{0,25}}? after)\b[^.;,\d]{{0,25}}?(?P<a>{_FOR_DAYS.pattern})"
    rf"|(?P<b>{_FOR_DAYS.pattern})\s+(?:in\s+(?:the\s+|a\s+)?hospital|stay\b)|^\s*(?P<c>{_FOR_DAYS.pattern}),",
    re.I,
)


# Also the end of a sentence, but not the dot of "Rs. 500".
_CHARGE_ENDS = re.compile(
    r"([;\n]|:\s|,(?!\d)|\b(?i:and|plus|including|includes)\b|\+"
    r"|(?<=[A-Za-z0-9])(?<!\b[Rr]s)(?<!\b[Nn]o)(?<!\b[Dd]r)[.?!]\s+(?=[A-Za-z]))"
)


def _count_days(text: str) -> int:
    return read_duration(re.sub(r"night", "day", text, flags=re.I)) or 0


def _head_of(part: str) -> tuple[Head | None, int]:
    """The kind of charge that a part names, and where."""
    for head, words in _HEAD_WORDS.items():
        if found := re.search(rf"\b(?:{words})", part, re.I):
            return head, found.start()
    return None, 0


def read_charges(
    message: str, stay_days: Mapping[Head, int | None] | None = None
) -> tuple[dict[Head, int], dict[Head, int]]:
    """Amounts and days in "room 6,000 a day for 5 days, surgeon 60k". Each amount belongs to the
    words beside it. A price for one day counts for the days of the stay in the message, else for
    `stay_days`. What a total holds beyond the named charges is an "other" charge."""
    cover = read_sum_insured(message)
    including = _INCLUDING.search(message)  # "3,20,000 including the stent for 45,000"
    total = with_parts = (parse_amount(including[0]) or 0) if including else 0
    charges: dict[Head, int] = {}
    days: dict[Head, int] = {}
    daily: list[tuple[Head, int]] = []  # prices for one day, whose days may follow
    waiting: Head | None = None  # the "gloves" of "gloves and masks 5,000"
    label = ""  # "total" in "total: 48,000", and "deductible" in "deductible: 25,000"
    sentence_ended = False
    all_daily = False  # "per day charges were room 6,000, nursing 700"
    pieces = _CHARGE_ENDS.split(message)  # every second one is what stands between two parts
    for whole, end in zip(pieces[::2], [*pieces[1::2], ""], strict=True):
        part = _TIMES.sub("", whole)  # the 3 of "hernia surgery after 3 years" is no price
        rest = _FOR_DAYS.sub("", _A_DAY.sub("", part))
        amounts = [m for m in AMOUNT.finditer(rest) if _is_money(m)]
        head, place = _head_of(rest)
        placed = _DAYS_IN.findall(part)  # "3 in ICU and 6 in the ward"
        for number, where in placed:
            days[Head.ICU if where.lower() == "icu" else Head.ROOM] = int(number)
        all_daily = bool(_DAILY_FIRST.match(part)) or (all_daily and not sentence_ended)
        sentence_ended = end[:1] in (".", "!", "?", "\n")
        if daily and not head and not amounts and (more := _FOR_DAYS.search(part)):
            days.setdefault(daily[-1][0], _count_days(more[0]))  # "room 4,000 a day, 3 days"
            continue
        before, label = label, part if end.startswith(":") and not amounts and not head else ""
        counted = _COUNTED.search(rest)  # "two stents 40,000 each"
        if _LIMIT.search(part) or (_EACH.search(rest) and not counted):  # "1.2 lakh, 60,000 each"
            continue
        if amounts and _whole_bill(f"{before} {part}", head):
            total = max(total, parse_amount(amounts[0][0]) or 0)
            continue
        if head is None and _is_no_charge(before, part):
            continue
        if head is None:
            # A charge we have no group for. Leaving it out in silence would make the bill too small.
            signed = any(m["sign"] for m in amounts)
            known = (
                charges or daily or counted or signed or _COST.search(part) or _A_DAY.search(part)
            )
            head = waiting or (Head.OTHER if amounts and known else None)
        waiting = head if not amounts else None
        if head is None:
            continue
        stay = _FOR_DAYS.search(_A_DAY.sub("", part))
        if stay and not placed:
            days[head] = _count_days(stay[0]) + days.get(head, 0)
        if not amounts:
            continue
        near = min(amounts, key=lambda m: abs(m.start("number") - place))
        amount = parse_amount(near[0]) or 0
        if amount in (cover, with_parts):
            continue
        if times := _TIMES_N.search(rest):  # "Rs 6,000 x 4"
            days[head] = int(times[1])
        at = stay and re.search(r"\bat\s*(?:₹|rs\.?)?\s*$", rest[: near.start("number")], re.I)
        if counted:
            number = counted["n"].lower()
            times_n = int(number) if number.isdigit() else _WORDS.index(number) + 2
            charges[head] = charges.get(head, 0) + amount * times_n
        elif times or at or all_daily or _A_DAY.search(part) or _TIMES_DAYS.search(part):
            daily.append((head, amount))  # also "3 nights in a room at 6,000"
        else:
            charges[head] = charges.get(head, 0) + amount
    _add_daily(charges, days, daily, _length_of_stay(message), stay_days or {})
    if charges and total > (listed := sum(charges.values())):
        charges[Head.OTHER] = charges.get(Head.OTHER, 0) + total - listed
    return charges, days


def names_a_daily_price(message: str) -> bool:
    return bool(_A_DAY.search(message) or _TIMES_DAYS.search(message))


def read_new_total(message: str) -> int | None:
    """The whole bill in "what if the bill was 12 lakh?"."""
    return read_total(message) if _BILL.search(message) else None


def _length_of_stay(message: str) -> int:
    found = _IN_HOSPITAL.search(message)
    return _count_days(next(filter(None, found.groupdict().values()))) if found else 0


def _add_daily(
    charges: dict[Head, int],
    days: dict[Head, int],
    daily: Sequence[tuple[Head, int]],
    stay: int,
    known: Mapping[Head, int | None],
) -> None:
    """Prices for one day, times the days. The days in intensive care are no days in the room."""
    for head, price in daily:
        length = days.get(head) or known.get(head) or 0
        listed = 0 if head is Head.ROOM else days.get(Head.ROOM, 0) + days.get(Head.ICU, 0)
        if not length and (whole := stay or listed):
            length = max(1, whole - (days.get(Head.ICU, 0) if head is Head.ROOM else 0))
            if head in (Head.ROOM, Head.ICU):
                days[head] = length
        charges[head] = charges.get(head, 0) + price * max(1, length)


def _is_no_charge(before: str, part: str) -> bool:
    return bool(_NO_CHARGE.search(f"{before} {part}") or _NO_MONEY.search(part))


def _whole_bill(part: str, head: Head | None) -> bool:
    """ "Total bill 1,85,000", "the bill is 1,50,000". "The doctor's bill" is one of the charges."""
    return bool(
        head in (None, Head.THEATRE)
        and (_BILL.search(part) or re.search(r"\btotal\b", part, re.I))
        and not _PAYS.search(part)
    )


def _is_money(match: re.Match[str]) -> bool:
    """A bare number below a hundred is a count: "the first 2 were in ICU"."""
    amount = parse_amount(match[0]) or 0
    return bool(amount and (match["sign"] or match["unit"] or amount >= 10_000))


_BILL = re.compile(
    r"\b(?:my|the|hospital|whole|entire|final|gross|net|a)\s+bill\b|\bbill\s+(?:of|is|was|came|\W*\d)",
    re.I,
)
_PAYS = re.compile(r"\b(?:cover|insured|policy|premium|deductible|used|left|claimed)\b", re.I)
_COST = re.compile(r"\b(?:costs?|charg(?:es?|ed)|package|paid|spent|fees?)\b", re.I)
_TIMES = re.compile(r"\b\d+(?:\.\d+)?[\s-]*(?:years?|yrs?|months?|weeks?)\b", re.I)
_NO_MONEY = re.compile(  # "I am 65", "admitted on 12 March 2026"
    r"\b(?:years?|months?|weeks?|old|aged?|ago|years'?)\b|\bam \d|\bis \d{1,2}\b(?!,|\s*(?:k|thousand|lakh|lac|l)\b)|\d/\d"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\b(?:19|20)\d\d\b",
    re.I,
)
_TIMES_DAYS = re.compile(  # "5,000 x 4 days", "4 days x 5,000", "2 days @ 5500"
    r"[\dk]\s*[x×*]\s*\d{1,3}\s*(?:days?|nights?)\b|\b(?:days?|nights?)\s*[x×*@]\s*(?:₹|rs\.?)?\s*\d",
    re.I,
)
_DAYS_IN = re.compile(r"\b(\d{1,2}) (?:days? |nights? )?in (?:the |a )?(icu|ward|room)\b", re.I)
_DAILY_FIRST = re.compile(r"\W*(?:per day|daily|each day|every day)\b", re.I)
_WORDS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_COUNTED = re.compile(  # "10 sessions at 600 each", "2 units of blood at Rs 1,450 per unit"
    rf"\b(?P<n>\d{{1,2}}|{'|'.join(_WORDS)})\s+(?:[a-z]+\s+){{1,4}}{AMOUNT.pattern}\s*"
    r"(?:each|apiece|per (?:unit|session|visit|piece|bottle|sitting))\b",
    re.I,
)
_EACH = re.compile(r"\d\s*(?:each|apiece)\b", re.I)
_INCLUDING = re.compile(rf"(?<![\d,.]){AMOUNT.pattern}[^,;.\d]{{0,20}}\binclud(?:es|ing)\b", re.I)
_TIMES_N = re.compile(r"[\dk]\s*[x×*]\s*(\d{1,2})\b(?![,.]?\d)", re.I)  # "Rs 6,000 x 4"
_LIMIT = re.compile(r"\blimit|\ballowed\b|\bentitled\b", re.I)  # "my room limit is 4,000"
# An amount beside these words is no charge of the hospital.
_NO_CHARGE = re.compile(
    r"\b(?:total|bill|cover|insured|policy|plan|deductible|co-?pay\w*|used|claimed|left|premium"
    r"|advance|deposit|discount|refund|salary|income|bonus|how much|what)\b",
    re.I,
)


def read_total(message: str) -> int | None:
    """The whole bill in "my bill is 2 lakh". The sum insured is another figure."""
    others = read_figures(message).values()
    amounts = [parse_amount(match[0]) or 0 for match in AMOUNT.finditer(message)]
    return next((a for a in amounts if a >= 100_000 and a not in others), None)


def read_amount(message: str) -> int | None:
    """An amount, but not a number that is really a time or a percentage."""
    match = AMOUNT.search(message)
    if not match or re.match(
        r"\s*(?:days?|years?|months?|%|percent)", message[match.end() :], re.I
    ):
        return None
    return parse_amount(message)


# "my 5 lakh family policy", "my cover is 5 lakh". A bill of 5 lakh is no cover.
_COVER_WORD = r"(?:sum insured|SI|cover|coverage|policy|plan)\b"
_COVER_AFTER = re.compile(
    rf"\s*(?:(?:rupees?|health|family|floater|base|basic|individual)\s+)*{_COVER_WORD}",
    re.IGNORECASE,
)
_COVER_BEFORE = re.compile(
    rf"\b(?:{_COVER_WORD}|insured (?:for|up to|with)\b)(?:\s+(?:is|was|of|with|has|for|and|my|whole|only|just|an?))*[\s:=–-]*$",
    re.IGNORECASE,
)


def read_sum_insured(message: str) -> int | None:
    """The cover named in a question, such as "with 10 lakh cover" or "my sum insured is 5 lakh"."""
    for match in AMOUNT.finditer(message):
        amount = parse_amount(match[0]) or 0
        named = _COVER_AFTER.match(message[match.end() :]) or _COVER_BEFORE.search(
            message[: match.start()]
        )
        if named and amount >= 5_000_000:  # ₹50,000 is the smallest cover
            return amount
    return None


_PERCENT = r"(\d{1,2})\s*(?:%|per ?cent)"
_COPAY = re.compile(
    rf"\bco-?pay(?:ment)?\b[^\d.?]{{0,20}}{_PERCENT}|{_PERCENT}\s*co-?pay"
    rf"|\bi (?:have to |must |always )?(?:pay|bear)\s+{_PERCENT}(?=[^.?]*\b(?:myself|on my own|of (?:every|each|any) claim)\b)",
    re.IGNORECASE,
)
_RUPEES = r"(?<![\d,.])(?P<amount>(?:₹|rs\.?|inr)?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|thousand|lakhs?|lacs?|l|crores?|cr)?)\b"
_USED = re.compile(  # "4 lakh is already used", "we have used up 4 lakh"
    rf"{_RUPEES}(?: of (?:it|my cover|the cover|this))?(?: (?:is|are|was|were|has|have|been|already|got))*"
    r" (?:used|claimed|spent|utili[sz]ed|gone)\b"
    rf"|\b(?:already|have|has|we|i) (?:used|claimed|spent|utili[sz]ed)(?: up)? (?>{_RUPEES.replace('amount', 'after')})"
    r"(?! (?:on|for) (?:this|the|my|a|an)\b)",
    re.IGNORECASE,
)
_LEFT = re.compile(  # "only 1 lakh is left"
    rf"{_RUPEES}(?: of (?:it|my cover|the cover|this))?(?: (?:is|are|cover))* (?:left|remaining)\b",
    re.IGNORECASE,
)
_OTHER_YEAR = re.compile(r"\b(?:last|previous|earlier) (?:policy )?year\b", re.IGNORECASE)
_DEDUCTIBLE = re.compile(  # "a deductible of 1 lakh", "I have a 25,000 deductible"
    rf"\bdeductible(?:\s+(?:is|of)|\s*[:=])?\s+({AMOUNT.pattern})", AMOUNT.flags
)
_ITS_DEDUCTIBLE = re.compile(
    rf"(?<![\d,.])({AMOUNT.pattern})\s+(?:\w+\s+)?deductible\b", AMOUNT.flags
)


def read_figures(message: str) -> dict[str, int]:
    """What the person says about their own cover: sum insured, what is used of it, co-payment and
    deductible.

    "Is there a 10% co-pay?" asks for a figure and gives none.
    """
    found: dict[str, int] = {}
    if insured := read_sum_insured(message):
        found["sum_insured"] = insured
    for sentence in re.split(r"(?<=[.?!])\s+", message):
        if re.match(r"\W*(?:is|are|do|does|why|when|what is|how)\b", sentence, re.IGNORECASE):
            continue
        if share := _COPAY.search(sentence):
            found["copay"] = int(next(group for group in share.groups() if group))
        if own := _DEDUCTIBLE.search(sentence) or _ITS_DEDUCTIBLE.search(sentence):
            found["deductible"] = parse_amount(own[1]) or 0
        if not _OTHER_YEAR.search(sentence):
            for fact, pattern in (("cover_used", _USED), ("cover_left", _LEFT)):
                if gone := pattern.search(sentence):
                    found[fact] = parse_amount(next(filter(None, gone.groups()))) or 0
    return found


_WHAT_IF = re.compile(
    r"^\W*(?:(?:and |but )?(?:what )?if|suppose|assume|say|with|and with)\b", re.I
)


_LATER = re.compile(  # "and after 2 years?"
    r"\W*(?:(?:and|but|ok|so)\W+)*(?:after|in|with)\s+(?:\w+\s+){1,3}(?:years?|months?|days?)\W*$",
    re.I,
)


def changes_the_case(message: str) -> bool:
    """ "What if it was an accident?" and "3 years, no earlier illness" are about the case at hand."""
    return bool(_WHAT_IF.match(message) or _LATER.match(message)) or not (
        message.rstrip().endswith("?") or _QUESTION.match(message.strip())
    )


_STAY = re.compile(r"\b(?:hospital|stay\w*|night|overnight|admi\w+|ward|discharged?)\b", re.I)
_DENIED = re.compile(
    r"\b(?:no|not|never|none|nothing|without|didn'?t|don'?t|wasn'?t|haven'?t|isn'?t)\b", re.I
)


def read_time_covered(message: str) -> int | None:
    """How long the cover has run, in days, from a message that also holds the days of a stay."""
    found = time_covered(message)
    return found[0] if found else None


def read_situation(message: str) -> dict[str, Any]:
    """Facts about a treatment that stand in normal sentences, such as "3 years, no old illness".

    Only what is said plainly counts. A wrong fact here could end in a wrong "covered".
    """
    found: dict[str, Any] = {}
    for part in re.split(r"[,;.]\s+|\bbut\b|\band\b(?! a half)", message):
        denied = bool(_DENIED.search(part))
        days = read_duration(part)
        nights = re.search(r"\b(?:\d+|one|two|three|four|five|six|seven) nights?\b", part, re.I)
        if (_STAY.search(part) or nights) and (
            days or nights or re.search(r"\bovernight\b|\d+ nights?", part, re.I)
        ):
            found["stay"] = "full" if (days or 1) >= 1 else "short"
        elif days is not None and not re.search(
            r"\b(?:ago|old)\b.*\b(?:pain|illness|problem)", part, re.I
        ):
            found["days_covered"] = days
        if re.search(r"\bday ?care\b|\bsame day\b", part, re.I):
            found["stay"] = "day_care"
        if re.search(r"\b(?:accident|fell|crash|collision)\b", part, re.I):
            found["accident"] = not denied
        if re.search(
            r"\bpre-?\s?existing\b|\b(?:earlier|previous|old|existing) (?:illness|disease|condition|problem)",
            part,
            re.I,
        ) or had_before(part):
            found["pre_existing"] = not denied
        elif re.search(r"\bnever had\b|\bfirst time\b", part, re.I):
            found["pre_existing"] = False
        if re.search(
            r"\b(?:told|tell|declared?|disclosed?|informed?|mention(?:ed)?)\b", part, re.I
        ):
            found["declared"] = not denied
        if denied and re.search(r"\b(?:alcohol|drugs?|crime|special|drinking)\b", part, re.I):
            found["special"] = False
    return found
