"""Checked rule packs, matched by UIN and proven again in the person's own file.

A pack is only a proposal. Each term is used only if every one of its quotes stands in the file
that was opened. A changed or fake file therefore loses the terms that no longer match.
"""

import re
import tomllib
from functools import lru_cache
from importlib.resources import files
from typing import Any

from claimulator.documents.model import Document
from claimulator.knowledge.terms import Evidence, PolicyRules, Status, Term, WaitRule, locate

UIN = re.compile(r"\b[A-Z]{3}(?:HLIP|HLGP|HMIP|HMGP|PAIP|TIOP|IP|TGDP)[A-Z]?\d{5}V\d{6}\b")


@lru_cache(maxsize=1)
def _packs() -> dict[str, dict[str, Any]]:
    packs = {}
    for file in (files("claimulator.knowledge") / "rule_packs").iterdir():
        if file.name.endswith(".toml"):
            pack = tomllib.loads(file.read_text("utf-8"))
            packs |= {uin: pack for uin in pack["uins"]}
    return packs


def supported() -> list[str]:
    return sorted({f"{pack['product']} ({pack['insurer']})" for pack in _packs().values()})


def find_uins(document: Document) -> list[str]:
    """UINs in the repeated page margins first, because the body may name other products."""
    squeezed = re.sub(r"(?<=[A-Z0-9])\s(?=V\d{6})", "", f"{document.margins}\n{document.text}")
    return list(dict.fromkeys(UIN.findall(squeezed)))


def load(document: Document) -> PolicyRules | None:
    """Return the checked rules for this document, or None if no pack belongs to it."""
    uins = find_uins(document)
    pack = _packs().get(uins[0]) if uins else None
    if pack is None:
        return None
    problems: list[str] = []

    def prove(key: str, item: dict[str, Any]) -> Term:
        evidence = [locate(document, quote) for quote in item["quotes"]]
        if not all(evidence):
            problems.append(key)
            return Term(key, Status.NOT_STATED)
        proven = tuple(e for e in evidence if e)
        return Term(key, Status.STATED, item["value"], item["summary"], proven)

    waits = []
    for rule in pack.get("waits", ()):
        heading = locate(document, rule["quote"])
        if heading is None:
            problems.append(f"wait {rule['months']}")
            continue
        groups: dict[str, dict[str, Evidence]] = {"listed": {}, "maybe": {}}
        for group, items in groups.items():
            for treatment, quote in rule.get(group, {}).items():
                found = locate(document, quote, heading.start) or locate(document, quote)
                if found:
                    items[treatment] = found
                else:
                    problems.append(f"wait {rule['months']} {treatment}")
        exempt = rule.get("accident_exempt", True)
        waits.append(WaitRule(rule["months"], heading, groups["listed"], groups["maybe"], exempt))

    terms = {key: prove(key, item) for key, item in pack["terms"].items()}
    sublimits = {
        key: prove(f"sublimit {key}", item) for key, item in pack.get("sublimits", {}).items()
    }
    limited = {key: prove(f"limited {key}", item) for key, item in pack.get("limited", {}).items()}
    return PolicyRules(
        pack["product"], pack["insurer"], uins[0],
        verified=not problems, terms=terms, waits=tuple(waits), sublimits=sublimits,
        limited=limited,
        problems=tuple(problems),
    )  # fmt: skip
