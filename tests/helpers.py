"""Small invented policies, so that tests need no private files and no models."""

import io
import json
import textwrap
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from claimulator.conversation.library import Doc, understand
from claimulator.documents.model import Box, Document, PageInfo, Word
from claimulator.reasoning.runtime import Reply


def document(text: str, margins: str = "") -> Document:
    words = []
    for row, line in enumerate(text.strip().splitlines()):
        for column, part in enumerate(line.split()):
            box = Box(1 + row // 40, column / 30, (row % 40) / 45, (column + 1) / 30, 1 / 45)
            words.append(Word(part, box, 10.0, False, " " if column else "\n"))
    pages = 1 + len(text.splitlines()) // 40
    return Document(words, [PageInfo(n + 1, False) for n in range(pages)], margins)


def pack(name: str) -> dict[str, Any]:
    path = files("claimulator.knowledge") / "rule_packs" / f"{name}.toml"
    return tomllib.loads(path.read_text("utf-8"))


EXTRA = """
Expenses for treatment directly arising from an attempt to commit a breach of law with criminal intent.
Medical treatment expenses traceable to childbirth except ectopic pregnancy.
Expenses for cosmetic surgery or any treatment to change appearance unless for reconstruction.
Expenses related to sterility and infertility.
"""


def policy(name: str, without: str = "") -> Document:
    """A text that holds every quote of a pack, and nothing else."""
    data = pack(name)
    lines = []
    for item in [
        t for part in ("terms", "sublimits", "limited") for t in data.get(part, {}).values()
    ]:
        lines += [f"{quote}." for quote in item["quotes"]]
    for wait in data.get("waits", ()):
        lines.append(wait["quote"])
        lines += [*wait["listed"].values(), *wait.get("maybe", {}).values()]
    text = "\n".join([*lines, EXTRA])
    if without:
        assert without in text
        text = text.replace(without, "")
    return document(text, margins=f"UIN: {data['uins'][0]}")


def pdf(text: str) -> bytes:
    """A small digital PDF, written by hand so that tests need no PDF library for writing."""
    rows = [row for line in text.splitlines() for row in (textwrap.wrap(line, 90) or [""])]
    pages = [rows[i : i + 50] for i in range(0, len(rows), 50)]
    objects = [
        "",
        "",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for page in pages:
        lines = "".join(f"({_escape(row)}) Tj T*\n" for row in page)
        stream = f"BT /F1 10 Tf 14 TL 50 780 Td\n{lines}ET"
        objects.append(f"<< /Length {len(stream.encode('cp1252'))} >>\nstream\n{stream}\nendstream")
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R"
            f" >> >> /Contents {len(objects)} 0 R >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[0] = "<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = bytearray(b"%PDF-1.4\n")
    places = []
    for number, body in enumerate(objects, start=1):
        places.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("cp1252")
    table = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{place:010d} 00000 n \n" for place in places).encode()
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF".encode()
    return bytes(out)


def _escape(row: str) -> str:
    return row.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


class Scripted:
    """Stands in for the model and gives prepared replies in order."""

    def __init__(self, *replies):
        self.replies = list(replies)

    def ask(self, *_, on_text=lambda text: None, **__):
        reply = self.replies.pop(0)
        text = reply if isinstance(reply, str) else json.dumps(reply)
        on_text(text)
        return Reply(text, True, 0, 0.0)


def policy_pdf(name: str = "arogya_digit") -> bytes:
    """The invented policy as a file, with its version number so that its pack fits."""
    return pdf(f"{policy(name).text}\nUIN: {pack(name)['uins'][0]}")


def sample(name: str) -> str:
    """One of the invented documents that the evaluation uses too."""
    return (Path(__file__).parents[1] / "evals" / "documents" / f"{name}.txt").read_text("utf-8")


def doc(source: str | Document, key: str = "", name: str = "", **profile: Any) -> Doc:
    """An opened document, as the library hands it to a chat."""
    text = document(source) if isinstance(source, str) else source
    text.id = key or f"doc{abs(hash(text.text)) % 10**6}"
    opened = understand(text, name)
    opened.profile = opened.profile | profile
    return opened


def photo(table: list[tuple[str, ...]], tilt: float = 0) -> bytes:
    image = Image.new("RGB", (1100, 90 + 60 * len(table)), "white")
    draw = ImageDraw.Draw(image)
    for number, row in enumerate(table):
        for x, text in zip((50, 520, 760), row, strict=False):
            draw.text((x, 40 + 60 * number), text, fill="black", font_size=32)
    out = io.BytesIO()
    image.rotate(tilt, expand=True, fillcolor="white").save(out, "PNG")
    return out.getvalue()
