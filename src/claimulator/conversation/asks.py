"""The questions that can sharpen an answer, which replies fit, and how a typed reply is read."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from claimulator.conversation import understanding as read
from claimulator.dates import read_date, read_duration
from claimulator.money import rupees
from claimulator.reasoning.claim import UNSURE


@dataclass(frozen=True, slots=True)
class Ask:
    """One question to the person. The options are shown as ready-made replies."""

    text: str
    input: str  # "choice", "amount", "number" or "duration"
    options: tuple[tuple[str, Any], ...] = ()


_YES_NO = (("Yes", True), ("No", False), ("Not sure", UNSURE))
ASKS: dict[str, Ask] = {
    "days_covered": Ask("How long have you had health cover without a break?", "duration",
        (("6 months", 183), ("1 year", 366), ("Over 3 years", 1200))),
    "start_date": Ask("On which date did your cover first start?", "duration"),
    "accident": Ask("Did an accident cause it?", "choice", _YES_NO),
    "pre_existing": Ask("Did you have this condition, or signs of it, before you bought the policy?",
        "choice", _YES_NO),
    "declared": Ask("Did you tell the insurer about it when you applied?", "choice", _YES_NO),
    "stay": Ask("How long is the hospital stay?", "choice",
        (("24 hours or more", "full"), ("Day care procedure", "day_care"),
         ("Less than 24 hours", "short"))),
    "special": Ask("Is any of these involved: alcohol or drugs, self-harm, a crime, war, or sport as a"
        " paid professional?", "choice", _YES_NO),
    "sum_insured": Ask("What is your sum insured? It is on your policy schedule.", "amount",
        (("₹5 lakh", rupees(500_000)), ("₹10 lakh", rupees(1_000_000)),
         ("₹25 lakh", rupees(2_500_000)))),
    "ward_days": Ask("How many days were in a normal room?", "number"),
    "icu_days": Ask("How many days were in the ICU?", "number"),
    "room_limit": Ask("Does your policy schedule show a daily room limit in rupees?", "amount",
        (("No limit", "none"), ("Not sure", UNSURE))),
    "icu_limit": Ask("What is the most your policy pays for one ICU day, in rupees?", "amount",
        (("No limit", "none"), ("Not sure", UNSURE))),
    "deductible": Ask("Does your schedule show a deductible? If so, how much of it counts for this claim?",
        "amount", (("No", 0), ("Not sure", UNSURE))),
    "copay": Ask("Does your schedule show a co-payment? If so, how many percent?", "number",
        (("No", 0), ("10%", 10), ("20%", 20), ("Not sure", UNSURE))),
    "zone_copay": Ask("Is yours a Zone 2 policy, with treatment in Maharashtra or Gujarat?",
        "choice", _YES_NO),
    "extras_covered": Ask("Does your schedule list a cover for gloves, kits and other non-medical items?",
        "choice", _YES_NO),
    "same_price": Ask("Does the hospital charge the same doctor and surgery fees in every room type?",
        "choice", _YES_NO),
}  # fmt: skip
SITUATION = {
    "days_covered",
    "start_date",
    "accident",
    "pre_existing",
    "declared",
    "stay",
    "special",
}
MAX_PAISE = 10**13


def read_reply(fact: str, message: str) -> tuple[str, Any] | None:
    """The fact and value in a typed reply. None if the message does not answer our question.

    The fact can differ from the one we asked: a start date also says how long cover has run.
    """
    for label, value in ASKS[fact].options:
        if message.lower().strip(" .!") == label.lower():
            return fact, value
    if message.endswith("?"):
        return None
    if read.read_yes_no(message) == UNSURE:
        return fact, UNSURE
    if fact in ("days_covered", "start_date"):
        start = read_date(message)
        if start and date(1950, 1, 1) <= start <= date.today():
            return "start_date", start.isoformat()
    if fact in ("deductible", "copay") and read.read_own_covers(message).get(fact) == 0:
        return fact, 0  # "no deductible, and medicines were 30,000"
    value = _value(fact, message)
    return None if value is None else (fact, value)


def _value(fact: str, message: str) -> Any:
    none = {"room_limit": "none", "icu_limit": "none", "deductible": 0, "copay": 0}
    match ASKS[fact].input:
        case "choice":
            return _stay(message) if fact == "stay" else read.read_yes_no(message)
        case "duration":
            days = read_duration(message)
            return days if days is not None and days <= 40_000 else None
        case "amount":
            amount = read.read_amount(message)
            most = MAX_PAISE
        case _:
            found = re.search(r"\d{1,3}", message)
            amount = int(found[0]) if found else None
            most = 100 if fact == "copay" else 366
    if amount is None and read.read_yes_no(message) is False:
        return none.get(fact)  # "No" to "Does your schedule show a limit?"
    return amount if amount is not None and 0 <= amount <= most else None


def _stay(message: str) -> str | None:
    if re.search(r"day ?care|same day", message, re.I):
        return "day_care"
    if hours := re.search(r"(\d+)\s*(?:hours?|hrs?)", message, re.I):
        return "full" if int(hours[1]) >= 24 else "short"
    return "full" if read_duration(message.lower().replace("night", "day")) else None
