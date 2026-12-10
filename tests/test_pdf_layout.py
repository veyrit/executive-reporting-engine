"""Geometric checks on the emitted Step 3 fixture and quarterly demo PDF pages."""

from pathlib import Path
import re
import tempfile
import unittest

from exec_report.cli import execute, parser
from exec_report.pdf_pack import _document_streams
from tests.fixtures import write_fixture


# Base-14 advance widths in thousandths of an em, for ASCII 32 through 126.
_HELVETICA = (
    278,278,355,556,556,889,667,191,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,278,278,584,584,584,556,
    1015,667,667,722,722,667,611,778,722,278,500,667,556,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,278,278,278,469,556,
    333,556,556,500,556,556,278,556,556,222,222,500,222,833,556,556,
    556,556,333,500,278,556,500,722,500,500,500,334,260,334,584,
)
_BOLD = (
    278,333,474,556,556,889,722,238,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,333,333,584,584,584,611,
    975,722,722,722,722,667,611,778,722,278,556,722,611,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,333,278,333,584,556,
    333,556,611,556,611,556,333,611,611,278,278,556,278,889,611,611,
    611,611,389,556,333,611,556,778,556,556,500,389,280,389,584,
)
_TEXT = re.compile(rb"BT /F([123]) (\d+) Tf 1 0 0 1 (\d+) (\d+) Tm \(((?:[^()\\]|\\[()\\])*)\) Tj ET")


def intersects(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def verify_page_layout(stream):
    """Check boxes in thousandths of a point in PDF page coordinates."""
    texts, rectangles = [], []
    chart = False
    for line in stream.splitlines():
        if line.startswith(b"BT "):
            match = _TEXT.fullmatch(line)
            if not match:
                raise ValueError("unrecognized visible text")
            font, size, x, y = map(int, match.groups()[:4])
            chars = re.sub(rb"\\([()\\])", rb"\1", match[5])
            metrics = (_HELVETICA, _BOLD, (600,) * 95)[font - 1]
            advance = sum(metrics[c - 32] for c in chars)
            # Include a side bearing allowance, ascenders, descenders and overshoot.
            bounds = (1000 * x - 50 * size, 1000 * y - 250 * size,
                      1000 * x + (advance + 50) * size, 1000 * y + 850 * size)
            if not (0 < bounds[0] and 0 < bounds[1] and bounds[2] < 792_000 and bounds[3] < 612_000):
                raise ValueError("text outside page")
            texts.append((chars, bounds))
            if chars == b"Budget variance by P&L line":
                chart = True
        elif line.endswith(b" re f"):
            x, y, width, height = (int(v) * 1000 for v in line.split()[:4])
            rectangles.append(((x, y, x + width, y + height), chart))

    for index, (label, box) in enumerate(texts):
        for other, neighbor in texts[:index]:
            if intersects(box, neighbor):
                raise ValueError(f"text overlap between {label!r} and {other!r}")
        for rect, solid in rectangles:
            if not intersects(rect, box):
                continue
            inside = rect[0] < box[0] and rect[1] < box[1] and box[2] < rect[2] and box[3] < rect[3]
            if solid or not inside:
                raise ValueError(f"text intersects a chart rectangle or panel border: {label!r}")
    if not texts or not rectangles:
        raise ValueError("empty layout")


class PdfLayoutTests(unittest.TestCase):
    def test_step3_fixture_pages(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            root = Path(d)
            policy, ledger, budget = map(str, write_fixture(root))
            out = root / "fixture"
            execute(parser().parse_args(["build-pack", "--policy", policy, "--ledger", ledger,
                                        "--budget", budget, "--out", str(out)]))
            for page in _document_streams((out / "executive-pack.pdf").read_bytes()):
                verify_page_layout(page)

    def test_quarterly_demo_pages(self):
        from scripts.demo import run_demo
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            root = Path(d)
            run_demo(root)
            for page in _document_streams((root / "pack/executive-pack.pdf").read_bytes()):
                verify_page_layout(page)

    def test_overlapping_text(self):
        line = b"BT /F3 8 Tf 1 0 0 1 20 30 Tm (Actual) Tj ET\n"
        with self.assertRaisesRegex(ValueError, "text overlap"):
            verify_page_layout(line * 2)

    def test_crossing_card_edge(self):
        stream = b"10 20 90 40 re f\nBT /F3 8 Tf 1 0 0 1 94 24 Tm (Total) Tj ET"
        with self.assertRaisesRegex(ValueError, "panel border"):
            verify_page_layout(stream)

    def test_label_inside_chart_bar(self):
        stream = (b"BT /F1 13 Tf 1 0 0 1 24 180 Tm (Budget variance by P&L line) Tj ET\n"
                  b"430 100 120 12 re f\nBT /F3 8 Tf 1 0 0 1 440 104 Tm (10.02) Tj ET")
        with self.assertRaisesRegex(ValueError, "chart rectangle"):
            verify_page_layout(stream)
