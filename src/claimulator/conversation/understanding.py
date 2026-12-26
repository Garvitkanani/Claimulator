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
    r"\b(?:how much|what|kitna|kitne)\b[^.?!]*\b(?:pay|pays|paid|payable|get|give|receive|reimburse[ds]?|bear|owe|covers?|covered"
    r"|(?:get|see) the money\b[^.?!]*\bhow much|come|comes|expect|settled?|claim|milega|milenge|aayega|insurance"
    r"|the amount|amount\\?"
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
    r"|(?:will|would|do|does) (?:they|it|you|the (?:insurer|company|policy)) (?:still )?pay"
    r"|(?:be|is|it|this) paid|payable|can i use|get the money|(?:will|would|does|do) (?:\w+ ){1,4}pay|take care of)\b",
    re.I,
)
_DETAIL = re.compile(
    r"\b(?:how (?:much|long|many|soon|do|does)|when|limit|maximum|max|wait|waiting|which|what|why"
    r")\b",
    re.I,
)
_ANOTHER_BENEFIT = re.compile(  # the treatment is only the occasion
    rf"\b(?:{ABROAD}|refill\w*|restor\w*|recharge\w*|reload\w*|doubled?|used up|(?:treat\w*|care|nurs\w*|dialysis|chemo\w*)\b[^.?!]{{0,40}}\bat home)\b",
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
        or (
            _WHAT_IS_PAID.search(message)
            and _has_a_bill(message, treatment)
            and not re.search(r"\bapproved\b|\badmissible\b", message, re.I)
        )
    ):
        return Meaning("compute" if _is_apart(message) else "claim", treatment)
    asked = (
        " ".join(re.findall(r"[^.?!]+\?", message)) or message
    )  # "I do not know when" asks nothing
    if (
        treatment
        and _COVER.search(message)
        and not (_DETAIL.search(asked) or _ANOTHER_BENEFIT.search(message))
    ):
        return Meaning("cover", treatment)
    if _SUM.search(message) or (
        other and not treatment and (_SUM_MAYBE.search(message) or _asks_a_date(message))
    ):
        return Meaning("compute", treatment)
    return Meaning("ask", treatment)


def may_be_a_claim(message: str) -> bool:
    """Whether figures in the message may belong to a hospital bill. The model then decides."""
    return not _is_apart(message) and not re.search(r"\bapproved\b|\badmissible\b", message, re.I)


def asks_for_cover(message: str) -> bool:
    asked = " ".join(re.findall(r"[^.?!]+\?", message)) or message
    return bool(_COVER.search(asked)) and not _DETAIL.search(asked)


def is_another_benefit(message: str) -> bool:
    return bool(_ANOTHER_BENEFIT.search(message))


def _has_a_bill(message: str, treatment: str | None) -> bool:
    """Two charges, a whole bill, or the price of a treatment that we know: "cataract 60,000"."""
    charges, _, total = _read_bill(message, None)
    return bool(total or len(charges) > 1 or (treatment and (charges or read_total(message))))


def _asks_a_date(message: str) -> bool:
    """ "How much and until when?" asks for two things, and a sum would give only one."""
    return bool(_DEADLINE.search(message)) and not re.search(r"\bhow much\b", message, re.I)


_NO_OPTION = re.compile(  # "no optional benefits, no add-ons"
    r"\b(?:no|nothing|without|any|not any)\s+(?:optional|add[- ]?ons?|riders?|extras?)\b(?:\s+(?:covers?|benefits?|taken))*",
    re.I,
)
_NOT_ADMITTED = re.compile(
    r"\b(?:never|not|wasn'?t) admitted\b|\bwithout (?:any )?admission\b|\bat (?:his|her|the|a|my) (?:clinic|dentist)\b"
    r"|\bin (?:his|her|the|a) clinic\b|\bopd\b",
    re.I,
)
_HINDI_TIMES = {
    r"mahin[ae]|mahine": "months",
    r"saal|sal(?= )": "years",
    r"din": "days",
    r"haft[ae]": "weeks",
    r"ghant[ae]": "hours",
}


def in_english_units(message: str) -> str:
    """ "15 mahine" is 15 months."""
    for word, unit in _HINDI_TIMES.items():
        message = re.sub(rf"(?<=\d)\s*(?:{word})\b", f" {unit}", message, flags=re.I)
    return message


def _is_apart(message: str) -> bool:
    """A lens or a consultation among the charges of a stay is a part of that bill."""
    message = _NO_OPTION.sub(" ", message)
    if _NOT_ADMITTED.search(message):
        return True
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
    found = _HAD_BEFORE.search(message)
    return bool(found and not re.search(rf"\b(?:{_NOT_ILLNESS})\b[^.;]*\bbefore\b", found[0], re.I))


_WAIT = re.compile(
    r"\bwait|\bhow (?:soon|long)\b|\b(?:from )?when (?:is|will|can|does)\b|\bafter how\b", re.I
)
_OTHER_TIME = re.compile(
    r"\bdischarge|\badmi(?:t|ssion)|\bstay|\bhours?\b|\bpapers|\bdocuments|\bsubmit|\bshorten"
    r"|\breduce|\bbill|\bmoney|\bpaid back|\broom",
    re.I,
)
_HAD_BEFORE = re.compile(
    r"\b(?:had|has|have)\b.*\bbefore\b|\balready (?:had|have|has|on|taking)\b"
    r"|(?<!month )(?<!months )(?<!year )(?<!years )(?<!yrs )\bold\b(?=\s+\w)(?!\s+(?:policy|age|man|woman|people|mother|father|parents?)\b)"
    r"|\bsince (?:childhood|birth)\b|\bpre-?\s?existing\b"
    r"|\bsince before\b"
    r"|\bha(?:s|d|ve)\b(?:(?!policy|cover|insur|activ|secure|supreme|guard|reassure|medicare|mediclaim|sanjeevani).)*\bfor\b(?:(?!policy|cover|insur).){1,20}\byears\b",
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
    Head.ROOM: r"room|ward|bed|rm\b|suite|cabin",
    Head.DOCTOR: r"doctor|dr\b|surgeon|consult\w*|physician|specialist|\w+ologist|anaesthe\w*|anesthe\w*",
    Head.THEATRE: r"theatre|theater|\bot\b|procedure|surger(?:y|ies)|operations?\b",
    Head.AMBULANCE: r"ambulance",
    Head.NURSING: r"nurs\w*",
    Head.MEDICINES: r"medic(?!al|are|laim)\w*|meds?\b|pharmacy|drugs?",
    Head.CONSUMABLES: r"consumables?|disposables?",
    Head.IMPLANTS: r"implants?|stents?|lens|plates?\b|screws?\b",
    Head.DIAGNOSTICS: r"diagnostics?|tests?|labs?|x-?rays?|scans?|mri|ct\b",
    Head.NON_MEDICAL: (
        r"non-?medical|gloves?|masks?|kits?|toiletr\w+|laundry|telephone|television|registration|attendant|binder|crepe|slings?\b"
        r"|thermometer|diapers?|slippers"
    ),
    Head.OTHER: r"others?|misc\w*|remaining|rest",
}


_COUNT = r"(?:\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten)"
_FOR_DAYS = re.compile(
    rf"\b{_COUNT}\s*(?:(?:full|whole)\s+)?(?:days?|nights?)\b|\b(?:a|one)\s+week\b(?!\s+(?:ago|back))",
    re.I,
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
    r"|\b(?:out )?of which\b|\bwith\b(?=\s+(?:₹|[Rr]s\.?)?\s*\d)"
    r"|(?<=[A-Za-z0-9)])(?<!\b[Rr]s)(?<!\b[Nn]o)(?<!\b[Dd]r)[.?!]\s+(?=[A-Za-z]))"
)


def _count_days(text: str) -> int:
    text = re.sub(r"\b(?:full|whole)\s+", "", text, flags=re.I)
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
    charges, days, _ = _read_bill(message, stay_days)
    return charges, days


def _read_bill(
    message: str, stay_days: Mapping[Head, int | None] | None
) -> tuple[dict[Head, int], dict[Head, int], int]:
    """The charges, the days and the whole bill if the message names it."""
    message = _ELIGIBLE_ROOM.sub(" ", _NONE_OF_IT.sub(" ", message))
    figures = read_figures(message)
    no_charge = (figures.get("sum_insured"), figures.get("cover_used"))
    including = _INCLUDING.search(message)  # "3,20,000 including the stent for 45,000"
    total = with_parts = (parse_amount(including[0]) or 0) if including else 0
    charges: dict[Head, int] = {}
    days: dict[Head, int] = {}
    daily: list[tuple[Head, int]] = []  # prices for one day, whose days may follow
    waiting: Head | None = None  # the "gloves" of "gloves and masks 5,000"
    label = ""  # "total" in "total: 48,000", and "deductible" in "deductible: 25,000"
    sentence_ended = False
    not_in_the_stay = False
    outside = 0  # tests before the stay and medicines after it are no part of the hospital's bill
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
        not_in_the_stay = bool(NOT_IN_THE_STAY.search(part)) or (
            not_in_the_stay and not sentence_ended
        )
        sentence_ended = end[:1] in (".", "!", "?", "\n")
        if daily and not head and not amounts and (more := _FOR_DAYS.search(part)):
            days.setdefault(daily[-1][0], _count_days(more[0]))  # "room 4,000 a day, 3 days"
            continue
        before, label = label, part if end.startswith(":") and not amounts and not head else ""
        counted = _COUNTED.search(rest)  # "two stents 40,000 each"
        if _LIMIT.search(part) or (_EACH.search(rest) and not counted):  # "1.2 lakh, 60,000 each"
            continue
        if amounts and _whole_bill(before, part, head, place < amounts[0].start("number")):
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
        if amount == with_parts or amount in no_charge:
            continue
        if times := _TIMES_N.search(rest):  # "Rs 6,000 x 4"
            days[head] = int(times[1])
        at = stay and re.search(r"\bat\s*(?:₹|rs\.?)?\s*$", rest[: near.start("number")], re.I)
        if counted:
            number = counted["n"].lower()
            times_n = int(number) if number.isdigit() else _WORDS.index(number) + 2
            charges[head] = charges.get(head, 0) + amount * times_n
        elif times or at or all_daily or _of_one_day(part):
            daily.append((head, amount))  # also "3 nights in a room at 6,000"
        else:
            charges[head] = charges.get(head, 0) + amount
            outside += amount if not_in_the_stay else 0
    _add_daily(charges, days, daily, _length_of_stay(message), stay_days or {})
    if charges and total > (listed := sum(charges.values()) - outside):
        charges[Head.OTHER] = charges.get(Head.OTHER, 0) + total - listed
    return charges, days, total


WHOLE_STAY = re.compile(
    r"\b(?:whole|entire|full) (?:stay|time)\b|\bin (?:all|total)\b|\baltogether\b|\bfor all\b", re.I
)
ANOTHER_CASE = re.compile(
    r"\b(?:another|new|next|different|separate) (?:claim|case|bill|admission|illness|hospitali[sz]ation)\b",
    re.I,
)


def names_a_daily_price(message: str) -> bool:
    return any(p.search(message) for p in (_A_DAY, _TIMES_DAYS, A_ROOM_AT, _ROOM_TIMES))


def read_new_total(message: str) -> int | None:
    """The whole bill in "what if the bill was 12 lakh?"."""
    return _read_bill(message, None)[2] or None


def _length_of_stay(message: str) -> int:
    if found := _IN_HOSPITAL.search(message):
        return _count_days(next(filter(None, found.groupdict().values())))
    found = (match[0] for match in _ANY_DAYS.finditer(message))  # "a day" belongs to a price
    lengths = {_count_days(days) for days in found if not re.match(r"an?\s", days, re.I)}
    return lengths.pop() if len(lengths) == 1 else 0  # "Three nights. The room was 4,500 a day."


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


def _of_one_day(part: str) -> bool:
    return any(p.search(part) for p in (_A_DAY, _TIMES_DAYS, A_ROOM_AT))


def _is_no_charge(before: str, part: str) -> bool:
    return bool(_NO_CHARGE.search(f"{before} {part}") or _NO_MONEY.search(part))


def _whole_bill(label: str, part: str, head: Head | None, head_first: bool) -> bool:
    """ "Total bill 1,85,000", "the bill is 1,50,000". "The doctor's bill" is one of the charges."""
    one_charge = head not in (None, Head.THEATRE) and head_first
    return bool(
        (not one_charge or re.search(r"\bbill with\b", part, re.I))
        and (_BILL.search(part) or (head is None and _BILL.search(label)))
        and not _PAYS.search(part)
    )


def _is_money(match: re.Match[str]) -> bool:
    """A bare number below a hundred is a count: "the first 2 were in ICU"."""
    amount = parse_amount(match[0]) or 0
    return bool(amount and (match["sign"] or match["unit"] or amount >= 10_000))


_BILL = re.compile(r"\bbills?\b|\btotal\b|\beverything\b|\baltogether\b|\ball inclusive\b", re.I)
_NONE_OF_IT = re.compile(  # "nothing non-medical in it", "no gloves billed"
    r"\b(?:no|nothing|without|zero)\s+(?:non-?medical|gloves|consumables)\b[^,.;)]*", re.I
)
NOT_IN_THE_STAY = re.compile(
    r"\bbefore (?:admission|that|the (?:admission|operation|surgery))\b|\bfollow-?\s?up\b"
    r"|\bafter (?:discharge|that|coming home|the (?:surgery|operation))\b",
    re.I,
)
_ANY_DAYS = re.compile(
    rf"(?<!after )(?<!before )(?<!within )(?:{_FOR_DAYS.pattern})(?!\s+(?:after|before|ago|later|back|old|wait))",
    re.I,
)
_PAYS = re.compile(r"\b(?:cover|insured|policy|premium|deductible|used|left|claimed)\b", re.I)
_COST = re.compile(
    r"\bhospital\s+(?:₹|rs\.?)?\s*\d|\b(?:costs?|charg(?:es?|ed)|package|paid|spent|fees?)\b", re.I
)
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
A_ROOM_AT = re.compile(  # "5 days in a 4,500 room": what a room is called by is its price for one day
    rf"\b(?:in|an?|the)\s+{AMOUNT.pattern}\s*(?:/-|rs\.?|rupees?)?\s*(?:(?:ac|private|single|sharing|general)\s+)*"
    r"(?:room|ward|icu)\b(?!\s+(?:rent|bill|charges?|total|limit))",
    re.I,
)
_ROOM_TIMES = re.compile(  # "room 5,000 x 6"
    rf"\b(?:room|ward|icu)\b[^.;,\d]{{0,20}}{AMOUNT.pattern}\s*[x×*]\s*\d{{1,2}}\b(?![,.]?\d)", re.I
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
    if total := _read_bill(message, None)[2]:
        return total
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
_COVER_WORD = r"(?:sum insured|sum assured|SI|cover|coverage|policy|plan|base(?! rate))\b"
_COVER_AFTER = re.compile(
    rf"\s*(?:(?:rupees?|of|base|health|family|floater|basic|individual)\s+)*{_COVER_WORD}",
    re.IGNORECASE,
)
# "Care Supreme 10L", "my ReAssure 2.0, 10 lakh"
_PRODUCT = re.compile(
    r"\b(?:supreme|secure|health guard|suraksha|lite|select|sanjeevani|mediclaim|medicare|premier|reassure(?: 2\.0)?|max|activ one"
    r"|new india|niva bupa|tata aig|hdfc ergo|digit|star)(?:\s+(?:plan|policy))?[\s,:(]*$",
    re.IGNORECASE,
)
_PLAN_WITH = re.compile(  # "our plan is Supreme with 15 lakh"
    r"\b(?:plan|policy)\b(?:(?!\b(?:bill|cost|paid|claim)\b)[^.;,?\d]){0,30}\b(?:with|of|for)\s*(?:₹|rs\.?)?\s*$",
    re.I,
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
        if not named and match["unit"] and match["unit"].lower()[0] in "lc":
            ahead = message[: match.start()]
            named = _PRODUCT.search(ahead) or _PLAN_WITH.search(ahead)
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
_EARLIER_CLAIM = re.compile(  # "they already paid 7 lakh in May", "the earlier claims add up to 2.3 lakh"
    r"\balready\b[^.?!]*\b(?:paid|claimed|settled|used|spent|given)\b|\b(?:paid|claimed|settled)\b[^.?!]*\balready\b"
    r"|\b(?:earlier|previous|other|first) claims?\b",
    re.IGNORECASE,
)
_OTHER_YEAR = re.compile(r"\b(?:last|previous|earlier) (?:policy )?year\b", re.IGNORECASE)
_DEDUCTIBLE = re.compile(  # "a deductible of 1 lakh", "I have a 25,000 deductible"
    rf"\bdeductible(?:\s+(?:is|of)|\s*[:=])?\s+({AMOUNT.pattern})", AMOUNT.flags
)
_ITS_DEDUCTIBLE = re.compile(
    rf"(?<![\d,.])({AMOUNT.pattern})\s+(?:(?:per|every|each|claim|annual|yearly|aggregate|voluntary|compulsory)\s+){{0,3}}deductible\b",
    AMOUNT.flags,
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
            if not found.keys() & {"cover_used", "cover_left"} and _EARLIER_CLAIM.search(sentence):
                amounts = [m for m in AMOUNT.finditer(sentence) if _is_money(m)]
                if amounts and (parse_amount(amounts[0][0]) or 0) != insured:
                    found["cover_used"] = parse_amount(amounts[0][0]) or 0
    return found


# What may stand between "no" and "deductible". "No idea about my deductible" does not say that there is none.
_BETWEEN = (
    r"(?:other|such|any|voluntary|annual|aggregate|compulsory|per|claim|shield|safeguard|extra|separate|optional|zone|or|and|nor"
    r"|co-?\s?pay(?:ments?)?|deductibles?|room|rent|limit|cap|add-?ons?|riders?|opted|chosen)"
)
_NO_FIGURE = {  # "no co-pay, no deductible", "no deductible or copay"
    fact: re.compile(
        rf"\b(?:no|without|zero|nil|not any)\s+(?:{_BETWEEN}[\s,/&]+){{0,5}}{word}", re.I
    )
    for fact, word in (("copay", "co-?pay"), ("deductible", "deductible"))
}
_EXTRAS_COVER = re.compile(  # what the insurers call the cover for gloves and masks
    r"\b(?:claim shield|safeguard|protect benefit|claim protect|consumables? (?:cover|benefit)"
    r"|add[- ]?ons?|extra (?:benefits?|covers?)|optional (?:benefits?|covers?|add[- ]?ons?))\b",
    re.I,
)


_ELIGIBLE_ROOM = re.compile(  # "the hospital's twin sharing is 6,000", "my room limit is 5,000"
    r"\b(?:twin[- ]sharing|(?:shared|eligible|entitled|allowed) (?:room|category|sharing)"
    r"|my (?:daily )?room (?:rent )?(?:limit|cap))\b[^.;,\d]{0,20}\b(?:is|costs?|was|at|for|of)\s+"
    rf"({AMOUNT.pattern})(?!\s*(?:%|per ?cent))",
    re.I,
)


_DEARER = re.compile(  # "bills doctors higher for the costlier rooms"
    r"\b(?:higher|more|extra|dearer)\b[^.]{0,45}\b(?:costl\w+|higher|bigger|better|dearer|expensive)\s+rooms?\b",
    re.I,
)
_SAME_PRICE = re.compile(
    r"\bsame\b[^.]{0,30}\b(?:fees?|prices?|charges?|rates?)\b[^.]{0,40}\b(?:rooms?|icu|wards?)\b",
    re.I,
)


# New India: who lives in zone 2 and is treated in Maharashtra or Gujarat pays a share of the claim.
_ZONE_ONE = "maharashtra|gujarat|mumbai|pune|nagpur|nashik|thane|ahmedabad|surat|vadodara|baroda|rajkot|gandhinagar|kolhapur"
_AT_HOME = re.compile(
    r"\b(?:our|my) (?:own|home) (?:city|town)\b|\b(?:we|i) (?:live|stay) (?:here|there|in \w+ (?:only|too))\b"
    r"|\bwhere (?:we|i) (?:live|stay)\b|\bnear (?:my|our) (?:house|home|place)\b|\bwe are from\b|\bnear home\b",
    re.I,
)


def read_own_covers(message: str) -> dict[str, Any]:
    """What the person says about the options of their own policy."""
    found: dict[str, Any] = {
        fact: 0 for fact, pattern in _NO_FIGURE.items() if pattern.search(message)
    }
    if re.search(r"\bzone\s*-?\s*(?:2|two|ii)\b", message, re.I) and (
        place := re.search(rf"\b(?:{_ZONE_ONE})\b", message, re.I)
    ):
        found["zone_copay"] = not re.search(rf"\b(?:live|stay|from) in {place[0]}", message, re.I)
    elif _AT_HOME.search(message):
        found["zone_copay"] = False
    plans = {plan.lower() for plan in _PLAN.findall(message)}
    if len(plans) == 1 and "?" not in _PLAN.split(message)[-1].split(".")[0]:
        found["plan"] = plans.pop()
    if room := _ELIGIBLE_ROOM.search(message):
        found["room_limit"] = parse_amount(room[1]) or 0
    for part in re.split(r"[.;?!]\s+|,\s+|\bbut\b", message):
        if _UNSURE.search(part) or "?" in part:
            continue
        same = _SAME_PRICE.search(part)
        if same and not _DENIED.search(part):
            found["same_price"] = True
        elif _DEARER.search(part) and not _DENIED.search(part):
            found["same_price"] = False
        if named := _EXTRAS_COVER.search(part):
            denied = bool(_DENIED.search(part[max(0, named.start() - 40) : named.start()]))
            general = re.match(r"add|extra|optional", named[0], re.I)
            if denied or not general:  # "I have an add-on" does not say which
                found["extras_covered"] = not denied
    return found


_PLAN = re.compile(  # "the silver plan", "Health Guard Silver"
    r"\b(silver|gold|platinum)\b(?=\s+(?:plan|variant|policy)\b|[\s,.]|$)", re.I
)
_WHAT_IF = re.compile(
    r"^\W*(?:(?:and |but )?(?:what )?if|suppose|assume|say|with|and with)\b", re.I
)


_LATER = re.compile(  # "and after 2 years?"
    r"\W*(?:(?:and|but|ok|so)\W+)*(?:after|in|with)\s+(?:\w+\s+){1,3}(?:years?|months?|days?)\W*$",
    re.I,
)


def changes_the_case(message: str) -> bool:
    """ "What if it was an accident?" and "3 years, no earlier illness" are about the case at hand."""
    told = re.split(r"(?<=[.!])\s+", message.strip())[0]  # "I also spent 6,200. Total now?"
    return bool(_WHAT_IF.match(message) or _LATER.match(message)) or not (
        told.endswith("?") or _QUESTION.match(told)
    )


_STAY = re.compile(r"\b(?:hospital|stay\w*|night|overnight|admi\w+|ward|discharged?)\b", re.I)
_DENIED = re.compile(
    r"\b(?:no|not|never|none|nothing|without|didn'?t|don'?t|wasn'?t|haven'?t|isn'?t)\b", re.I
)


_LENGTH = re.compile(  # "14 months", "1 yr 2 months", "two and a half yrs", "a year and half"
    r"\b(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"(?: and (?:a )?half)?[\s-]+(?:days?|weeks?|months?|years?|yrs?)\b(?: and (?:a )?half\b)?(?:(?: and)? \d+ months?\b)?"
    r"(?!\s+(?:policy|plan|term|cover|wait\w*)\b)",
    re.I,
)
_YEAR_OF = re.compile(
    r"\b(second|third|fourth|fifth|sixth|2nd|3rd|[4-6]th) (?:policy )?year\b", re.I
)
_YEARS = ("first", "second", "third", "fourth", "fifth", "sixth")
_HAS_POLICY = re.compile(
    r"\b(?i:polic(?:y|ies)|insur\w+|cover(?:ed)?|plan|bought|took|taken|renew\w*|joined|purchased|start(?:ed)? date"
    r"|with (?:them|you)|supreme|secure|health guard|sanjeevani|mediclaim|medicare|reassure|activ)\b|\bwith [A-Z]\w+"
)
_OF_THE_POLICY = re.compile(
    r"\bafter (?:(?:we|i) (?:took|bought|joined|started)|(?:buying|taking|getting) (?:the |this |my |our )?(?:policy|cover))\b",
    re.I,
)
_OTHER_LENGTH = re.compile(  # how long a stay, an illness or a rule lasts
    r"\b(?:hospital|admi\w+|stay\w*|nights?|room|icu|ward|discharge\w*|medicines?|tests?|scans?|aged?|son|daughter"
    r"|pain|trouble|began|begun|found|noticed|diagnos\w+|detected|showed|started having|wait\w*|each|every|per|after that"
    r"|before|premium|later|next)\b",
    re.I,
)
_BARE = re.compile(
    r"\W*(?:(?:only|now|just|about|over|nearly|almost|already|it|is|its|old|gone|done|over|completed?|running|still|since|for|in"
    r"|and|we|i|am|are|so|far|this|year|of|the|my|one|first|second|third)\W*)*",
    re.I,
)


_WILL_COMPLETE = re.compile(
    rf"\b(?:complet\w+|finish\w*|will be)\s+((?:{_LENGTH.pattern}))\s+(?:in|after)\s+(?:another\s+)?((?:{_LENGTH.pattern}))",
    re.I,
)


def read_time_covered(message: str) -> int | None:
    """How long the cover has run, in days, from a message that also holds other lengths of time."""
    if soon := _WILL_COMPLETE.search(message):  # "completes 2 years in two months time"
        whole, missing = in_days(soon[1]), in_days(soon[2])
        if whole and missing and whole > missing:
            return whole - missing
    if (found := time_covered(message)) and found[0]:
        return found[0]
    bare = None
    for part in re.split(r"[.;?!,]\s+|\bbut\b|\band\b(?! (?:a )?half| \d+ month)", message):
        if not (length := _LENGTH.search(part)):
            continue
        days = in_days(length[0])
        if not days or days > 11_000:  # thirty years: an age
            continue
        rest = part.replace(length[0], " ")
        if _OF_THE_POLICY.search(part) or (
            _HAS_POLICY.search(rest) and not _OTHER_LENGTH.search(rest)
        ):
            return days
        long = re.search(r"month|y(?:ea)?r", length[0], re.I)
        if long and bare is None and _BARE.fullmatch(rest.rstrip("?.! ")):
            bare = days
    if bare is None and (year := _YEAR_OF.search(message)):
        word = year[1].lower()
        number = int(word[0]) if word[0].isdigit() else _YEARS.index(word) + 1
        return round((number - 1) * 365.25)
    return bare


def in_days(length: str) -> int | None:
    """Also "two and a half years" and "a year and half"."""
    half = re.search(r"\band (?:a )?half\b", length, re.I)
    days = read_duration(re.sub(r"\s*\band (?:a )?half\b", "", length, flags=re.I))
    if half and days:
        days += 183 if re.search(r"y(?:ea)?rs?\b", length, re.I) else 15
    return days


_ONSET = re.compile(
    r"\b(?:start(?:ed)?|began|begun|found|noticed|diagnosed|detected|showed|came|first|appeared)\b",
    re.I,
)
_SINCE_WHEN = (  # the longest time ago that these words can mean, in days
    (r"yesterday|last night|this morning|today|suddenly", 2),
    (r"last week|this week", 14),
    (r"last month|this month", 62),
    (r"this year|this summer|this winter", 366),
    (r"last year", 731),
)


def began_after(message: str, covered: int | None) -> bool:
    """Whether the illness first showed when the cover already ran."""
    for part in re.split(r"[.;?!,]\s+", message):
        if not _ONSET.search(part) or _POLICY_BEGAN.search(part):
            continue
        if re.search(r"\bafter (?:i|we|he|she) (?:bought|took|joined|had bought)\b", part, re.I):
            return True
        if covered is None:
            continue
        ago = next((d for words, d in _SINCE_WHEN if re.search(rf"\b(?:{words})\b", part, re.I)), 0)
        if (told := _LENGTH.search(part)) and re.search(r"\b(?:ago|back)\b", part, re.I):
            ago = in_days(told[0]) or 0
        if ago and covered > ago:
            return True
    return False


_POLICY_BEGAN = re.compile(
    r"\b(?:policy|cover|insurance)\b[^.]*\b(?:start\w*|began)\b|\b(?:start\w*|began) (?:the |this |my )?policy\b",
    re.I,
)


_NEVER_ILL = re.compile(  # "no BP, sugar or heart issue ever", "first heart attack of my life"
    r"\bno (?!(?:i|we)\b)[^.;?!]{1,60}\bever\b|\bfirst\b[^.;?!]{1,40}\b(?:of|in) (?:my|his|her) life\b"
    r"|\b(?:were|was) (?:fine|healthy|fit)\b[^.;?!]{0,15}\bbefore\b",
    re.I,
)
_NONE_BEFORE = re.compile(
    r"\b(?:nothing|no(?! (?:i|we|he|she|it|they)\b)(?=\s\w))\b(?:(?!\b(?:but|had|have|has|with|polic(?:y|ies)|insurance|mediclaim|claims?|covers?)\b)[^.;?!]){0,60}"
    r"\bbefore (?:that|this|the (?:policy|cover)|buying|taking|(?:i|we|he|she) (?:bought|took|joined))\b",
    re.I,
)
_ACCIDENT = re.compile(
    r"\b(?:accident|fell(?! (?:ill|sick))|falling (?:off|from|down)"
    r"|(?:after|had|from|due to|because of) an? (?:bad |nasty )?fall(?! (?:in|of) (?:(?:the|his|her|my|their) )?(?!the\b|his\b|her\b|my\b|bath|toilet|kitchen|house|home|garden|shower|yard|park|street|road|stairs?|office|school)\w)|crash(?:ed)?|collision|hit by|slipped(?! dis[ck])"
    r"|tripped|skidded|knocked down|(?:tyre|pipe|cylinder|cooker|boiler|geyser|crackers?) (?:has |had )?burst|exploded|explosion|electric shock|bitten|(?:snake|dog) ?bite|hit (?:our|my|his|her) (?:car|bike|scooter|auto))\b",
    re.I,
)


_FELL_AS_A_VALUE = re.compile(
    r"\b(?:platelets?|counts?|levels?|pressure|sugar|oxygen|bp|h[ab]e?moglobin|hb|temperature|weight)\s+(?:\w+\s+){0,2}fell\b",
    re.I,
)
_NOT_ILLNESS = r"polic(?:y|ies)|insurance|mediclaim|claims?|covers?"


def read_situation(message: str) -> dict[str, Any]:
    """Facts about a treatment that stand in normal sentences, such as "3 years, no old illness".

    Only what is said plainly counts. A wrong fact here could end in a wrong "covered".
    """
    found: dict[str, Any] = {}
    time = read_time_covered(message)
    short = len(message.split()) <= 8  # the answer to our question: "3 years"
    if time is not None:
        found["days_covered"] = time
    for part in re.split(r"[,;.]\s+|\bbut\b|\band\b(?! a half)", message):
        denied = bool(_DENIED.search(part))
        guess = bool(_UNSURE.search(message))
        days = read_duration(part)
        nights = re.search(r"\b(?:\d+|one|two|three|four|five|six|seven) nights?\b", part, re.I)
        if (_STAY.search(part) or nights) and (
            days or nights or re.search(r"\bovernight\b|\d+ nights?", part, re.I)
        ):
            found["stay"] = "full" if (days or 1) >= 1 else "short"
        elif short and time is None and days is not None and not _OTHER_LENGTH.search(part):
            found["days_covered"] = days
        if re.search(r"\bday ?care\b|\bsame day\b", part, re.I):
            found["stay"] = "day_care"
        if _ACCIDENT.search(_FELL_AS_A_VALUE.sub("", part)):
            found["accident"] = not denied
        if re.search(
            r"\bpre-?\s?existing\b|\b(?:earlier|previous|old|existing) (?:illness|disease|condition|problem)",
            part,
            re.I,
        ) or had_before(part):
            if not guess:
                found["pre_existing"] = not denied
        elif re.search(
            rf"\bnever had\b(?! (?:an?y? )?(?:{_NOT_ILLNESS}))|\bfirst time\b|\b(?:no|nothing)\b(?:(?!\b(?:{_NOT_ILLNESS})\b)[^.])*\bbefore\b",
            part,
            re.I,
        ):
            found["pre_existing"] = False
        if re.search(
            r"(?<!was )(?<!were )(?<!been )\btold(?! (?:me|us|my)\b)|\btell (?:them|the (?:insurer|company))\b|\bn[o']t tell\b|\b(?:declared?|disclosed?|informed?|mention(?:ed)?)\b",
            part,
            re.I,
        ):
            found["declared"] = not denied
        if denied and re.search(
            r"\b(?:alcohol|drugs?|crime|special|drink(?:s|ing)?|drank|drunk)\b", part, re.I
        ):
            found["special"] = False
        elif re.search(r"\b(?:was|were|been) (?:drunk|drinking)\b", part, re.I):
            found["special"] = True
    if re.search(
        r"\b(?:not|no|wasn'?t|never) (?:an? |any |due to an? |because of an? )?accident",
        message,
        re.I,
    ):
        found["accident"] = False
    if _NONE_BEFORE.search(message) or _NEVER_ILL.search(
        message
    ):  # "no heart problem, sugar or BP before I bought it"
        found["pre_existing"] = False
    if "pre_existing" not in found and began_after(message, found.get("days_covered")):
        found["pre_existing"] = False
    return found
