"""Work out what a message means, with fixed rules."""

import re
from collections.abc import Mapping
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
    r"|\bmy (?:hospital )?bill\b.*\d|\bbill (?:is|was|of)\b.*\d"
    r"|\bbill\b.*\bhow much\b.*\b(?:pay|get|receive)|\bhow much\b.*\b(?:pay|get|receive)\b.*\bbill\b"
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
    r"\b(?:how much|what)\b[^.?!]*\b(?:pay|pays|paid|get|receive|reimburse[ds]?|bear|owe|covers?|covered"
    r"|out of (?:my )?pocket|my share|cost me)\b",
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
    Head.ROOM: r"room|ward|bed",
    Head.DOCTOR: r"doctor|surgeon|consult\w*|physician|anaesthe\w*|anesthe\w*",
    Head.THEATRE: r"theatre|theater|\bot\b|procedure|surger(?:y|ies)|operations?\b",
    Head.AMBULANCE: r"ambulance",
    Head.NURSING: r"nurs\w*",
    Head.MEDICINES: r"medicines?|pharmacy|drugs?",
    Head.CONSUMABLES: r"consumables?|disposables?",
    Head.IMPLANTS: r"implants?|stents?|lens",
    Head.DIAGNOSTICS: r"diagnostics?|tests?|labs?|x-?rays?|scans?|mri|ct\b",
    Head.NON_MEDICAL: r"non-?medical|gloves?|masks?|kits?|toiletries",
    Head.OTHER: r"others?|misc\w*|remaining|rest",
}


_FOR_DAYS = re.compile(
    r"\b(\d{1,3}|an?|one|two|three|four|five|six|seven)\s*(?:days?|nights?)\b", re.I
)
_A_DAY = re.compile(r"(?:\b(?:a|per|each|every)\s+|/\s?)(?:day|night)\b|\bdaily\b", re.I)


# Also the end of a sentence, but not the dot of "Rs. 500".
_CHARGE_ENDS = re.compile(r"[;\n]|:\s|,(?!\d)|\b(?i:and|plus)\b|\+|(?<=[a-z0-9])[.?!]\s+(?=[A-Z])")


def read_charges(
    message: str, stay_days: Mapping[Head, int | None] | None = None
) -> tuple[dict[Head, int], dict[Head, int]]:
    """Amounts and days in "room 6,000 a day for 5 days, surgeon 60k". Each amount belongs to the
    words beside it. A price for one day counts for `stay_days` when the message names no days."""
    charges: dict[Head, int] = {}
    days: dict[Head, int] = {}
    cover = read_sum_insured(message)
    waiting: Head | None = None  # the "gloves" of "gloves and masks 5,000"
    named = 0
    other = False  # the "total" of "total: 48,000"
    for whole in _CHARGE_ENDS.split(message):
        part = _TIMES.sub("", whole)  # the 3 of "hernia surgery after 3 years" is no price
        head = next(
            (h for h, words in _HEAD_WORDS.items() if re.search(rf"\b(?:{words})", part, re.I)),
            None,
        )
        priced = AMOUNT.search(part)
        label, other = other, bool(head is None and _NO_CHARGE.search(part) and not priced)
        if (
            _LIMIT.search(part)
            or (_TOTAL.search(part) and priced)
            or (head is None and (label or _NO_CHARGE.search(part) or _NO_MONEY.search(part)))
        ):
            continue
        if head is None:
            # A charge we have no group for. Leaving it out in silence would make the bill too small.
            head = waiting or (Head.OTHER if named and AMOUNT.search(part) else None)
        waiting = head if not AMOUNT.search(part) else None
        if head is None:
            continue
        named += 1
        daily = bool(_A_DAY.search(part) or _TIMES_DAYS.search(part))
        rest = _A_DAY.sub("", part)
        if stay := _FOR_DAYS.search(rest):
            days[head] = (read_duration(stay[0].replace("night", "day")) or 0) + days.get(head, 0)
        amount = parse_amount(_FOR_DAYS.sub("", rest))
        if amount and amount != cover:
            known = (stay_days or {}).get(head) or 0
            times = (days.get(head) or known) if daily else 1
            charges[head] = charges.get(head, 0) + amount * max(1, times)
    return charges, days


_TIMES = re.compile(r"\b\d+(?:\.\d+)?[\s-]*(?:years?|yrs?|months?|weeks?)\b", re.I)
_TOTAL = re.compile(r"\btotal\b", re.I)
_NO_MONEY = re.compile(  # "I am 65", "admitted on 12 March 2026"
    r"\b(?:years?|months?|weeks?|old|aged?|ago|years'?)\b|\bam \d|\bis \d{1,2}\b(?!,)"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\b(?:19|20)\d\d\b",
    re.I,
)
_TIMES_DAYS = re.compile(r"\d\s*[x×*]\s*\d{1,3}\s*(?:days?|nights?)\b", re.I)  # "5,000 x 4 days"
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
_COVER_WORD = r"(?:sum insured|cover|coverage|policy|plan)\b"
_COVER_AFTER = re.compile(
    rf"\s*(?:(?:rupees?|health|family|floater|base|basic|individual)\s+)*{_COVER_WORD}",
    re.IGNORECASE,
)
_COVER_BEFORE = re.compile(
    rf"\b(?:{_COVER_WORD}|insured (?:for|up to|with)\b)(?:\s+(?:is|was|of|with|has|for|and|my|whole|only|just|an?))*\s*$",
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
_DEDUCTIBLE = re.compile(rf"\bdeductible (?:is |of |: ?)?({AMOUNT.pattern})", AMOUNT.flags)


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
        if own := _DEDUCTIBLE.search(sentence):
            found["deductible"] = parse_amount(own[1]) or 0
        if not _OTHER_YEAR.search(sentence):
            for fact, pattern in (("cover_used", _USED), ("cover_left", _LEFT)):
                if gone := pattern.search(sentence):
                    found[fact] = parse_amount(next(filter(None, gone.groups()))) or 0
    return found


_WHAT_IF = re.compile(
    r"^\W*(?:(?:and |but )?(?:what )?if|suppose|assume|say|with|and with)\b", re.I
)


def changes_the_case(message: str) -> bool:
    """ "What if it was an accident?" and "3 years, no earlier illness" are about the case at hand."""
    return bool(_WHAT_IF.match(message)) or not (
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
        if re.search(r"\b(?:told|declared|disclosed|informed|mentioned)\b", part, re.I):
            found["declared"] = not denied
        if denied and re.search(r"\b(?:alcohol|drugs?|crime|special|drinking)\b", part, re.I):
            found["special"] = False
    return found
