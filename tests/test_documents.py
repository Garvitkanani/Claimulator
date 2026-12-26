"""Document text, positions and quote matching."""

import io
import subprocess
import sys
import textwrap
import time

import pytest
from hypothesis import given
from hypothesis import strategies as st
from PIL import Image, ImageDraw
from tests.helpers import document, pdf, photo

from claimulator.documents import reader
from claimulator.documents.matching import find_quote, normalise
from claimulator.documents.model import Box, Document, DocumentError, Word
from claimulator.documents.reader import (
    _may_be_a_table_line,
    _place_table,
    _row_words,
    _Unit,
    _words_of,
    read_pdf,
    render_page,
    to_pdf,
)
from claimulator.progress import Stopped


def test_a_range_of_text_becomes_boxes_one_per_line():
    doc = document("alpha beta gamma\ndelta epsilon")
    start = doc.text.index("beta")
    boxes = doc.locate(start, doc.text.index("epsilon") + 7)
    assert len(boxes) == 2
    assert doc.words_in(start, start + 1)[0].text == "beta"


def test_a_document_survives_storage():
    doc = document("one two\nthree")
    again = Document.from_data(doc.to_data())
    assert again.text == doc.text
    assert again.pages == doc.pages


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        ("up to  2% of\nthe Sum Insured", "Up to 2% of the sum insured"),
        ("the insured\u2019s co\u2013payment", "the insured's co-payment"),
        ("Basic | 1% per day", "basic 1% per day"),
        ("a \ufb01xed period", "a fixed period"),
    ],
)
def test_harmless_differences_are_allowed(text, quote):
    assert find_quote(text, quote)


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        ("maximum of Rs. 15,000", "5,000"),
        ("maximum of Rs. 5,000.50", "5,000"),
        ("limit of 5,000\u00b2 a day", "5,0002"),
        ("covers 1\u00bd days", "11/2 days"),
        ("is not covered", "is covered"),
        ("unless stated", "stated otherwise"),
        ("24 months", "2 months"),
        ("anything", "  "),
    ],
)
def test_real_differences_are_not(text, quote):
    assert find_quote(text, quote) is None


@given(st.text(max_size=80))
def test_every_cleaned_character_knows_where_it_came_from(text):
    clean, origin = normalise(text)
    assert len(clean) == len(origin)
    assert all(0 <= i < len(text) for i in origin)
    assert origin == sorted(origin)


def _photo() -> bytes:
    image = Image.new("RGB", (1200, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.text((60, 60), "Room rent limit is Rs. 5,000 per day", fill="black", font_size=48)
    draw.text((60, 180), "Waiting period 36 months", fill="black", font_size=48)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_a_photo_is_read_with_positions():
    pdf = to_pdf([_photo()])
    doc = read_pdf(pdf)
    assert doc.scanned
    found = find_quote(doc.text, "Rs. 5,000 per day") or find_quote(doc.text, "Rs.5,000 per day")
    assert found
    assert doc.locate(*found)[0].y1 < 0.5
    assert "36 months" in doc.text
    assert render_page(pdf, 1, 300)[:2] == b"\xff\xd8"


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7 broken", b"\x89PNG broken"])
def test_bad_files_give_a_plain_message(data):
    with pytest.raises(DocumentError):
        read_pdf(to_pdf([data]))


def test_two_pdfs_at_once_are_refused():
    with pytest.raises(DocumentError):
        to_pdf([b"%PDF-1", b"%PDF-1"])


def test_a_letter_misread_by_ocr_still_matches_but_a_digit_does_not():
    assert find_quote("bears to the actuaí rate per day", "bears to the actual rate per day")
    assert find_quote("covered for l0 days", "covered for 10 days") is None
    assert find_quote("is covered", "is not covered") is None


def test_a_cell_that_spans_rows_counts_for_the_lower_rows_too():
    def cell(column, top, bottom):
        return Box(1, column / 4, top / 10, (column + 1) / 4, bottom / 10)

    def word(text, column, row):
        box = Box(1, column / 4 + 0.02, row / 10 + 0.02, column / 4 + 0.1, row / 10 + 0.08)
        return _Unit(box.x0, box.y0, box.x1, box.y1, [Word(text, box, 10.0, False, " ")])

    units = [word("5L", 0, 0), word("10L", 0, 1), word("AnyRoom", 1, 0)]
    grid = [[cell(0, 0, 1), cell(1, 0, 2)], [cell(0, 1, 2), None]]
    rows = sorted(_place_table(units, grid), key=lambda unit: unit.middle)
    text = ["".join(w.gap + w.text for w in _row_words([r])).strip() + r.tail for r in rows]
    assert text == ["5L | AnyRoom", "10L | [as above]"]


def test_the_shapes_of_a_watermark_are_no_table_lines():
    letter = {"object_type": "curve", "width": 40, "height": 30, "stroke": False}
    assert not _may_be_a_table_line(letter)
    assert _may_be_a_table_line(letter | {"height": 0.5})  # a line that was drawn as a curve
    assert _may_be_a_table_line(letter | {"stroke": True})  # a cell with an outline


def test_text_outside_the_visible_page_is_not_read():
    # Some files are cut out of a larger sheet. The rest of the sheet is still in the file.
    shifted = pdf("This stands on the page").replace(b"50 780 Td", b"50 780 Td 700 0 Td", 1)
    page = pdf("This stands on the page")
    assert "stands" in read_pdf(page).text
    with pytest.raises(DocumentError):
        read_pdf(shifted)


def test_words_that_ran_together_are_cut_by_the_size_of_the_letters():
    class Page:
        def __init__(self, *words: str) -> None:
            self.words = words

        def extract_words(self, x_tolerance_ratio: float = 0, **_: object) -> list[dict[str, str]]:
            return [{"text": "cut"}] if x_tolerance_ratio else [{"text": w} for w in self.words]

    glued = "TheborrowerauthorizestheBanktoverify"
    assert _words_of(Page(glued, glued, glued)) == [{"text": "cut"}]
    assert len(_words_of(Page("Laparoscopicpyloromyotomy", "is", "paid"))) == 3


GOOD = pdf("Room rent up to 5,000 a day\n" * 60)  # two pages


def _image(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("1", (width, height), 1).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize(
    "data",
    [
        GOOD[:50],
        GOOD[: len(GOOD) // 2],
        GOOD.replace(b"[0 0 595 842]", b"[0 0 0 0]"),
        GOOD.replace(b"[0 0 595 842]", b"[a b c]"),
        GOOD.replace(b"[0 0 595 842]", b"[0 0 595]"),
        GOOD.replace(b"/MediaBox [0 0 595 842]", b""),
        pdf(""),
        _image(20000, 2),
        _image(20000, 20000),  # Pillow itself refuses this one
        _image(9000, 9000),
    ],
)
def test_broken_and_absurd_files_give_one_calm_sentence(data):
    with pytest.raises(DocumentError) as raised:
        read_pdf(to_pdf([data]))
    assert 10 < len(str(raised.value)) < 100
    assert "Error" not in str(raised.value)


def test_a_broken_page_cannot_be_drawn_but_says_so_calmly():
    with pytest.raises(DocumentError):
        render_page(GOOD[:200], 1, 400)


def test_a_page_of_absurd_size_is_drawn_small():
    huge = GOOD.replace(b"[0 0 595 842]", b"[0 0 9999999 9999999]")
    assert max(Image.open(io.BytesIO(render_page(huge, 1, 400))).size) <= 4000


def test_a_very_long_pdf_is_refused_before_it_is_read():
    seen = []
    with pytest.raises(DocumentError, match="250 pages"):
        read_pdf(pdf("a line\n" * 50 * 300), on_page=lambda page, of: seen.append(page))
    assert not seen


def test_a_pdf_may_start_with_a_few_other_bytes():
    assert "5,000" in read_pdf(to_pdf([b"\xef\xbb\xbf\r\n" + GOOD])).text


def test_a_warning_about_a_file_never_quotes_it():
    """In a process of its own, because pytest catches what would appear on the screen."""
    code = (
        "import logging, claimulator.documents.reader;"
        "logging.getLogger('pdfminer.pdfinterp').warning('Rahul')"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, check=True)
    assert run.stdout + run.stderr == b""


TYPED = "This sentence was typed and never scanned. " * 18  # more than 600 letters
IMAGE = "q 595 0 0 842 0 0 cm /I Do Q\n"


def _over_an_image(content: str) -> bytes:
    """One page with an image that can cover it. `content` says what is drawn, and in which order."""
    image = "ff" * 300 + ">"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources"
        " << /Font << /F1 5 0 R >> /XObject << /I 6 0 R >> /ExtGState << /G << /ca 0 >> >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /XObject /Subtype /Image /Width 10 /Height 10 /BitsPerComponent 8 /ColorSpace"
        f" /DeviceRGB /Filter /ASCIIHexDecode /Length {len(image)} >>\nstream\n{image}\nendstream",
    ]
    body = "".join(f"{n} 0 obj\n{text}\nendobj\n" for n, text in enumerate(objects, start=1))
    return f"%PDF-1.4\n{body}trailer << /Size 7 /Root 1 0 R >>\n%%EOF".encode()


def _text(words: str, mode: int = 0) -> str:
    lines = "".join(f"({line}) Tj T*\n" for line in textwrap.wrap(words, 60))
    return f"BT /F1 10 Tf 14 TL {mode} Tr 50 780 Td\n{lines}ET\n"


@pytest.mark.parametrize(
    ("content", "scan"),
    [
        (IMAGE + _text(TYPED, mode=3), True),  # hidden text of a scanner
        (_text(TYPED) + IMAGE, True),  # the same, hidden beneath the image
        ("/G gs " + IMAGE + _text(TYPED), True),  # the same, fully transparent
        (IMAGE + _text("Received on 3 May") + _text(TYPED, mode=3), True),  # with a stamp on it
        (IMAGE + _text("Page 4 of 12"), True),
        (IMAGE + _text("Digitally signed by the manager of the branch. " * 6), True),
        (IMAGE + _text(TYPED), False),  # a letterhead or a watermark
        (IMAGE + _text(TYPED) + _text("Hidden words", mode=3), False),
        (_text(TYPED), False),
    ],
)
def test_a_large_image_makes_a_scan_unless_text_is_seen_on_top_of_it(monkeypatch, content, scan):
    monkeypatch.setattr(reader, "_ocr_units", lambda *_: (_line("read by OCR"), 0.9))
    doc = read_pdf(_over_an_image(content))
    assert doc.scanned is scan
    assert ("read by OCR" in doc.text) is scan
    assert ("typed and never scanned" in doc.text) is not scan


def _line(text: str) -> list[_Unit]:
    box = Box(1, 0.1, 0.4, 0.5, 0.42)
    return [_Unit(0.1, 0.4, 0.5, 0.42, [Word(text, box)])]


def test_pages_that_are_read_side_by_side_keep_their_order(monkeypatch):
    """The first page takes longest. Progress still counts up, and the text keeps its order."""

    def slow(data, number, password):
        time.sleep(0.3 / number)
        box = Box(number, 0.1, 0.4, 0.2, 0.42)
        return [_Unit(0.1, 0.4, 0.2, 0.42, [Word(f"page{number}", box)])], number / 10

    monkeypatch.setattr(reader, "_is_scan", lambda page: page.page_number != 3)
    monkeypatch.setattr(reader, "_ocr_units", slow)
    seen = []
    doc = read_pdf(pdf("digital\n" * 50 * 5), on_page=lambda page, of: seen.append((page, of)))
    assert seen == [(n, 5) for n in range(1, 6)]
    assert [w.text for w in doc.words if w.text != "digital"] == [
        "page1",
        "page2",
        "page4",
        "page5",
    ]
    assert [(p.number, p.scanned, p.confidence) for p in doc.pages] == [
        (1, True, 0.1), (2, True, 0.2), (3, False, 1.0), (4, True, 0.4), (5, True, 0.5),
    ]  # fmt: skip


def test_stop_ends_a_scan_after_the_pages_at_work(monkeypatch):
    begun = []

    def slow(data, number, password):
        begun.append(number)
        time.sleep(0.05)
        return [], 0.0

    def on_page(page, of):
        if page == 4:
            raise Stopped

    monkeypatch.setattr(reader, "_is_scan", lambda page: True)
    monkeypatch.setattr(reader, "_ocr_units", slow)
    with pytest.raises(Stopped):
        read_pdf(pdf("x\n" * 50 * 9), on_page=on_page)
    time.sleep(0.2)
    assert {1, 2} <= set(begun) <= {1, 2, 3}  # the third may not have started yet


def test_two_real_scans_at_once_read_the_same_as_one_after_the_other():
    pages = [photo([("Room rent", "", "5,000"), ("Surgeon", "", "4,250")]), _photo()]
    alone = [read_pdf(to_pdf([page])).text for page in pages]
    together = read_pdf(to_pdf(pages)).text
    assert together == "\n".join(alone)


def test_a_missing_reading_model_is_reported_and_never_downloaded(monkeypatch, tmp_path):
    import rapidocr

    def tried(*_, **__):
        raise AssertionError("the app tried to download a model")

    monkeypatch.setattr("rapidocr.utils.download_file.requests.get", tried)
    monkeypatch.setattr(rapidocr, "__file__", str(tmp_path / "__init__.py"))
    reader._ocr_engine.cache_clear()
    try:
        with pytest.raises(DocumentError, match="Page 1 could not be read"):
            read_pdf(to_pdf([_photo()]))
    finally:
        reader._ocr_engine.cache_clear()
    assert not (tmp_path / "models").exists()
