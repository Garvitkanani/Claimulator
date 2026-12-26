"""The shared shape of every document: words with positions, and one text built from them.

Digital PDFs, scans and photos all end up here. Any range of the text can be turned back into
boxes on the page, which is how a quote becomes a highlight.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any


class DocumentError(Exception):
    """A file cannot be used. The message is written for the person."""


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle on a page. Coordinates run from 0 to 1, with the origin at the top left."""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    box: Box
    size: float = 0.0
    bold: bool = False
    gap: str = " "  # what separates this word from the one before it


@dataclass(frozen=True, slots=True)
class PageInfo:
    number: int
    scanned: bool
    confidence: float = 1.0  # average OCR confidence; 1 for digital text


@dataclass(frozen=True, slots=True)
class Line:
    start: int
    end: int
    text: str
    page: int
    size: float
    bold: bool
    x0: float
    table: bool  # a table row, also when only one of its cells holds text


class Document:
    id = ""  # given by the library, so that every quote knows where it stands

    def __init__(self, words: Sequence[Word], pages: Sequence[PageInfo], margins: str = "") -> None:
        self.words = tuple(words)
        self.pages = tuple(pages)
        self.margins = margins  # repeated page headers and footers, kept out of the text
        parts: list[str] = []
        self._starts: list[int] = []
        length = 0
        for word in self.words:
            gap = word.gap if parts else word.gap.lstrip()
            parts += [gap, word.text]
            self._starts.append(length + len(gap))
            length += len(gap) + len(word.text)
        self.text = "".join(parts)

    @property
    def scanned(self) -> bool:
        return any(page.scanned for page in self.pages)

    def words_in(self, start: int, end: int) -> tuple[Word, ...]:
        first = max(0, bisect_right(self._starts, start) - 1)
        if self._starts and self._starts[first] + len(self.words[first].text) <= start:
            first += 1
        return self.words[first : bisect_left(self._starts, end)]

    def page_at(self, offset: int) -> int:
        words = self.words_in(offset, offset + 1) or self.words_in(offset, len(self.text))
        return words[0].box.page if words else 1

    def locate(self, start: int, end: int) -> list[Box]:
        """One box for each visual line in the range."""
        boxes: list[Box] = []
        for word in self.words_in(start, end):
            box = word.box
            last = boxes[-1] if boxes else None
            middle = (box.y0 + box.y1) / 2
            if (
                last
                and last.page == box.page
                and "|" not in word.gap
                and last.y0 <= middle <= last.y1
                and box.x0 >= last.x0
            ):
                boxes[-1] = Box(
                    box.page, last.x0, min(last.y0, box.y0), box.x1, max(last.y1, box.y1)
                )
            else:
                boxes.append(box)
        return boxes

    def lines(self) -> Iterator[Line]:
        first = 0
        for index in range(1, len(self.words) + 1):
            if index < len(self.words) and "\n" not in self.words[index].gap:
                continue
            words = self.words[first:index]
            start = self._starts[first]
            end = self._starts[index - 1] + len(words[-1].text)
            yield Line(
                start,
                end,
                self.text[start:end],
                words[0].box.page,
                max(word.size for word in words),
                all(word.bold for word in words),
                words[0].box.x0,
                " | " in self.text[start:end]
                or (index < len(self.words) and "|" in self.words[index].gap.partition("\n")[0]),
            )
            first = index

    def to_data(self) -> dict[str, Any]:
        return {
            "words": [
                [w.text, w.gap, w.size, int(w.bold), w.box.page]
                + [round(v, 4) for v in (w.box.x0, w.box.y0, w.box.x1, w.box.y1)]
                for w in self.words
            ],
            "pages": [[p.number, p.scanned, p.confidence] for p in self.pages],
            "margins": self.margins,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "Document":
        words = [
            Word(text, Box(page, *box), size, bool(bold), gap)
            for text, gap, size, bold, page, *box in data["words"]
        ]
        return cls(words, [PageInfo(*page) for page in data["pages"]], data["margins"])
