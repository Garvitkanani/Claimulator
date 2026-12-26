"""What kind of document this is. It decides which rules apply, and what may be saved."""

import re
from enum import StrEnum

from claimulator.documents.model import Document
from claimulator.knowledge.packs import find_uins
from claimulator.money import AMOUNT


class Nature(StrEnum):
    POLICY = "policy"  # the long policy wording
    SCHEDULE = "schedule"  # the page with the person's name and sum insured
    BILL = "bill"  # never saved, see the storage rules
    OTHER = "other"


_BILL = re.compile(r"\b(?:bill|invoice|receipt|cash memo)\b", re.IGNORECASE)
_TOTAL = re.compile(r"\b(?:total|amount (?:due|payable|paid)|net payable)\b", re.IGNORECASE)
_INSURANCE = re.compile(
    r"\b(?:sum insured|insured person|waiting period|pre-existing|hospitali[sz]ation|policyholder"
    r"|co-?payment|cumulative bonus)\b",
    re.IGNORECASE,
)
_SCHEDULE = re.compile(
    r"\b(?:policy|certificate|insurance)\s+(?:schedule|certificate)\b|\bcertificate of insurance\b"
    r"|\bpolicy\s+(?:no|number)\b",
    re.IGNORECASE,
)
SHORT = 15_000  # characters; a policy wording is several times longer


def nature(document: Document) -> Nature:
    text = document.text
    insurance = len(_INSURANCE.findall(text))
    if len(text) < SHORT and _SCHEDULE.search(text) and re.search(r"sum insured", text, re.I):
        return Nature.SCHEDULE
    if insurance >= 8 or (insurance >= 2 and find_uins(document)):
        return Nature.POLICY
    amounts = sum(1 for m in AMOUNT.finditer(text) if len(re.sub(r"\D", "", m["number"])) >= 3)
    if len(text) < SHORT and _BILL.search(text[:1500]) and _TOTAL.search(text) and amounts >= 3:
        return Nature.BILL
    return Nature.OTHER
