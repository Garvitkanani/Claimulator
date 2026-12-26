"""Read PDFs, scans and photos into one `Document`.

Photos are wrapped into a PDF first, so there is a single reading path and a single viewer.
"""

import ctypes
import io
import logging
import re
import threading
from collections import Counter, deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from statistics import fmean
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from PIL import Image, ImageOps, UnidentifiedImageError

from claimulator.documents.model import Box, Document, DocumentError, PageInfo, Word

MAX_BYTES = 40 * 1024 * 1024
MAX_PAGES = 250
MAX_IMAGE_PIXELS = 60_000_000
MAX_PHOTOS = 40
TOO_LARGE = "This image is too large. Use one below 60 megapixels."
PHOTO_LONG_SIDE = 2800  # pixels; more adds memory use and no readable detail
MAX_RENDER_SIDE = 4000  # pixels
_PDFIUM = threading.Lock()  # PDFium must never run in two threads at once
OCR_LONG_SIDE = 2200  # pixels; enough for 7-point print on A4
OCR_PAGES = 2  # scanned pages read at once; each one more needs about 400 MB
OCR_THREADS = 2  # for each of them
_SCANS = ThreadPoolExecutor(OCR_PAGES, "scan")  # shared, so that two uploads need no more memory
_OCR_START = threading.Lock()
logging.getLogger("pdfminer").propagate = False  # its warnings quote the words of the document
logging.getLogger("pdfminer").addHandler(logging.NullHandler())
MAX_CELL_WORDS = 120  # more than this in one cell is a page frame, not a table
SCAN_IMAGE_SHARE = 0.8  # a page mostly covered by one image is a scan
LETTERHEAD_TEXT = 600  # letters; fewer drawn over a page image can be a stamp or a signature box


class PasswordNeeded(DocumentError):
    """The PDF is locked. Insurers often protect policy PDFs with a date of birth."""


def to_pdf(files: Sequence[bytes]) -> bytes:
    """Return one PDF. Accepts a single PDF, or one or more photos of pages in order."""
    if not files:
        raise DocumentError("No file was received.")
    if sum(map(len, files)) > MAX_BYTES:
        raise DocumentError("The file is larger than 40 MB.")
    start = files[0].find(b"%PDF-", 0, 1024)  # some mail programs put a few bytes before it
    if start >= 0:
        if len(files) > 1:
            raise DocumentError("Add each PDF as a document of its own.")
        return files[0][start:]
    if len(files) > MAX_PHOTOS:
        raise DocumentError(f"Add at most {MAX_PHOTOS} photos at a time.")
    pages = [_open_image(data) for data in files]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], quality=95, resolution=200)
    return out.getvalue()


def _open_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP", "TIFF", "BMP"])
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise DocumentError(TOO_LARGE)
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((PHOTO_LONG_SIDE, PHOTO_LONG_SIDE))
        return image
    except Image.DecompressionBombError as error:
        raise DocumentError(TOO_LARGE) from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise DocumentError("This file is not a PDF or a photo that can be opened.") from error


def read_pdf(
    data: bytes, password: str = "", on_page: Callable[[int, int], None] = lambda page, of: None
) -> Document:
    """`on_page` hears of every page before it is read. It may raise to end the work."""
    found: list[tuple[bool, Future[_Read]]] = []  # for each page: a scan or not, and its words
    scans: deque[Future[_Read]] = deque()  # those that may still be at work
    with _calm():
        pdf = pdfplumber.open(io.BytesIO(data), password=password)
        total = len(pdf.pages)
    if total > MAX_PAGES:
        raise DocumentError(f"This file has more than {MAX_PAGES} pages.")
    try:
        for number in range(1, total + 1):
            if len(scans) == OCR_PAGES:
                scans.popleft().result()
            on_page(number, total)
            with _calm():
                page = pdf.pages[number - 1]
                scan = _is_scan(page)
                if scan and page.chars:
                    scan = not _is_letterhead(data, number, password)
                if scan:
                    words = _SCANS.submit(_ocr_units, data, number, password)
                    scans.append(words)
                else:
                    words = Future()
                    words.set_result((_digital_units(page, number), 1.0))
                page.close()
            found.append((scan, words))
        read = [words.result() for _, words in found]
    finally:
        for words in scans:  # after Stop or a fault, the next page does not start any more
            words.cancel()
        pdf.close()
        if any(scan for scan, _ in found):
            _ocr_engine.cache_clear()  # gives back up to 1 GB; the next scan loads it in a moment
    rows = [row for units, _ in read for row in _reading_order(units)]
    pages = [
        PageInfo(number, scan, confidence)
        for number, ((scan, _), (_, confidence)) in enumerate(zip(found, read, strict=True), 1)
    ]
    body, margins = _split_margins(rows, len(pages))
    if not body:
        raise DocumentError("No text could be read from this file.")
    return Document(_join(body), pages, "\n".join(margins))


@contextmanager
def _calm() -> Iterator[None]:
    """The PDF libraries fail in dozens of ways on a broken file. The person gets one sentence."""
    try:
        yield
    except Exception as error:
        if isinstance(error, PDFPasswordIncorrect) or "assword" in repr(error):
            raise PasswordNeeded("This PDF is locked. Enter its password.") from error
        raise DocumentError(
            "This PDF is damaged, or protected in a way that I cannot read."
        ) from error


def render_page(data: bytes, number: int, width: int, password: str = "") -> bytes:
    """Draw one page as a JPEG for the viewer."""
    image = _page_image(data, number, password, width=width)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def _page_image(
    data: bytes, number: int, password: str = "", width: int | None = None
) -> Image.Image:
    with _PDFIUM, _calm():
        pdf = pdfium.PdfDocument(data, password=password or None)
        try:
            page = pdf[number - 1]
            page_width, page_height = page.get_size()
            longest = max(page_width, page_height)
            scale = width / page_width if width else OCR_LONG_SIDE / longest
            scale = min(scale, MAX_RENDER_SIDE / longest)  # a crafted page can be very narrow
            return page.render(scale=scale).to_pil().convert("RGB")
        finally:
            pdf.close()


@dataclass(slots=True)
class _Unit:
    """Something that keeps its place in the reading order: a word or a whole table row."""

    x0: float
    y0: float
    x1: float
    y1: float
    words: list[Word]
    table: bool = False
    tail: str = ""  # text after the last word, for blank cells at the end of a row

    @property
    def middle(self) -> float:
        return (self.y0 + self.y1) / 2


type _Row = list[_Unit]
type _Read = tuple[list[_Unit], float]  # one page, and how sure the reader was


def _is_scan(page: Any) -> bool:
    area = float(page.width * page.height)
    largest = max(
        ((i["x1"] - i["x0"]) * (i["bottom"] - i["top"]) for i in page.images), default=0.0
    )
    return largest / area >= SCAN_IMAGE_SHARE or (not page.chars and bool(page.images))


def _is_letterhead(data: bytes, number: int, password: str) -> bool:
    """True when most text can be seen on top of the large image, as on a page with a watermark.

    The hidden text of a scan is drawn in the invisible mode, fully transparent, or beneath the image.
    """
    letters = visible = 0
    covered = False
    with _PDFIUM:
        pdf = pdfium.PdfDocument(data, password=password or None)
        try:
            page = pdf[number - 1]
            area = page.get_width() * page.get_height()
            for item in page.get_objects(textpage=page.get_textpage()):
                if isinstance(item, pdfium.PdfTextObj):
                    count = len(re.sub(r"\s", "", item.extract()))
                    letters += count
                    visible += count if _can_be_seen(item) else 0
                elif isinstance(item, pdfium.PdfImage):
                    x0, y0, x1, y1 = item.get_bounds()
                    # Inside a group the size is relative, so any image there counts as a large one.
                    if item.level or (x1 - x0) * (y1 - y0) >= SCAN_IMAGE_SHARE * area:
                        covered, visible = True, 0
        finally:
            pdf.close()
    return covered and visible >= LETTERHEAD_TEXT and visible > letters / 2


def _can_be_seen(text: Any) -> bool:
    red, green, blue, alpha = (ctypes.c_uint() for _ in range(4))
    pdfium.raw.FPDFPageObj_GetFillColor(text, red, green, blue, alpha)
    mode = pdfium.raw.FPDFTextObj_GetTextRenderMode(text)
    unseen = (pdfium.raw.FPDF_TEXTRENDERMODE_INVISIBLE, pdfium.raw.FPDF_TEXTRENDERMODE_CLIP)
    return mode not in unseen and alpha.value > 0


def _digital_units(page: Any, number: int) -> list[_Unit]:
    # Positions count from the part of the page that a person sees. Some files are cut out of a larger
    # sheet, and the text of the other pages on that sheet is still there, out of sight.
    x_origin, y_origin, x_end, y_end = _visible(page)
    width, height = x_end - x_origin, y_end - y_origin

    def box(x0: float, y0: float, x1: float, y1: float) -> Box:
        return Box(
            number,
            (x0 - x_origin) / width,
            (y0 - y_origin) / height,
            (x1 - x_origin) / width,
            (y1 - y_origin) / height,
        )

    units = []
    for raw in _words_of(page):
        if not raw["upright"]:
            continue
        font = raw["fontname"].lower()
        # Some insurers draw the rupee sign with a special font that stores it as a backtick.
        text = raw["text"].replace("`", "₹") if "rupee" in font else raw["text"]
        place = box(raw["x0"], raw["top"], raw["x1"], raw["bottom"])
        if not (0 <= (place.x0 + place.x1) / 2 <= 1 and 0 <= (place.y0 + place.y1) / 2 <= 1):
            continue
        word = Word(text, place, round(raw["size"], 1), "bold" in font or "black" in font)
        units.append(_Unit(place.x0, place.y0, place.x1, place.y1, [word]))

    tables = [
        table
        for table in page.filter(_may_be_a_table_line).find_tables()
        if len(table.rows) >= 2 and max(len(row.cells) for row in table.rows) >= 2
    ]
    # Inner tables come first, so that the outer cell receives their finished rows.
    for table in sorted(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1])):
        grid = [[box(*c) if c else None for c in r.cells] for r in table.rows]
        if max(_words_inside(units, cell) for row in grid for cell in row) <= MAX_CELL_WORDS:
            units = _place_table(units, grid)
    return units


def _words_of(page: Any) -> list[dict[str, Any]]:
    """The fixed gap that ends a word is too wide for small print, where words then run together.

    A gap that follows the size of the letters repairs this, but it can cut a loosely set word in
    two. So it is used only on a page that holds words of an impossible length.
    """
    words = page.extract_words(extra_attrs=["fontname", "size"])
    if sum(len(w["text"]) > 24 and w["text"].isalpha() for w in words) < 3:
        return words
    return page.extract_words(extra_attrs=["fontname", "size"], x_tolerance_ratio=0.15)


def _visible(page: Any) -> tuple[float, float, float, float]:
    paper, crop = page.mediabox, page.cropbox
    return (
        float(max(paper[0], crop[0])),
        float(max(paper[1], crop[1])),
        float(min(paper[2], crop[2])),
        float(min(paper[3], crop[3])),
    )


def _may_be_a_table_line(item: dict[str, Any]) -> bool:
    """False for the letters and shapes of a watermark.

    Their edges can connect a table in the left column with one in the right. The rows of both then
    become one line of text, and the limit of one benefit seems to belong to another.
    """
    thin = min(item["width"], item["height"]) < 2
    return item["object_type"] != "curve" or bool(item.get("stroke")) or thin


def _inside(unit: "_Unit", cell: Box) -> bool:
    return cell.x0 <= (unit.x0 + unit.x1) / 2 <= cell.x1 and cell.y0 <= unit.middle <= cell.y1


def _words_inside(units: list["_Unit"], cell: Box | None) -> int:
    return sum(len(u.words) for u in units if _inside(u, cell)) if cell else 0


def _place_table(units: list[_Unit], grid: list[list[Box | None]]) -> list[_Unit]:
    """Replace the words of a table by one unit for each row, with cells kept apart."""
    used: set[int] = set()
    rows: list[_Unit] = []
    above: dict[int, Box] = {}  # the last real cell of each column
    for cells in _split_numbered_rows(units, grid):
        words: list[Word] = []
        gap = ""
        own = min((cell.y1 for cell in cells if cell), default=0.0)  # where this row ends
        for index, cell in enumerate(cells):
            if index:
                gap += " | "
            if cell is None:  # "as above" when a cell of an earlier row reaches down to here
                reaches = index in above and above[index].y1 > own - 0.002
                gap += "[as above]" if reaches else "[merged]"
                continue
            above[index] = cell
            inside = [
                (i, unit) for i, unit in enumerate(units) if i not in used and _inside(unit, cell)
            ]
            if not inside:
                gap += "[blank]"
                continue
            used.update(i for i, _ in inside)
            for row in _rows([unit for _, unit in inside]):
                for word in _row_words(row, first_gap="\n" if row[0].table else " "):
                    words.append(replace(word, gap=gap) if gap else word)
                    gap = ""
        if words:
            boxes = [cell for cell in cells if cell] or [word.box for word in words]
            rows.append(
                _Unit(
                    min(b.x0 for b in boxes),
                    min(b.y0 for b in boxes),
                    max(b.x1 for b in boxes),
                    min(b.y1 for b in boxes),  # a cell that spans rows belongs to its first one
                    words,
                    table=True,
                    tail=gap,
                )
            )
    return [unit for i, unit in enumerate(units) if i not in used] + rows


def _split_numbered_rows(
    units: list[_Unit], grid: list[list[Box | None]]
) -> list[list[Box | None]]:
    """Some lists have lines around the whole block only. Cut them at each serial number."""
    out = []
    for cells in grid:
        first = cells[0]
        numbers = _rows([u for u in units if first and _inside(u, first)])
        serial = len(numbers) >= 2 and all(
            len(row) == 1 and re.fullmatch(r"\d+\.?", row[0].words[0].text) for row in numbers
        )
        if not serial:
            out.append(cells)
            continue
        tops = [row[0].y0 for row in numbers]
        for index, top in enumerate(tops):
            end = tops[index + 1] if index + 1 < len(tops) else None
            out.append(
                [
                    Box(
                        c.page,
                        c.x0,
                        c.y0 if index == 0 else top,
                        c.x1,
                        c.y1 if end is None else end,
                    )
                    if c
                    else None
                    for c in cells
                ]
            )
    return out


def _rows(units: Sequence[_Unit]) -> list[_Row]:
    """Group units that share a baseline, from top to bottom."""
    rows: list[_Row] = []
    top = bottom = 0.0
    for unit in sorted(units, key=lambda u: (u.middle, u.x0)):
        if rows and not unit.table and not rows[-1][0].table and top <= unit.middle <= bottom:
            rows[-1].append(unit)
            if unit.y1 - unit.y0 > bottom - top:
                top, bottom = unit.y0, unit.y1
        else:
            rows.append([unit])
            # Neighbouring lines can overlap slightly, so only the middle of a line counts.
            margin = 0.15 * (unit.y1 - unit.y0)
            top, bottom = unit.y0 + margin, unit.y1 - margin
    for row in rows:
        row.sort(key=lambda u: u.x0)
    return rows


def _gutter(units: Sequence[_Unit]) -> float | None:
    """The empty strip between two text columns, if the page has one."""
    units = [unit for unit in units if not unit.table]
    rows = len(_rows(units))
    if rows < 12:
        return None
    candidates = []
    for step in range(41):
        x = 0.40 + step * 0.005
        crossing = sum(1 for u in units if u.x0 < x + 0.006 and u.x1 > x - 0.006)
        candidates.append((crossing, abs(x - 0.5), x))
    crossing, _, x = min(candidates)
    left = sum(len(u.words) for u in units if u.x1 <= x)
    right = sum(len(u.words) for u in units if u.x0 >= x)
    if crossing > 0.3 * rows or min(left, right) < 0.2 * (left + right):
        return None
    return x


def _reading_order(units: Sequence[_Unit]) -> list[_Row]:
    """Rows in reading order. Two columns are read one after the other."""
    x = _gutter(units)
    if x is None:
        return _rows(units)
    rows: list[_Row] = []
    left: list[_Unit] = []
    right: list[_Unit] = []
    # A word that crosses the gap makes its line a full-width one. A table may stick out a little.
    wide = [
        (u.y0, u.y1)
        for u in units
        if (over := 0.04 if u.table else 0.006) and u.x0 < x - over and u.x1 > x + over
    ]

    def flush() -> None:
        rows.extend(_rows(left))
        rows.extend(_rows(right))
        left.clear()
        right.clear()

    for row in _rows(units):
        if any(y0 <= unit.middle <= y1 for unit in row for y0, y1 in wide):
            flush()  # a full-width line ends the columns above it
            rows.append(row)
        else:
            for unit in row:
                (left if (unit.x0 + unit.x1) / 2 < x else right).append(unit)
    flush()
    return rows


def _row_words(row: _Row, first_gap: str = "\n") -> list[Word]:
    words: list[Word] = []
    for unit in row:
        for word in unit.words:
            if not words:
                gap = first_gap + word.gap.strip()
                if word.gap.strip():
                    gap += " " if not word.gap.endswith(" ") else ""
            elif unit.table:
                gap = word.gap
            else:
                last = words[-1]
                same_size = abs(last.size - word.size) <= 0.25 * max(last.size, word.size)
                close = word.box.x0 - last.box.x1 < 0.0012
                gap = "" if same_size and close else " "
            words.append(replace(word, gap=gap))
    return words


def _join(rows: list[_Row]) -> list[Word]:
    words: list[Word] = []
    tail = ""
    for row in rows:
        for word in _row_words(row, first_gap=tail + "\n"):
            words.append(word)
        tail = row[-1].tail
    return words


def _split_margins(rows: list[_Row], pages: int) -> tuple[list[_Row], list[str]]:
    """Take out lines that repeat at the top or bottom of many pages."""

    def key(row: _Row) -> str | None:
        if not (row[0].y1 < 0.12 or row[0].y0 > 0.88):
            return None
        text = " ".join(word.text for unit in row for word in unit.words)
        return re.sub(r"\d+", "#", text).lower()

    counts = Counter(k for k in map(key, rows) if k)
    repeated = {k for k, count in counts.items() if count >= max(3, 0.25 * pages)}
    body = [row for row in rows if key(row) not in repeated]
    seen: dict[str, str] = {}
    for row in rows:
        k = key(row)
        if k in repeated and k not in seen:
            seen[k] = " ".join(word.text for unit in row for word in unit.words)
    return body, list(seen.values())


@lru_cache(maxsize=1)
def _ocr_engine() -> Any:
    import onnxruntime
    import rapidocr  # slow to import, and only scans need it

    onnxruntime.disable_telemetry_events()
    # With the exact files, the library has no reason to download any. It would do so on its own.
    models = Path(rapidocr.__file__).parent / "models"
    letters = str(models / "PP-OCRv6_rec_small.onnx")
    engine: Any = rapidocr.RapidOCR(
        params={
            "Global.log_level": "critical",
            "EngineConfig.onnxruntime.intra_op_num_threads": OCR_THREADS,
            "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
            "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
            "Rec.model_path": letters,
        }
    )
    # Reading the letters needs a third less time when it keeps its memory from line to line. The
    # library can only switch that for all its models, and finding the lines would then take far more.
    options = onnxruntime.SessionOptions()
    options.log_severity_level = 4
    options.intra_op_num_threads = OCR_THREADS
    options.enable_mem_pattern = False  # every line has another length
    memory = {"arena_extend_strategy": "kSameAsRequested"}
    engine._load_rec_model().session.session = onnxruntime.InferenceSession(
        letters, options, providers=[("CPUExecutionProvider", memory)]
    )
    return engine


def _ocr_units(data: bytes, number: int, password: str) -> _Read:
    image = _page_image(data, number, password)
    try:
        with _OCR_START:  # two pages at once must not load the models twice
            engine = _ocr_engine()
        result = engine(image)
    except Exception as error:  # no memory left, a strip of one pixel, or a missing model file
        raise DocumentError(
            f"Page {number} could not be read. Try a clearer picture, or close other heavy apps."
        ) from error
    if result.boxes is None or not len(result.boxes):
        return [], 0.0
    units = []
    for corners, text in zip(result.boxes, result.txts, strict=True):
        xs = [float(p[0]) / image.width for p in corners]
        ys = [float(p[1]) / image.height for p in corners]
        units += _split_ocr_line(text, Box(number, min(xs), min(ys), max(xs), max(ys)))
    return units, round(fmean(float(s) for s in result.scores), 3)


def _split_ocr_line(text: str, line: Box) -> list[_Unit]:
    """OCR returns whole lines. Word positions are estimated from the character count."""
    units = []
    unit = (line.x1 - line.x0) / max(1, len(text))
    for match in re.finditer(r"\S+", text):
        box = Box(
            line.page,
            line.x0 + match.start() * unit,
            line.y0,
            line.x0 + match.end() * unit,
            line.y1,
        )
        size = round((line.y1 - line.y0) * 800, 1)
        units.append(_Unit(box.x0, box.y0, box.x1, box.y1, [Word(match[0], box, size)]))
    return units
