"""Find a quote in a text, allowing only harmless differences.

Spaces, line breaks, table separators, dashes, quotation marks and letter case may differ. Every
other character must match. In particular there is no general Unicode clean-up, because that would
turn "5,000²" (a footnote mark) into "5,0002".

OCR confuses the letters i and l, and sometimes adds an accent ("actuaí" for "actual"). These letters
therefore count as the same one. The digit 1 never does.
"""

import re
from functools import lru_cache

_SAME = {
    **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
    **dict.fromkeys("\u2018\u2019\u201a\u201b\u2032`\u00b4", "'"),
    **dict.fromkeys("\u201c\u201d\u201e\u201f\u2033", '"'),
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u00ad": "",
    "\u200b": "",
    "|": " ",
    **dict.fromkeys("\u00ec\u00ed\u00ee\u00ef", "i"),
}


def normalise(text: str) -> tuple[str, list[int]]:
    """Return the cleaned text and, for each of its characters, the position it came from."""
    out: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        replacement = _SAME.get(char)
        if replacement is None:
            lowered = char.lower()
            replacement = " " if char.isspace() else lowered if len(lowered) == 1 else char
        for piece in replacement:
            if piece == " " and (not out or out[-1] == " "):
                continue
            out.append(piece)
            origin.append(index)
    if out and out[-1] == " ":
        out.pop()
        origin.pop()
    return "".join(out), origin


@lru_cache(maxsize=8)
def _searchable(text: str) -> tuple[str, list[int]]:
    """A whole policy is cleaned once, and then many quotes are looked up in it."""
    clean, origin = normalise(text)
    return clean.replace("i", "l"), origin


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Return the first place where `quote` stands in `text` as whole words and numbers."""
    clean, origin = _searchable(text)
    wanted = normalise(quote)[0].strip(" \"'").replace("i", "l")
    if not wanted:
        return None
    at = clean.find(wanted)
    while at != -1:
        end = at + len(wanted)
        if _boundary(clean, at) and _boundary(clean, end):
            return origin[at], origin[end - 1] + 1
        at = clean.find(wanted, at + 1)
    return None


def _boundary(text: str, at: int) -> bool:
    """False inside a word or a number, so "5,000" is not found inside "15,000" or "5,000.50"."""
    if at <= 0 or at >= len(text):
        return True
    before, after = text[at - 1], text[at]
    if before.isalnum() and after.isalnum():
        return False
    around = text[max(0, at - 2) : at + 2]
    return not re.search(r"\d[.,]\d", around)
