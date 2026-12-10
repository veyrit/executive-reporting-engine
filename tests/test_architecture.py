"""Check the tracked diagram and exercise clearance on both sides of each boundary."""
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET

from scripts import architecture as diagram


def svg(*shapes):
    return (f'<svg xmlns="{diagram.SVG}" viewBox="0 0 200 160">' + "".join(shapes) + "</svg>").encode()


def label(x, y, text="A", anchor="start", family="monospace", size=20):
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="400" '
            f'fill="#333333" text-anchor="{anchor}">{text}</text>')


BOX = '<rect x="20" y="20" width="80" height="80" fill="#ffffff" stroke="#444444" stroke-width="2"/>'
LINE = '<line x1="20" y1="56" x2="160" y2="56" stroke="#999999" stroke-width="4"/>'


def path(d, fill="none"):
    return f'<path d="{d}" stroke-width="2" stroke="#000000" fill="{fill}"/>'


class ArchitectureTests(unittest.TestCase):
    def test_generated_geometry(self):
        try:
            diagram.verify(diagram.render())
        except ValueError as exc:
            self.fail(f"generated architecture violates geometry: {exc}")

    def test_checked_in_bytes(self):
        self.assertEqual(diagram.render(), (Path(__file__).resolve().parents[1] / "docs/architecture.svg").read_bytes())

    def test_flow_content(self):
        raw = diagram.render()
        definitions = ET.fromstring(raw)
        self.assertEqual(len(definitions.findall(f"{{{diagram.SVG}}}rect")), 6)
        self.assertEqual(len(definitions.findall(f"{{{diagram.SVG}}}line")), 5)
        self.assertEqual(len(definitions.findall(f"{{{diagram.SVG}}}path")), 5)
        for term in (b"policy", b"ledger", b"O_NOFOLLOW", b"Period cutoff", b"Seven-line P&amp;L", b"ZIP_STORED",
                     b"Multi-page vector PDF 1.4", b"canonical JSON", b"renameat2(RENAME_NOREPLACE)", b"verify-pack"):
            self.assertIn(term, raw)

    def test_rectangle_inside(self):
        diagram.verify(svg(BOX, label(29, 50)))
        with self.assertRaisesRegex(ValueError, "rectangle clearance"):
            diagram.verify(svg(BOX, label(28, 50)))

    def test_rectangle_outside(self):
        diagram.verify(svg(BOX, label(109, 50)))
        with self.assertRaisesRegex(ValueError, "rectangle clearance"):
            diagram.verify(svg(BOX, label(108, 50)))

    def test_crossing_rectangle(self):
        with self.assertRaisesRegex(ValueError, "rectangle clearance"):
            diagram.verify(svg(BOX, label(95, 60)))

    def test_text_gap(self):
        diagram.verify(svg(label(20, 45), label(37, 45)))
        with self.assertRaisesRegex(ValueError, "text-to-text"):
            diagram.verify(svg(label(20, 45), label(36, 45)))

    def test_text_anchors(self):
        diagram.verify(svg(label(33, 48, anchor="end"), label(50, 48, text="AB", anchor="middle")))
        for anchor, x in (("end", 15), ("middle", 12), ("start", 7)):
            with self.subTest(anchor=anchor), self.assertRaisesRegex(ValueError, "canvas"):
                diagram.verify(svg(label(x, 50, anchor=anchor)))

    def test_sans_wide_glyph(self):
        with self.assertRaisesRegex(ValueError, "text-to-text"):
            diagram.verify(svg(label(20, 45, text="WW", family="sans-serif"), label(60, 45)))

    def test_text_ascent_descent(self):
        diagram.verify(svg(label(16, 25), label(16, 146)))
        with self.assertRaisesRegex(ValueError, "canvas"):
            diagram.verify(svg(label(16, 24)))
        with self.assertRaisesRegex(ValueError, "canvas"):
            diagram.verify(svg(label(16, 147)))

    def test_connector_stroke(self):
        diagram.verify(svg(LINE, label(65, 40)))
        with self.assertRaisesRegex(ValueError, "connector clearance"):
            diagram.verify(svg(LINE, label(65, 41)))

    def test_filled_arrow(self):
        polygon = path("M 20 20 L 160 80 L 20 140 Z", "#aabbcc")
        with self.assertRaisesRegex(ValueError, "connector clearance"):
            diagram.verify(svg(polygon, label(45, 80)))

    def test_open_path_segments(self):
        polyline = path("M 15 20 L 160 20 L 160 140")
        diagram.verify(svg(polyline, label(30, 80)))
        with self.assertRaisesRegex(ValueError, "connector clearance"):
            diagram.verify(svg(polyline, label(145, 90)))

    def test_viewbox_shape_margin(self):
        for item in (BOX.replace('x="20"', 'x="8"'), path("M 8 40 L 22 40"), LINE.replace('y1="56"', 'y1="8"')):
            with self.subTest(item=item), self.assertRaisesRegex(ValueError, "canvas"):
                diagram.verify(svg(item))

    def test_forbidden_framing(self):
        for raw in (b"<!DOCTYPE svg>" + svg(), b'<?xml version="1.0"?>' + svg(), svg(label(20, 40)) + b"\0"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "framing"):
                diagram.verify(raw)

    def test_external_paint(self):
        for paint in ("url(https://invalid.example/x)", "currentColor", "red"):
            with self.subTest(paint=paint), self.assertRaisesRegex(ValueError, "paint"):
                diagram.verify(svg(BOX.replace("#ffffff", paint)))

    def test_closed_vocabulary(self):
        for item in ('<script/>', '<image/>', '<style/>', '<marker/>', BOX.replace("width=", 'onload="x" width=', 1),
                     label(30, 40).replace('text-anchor="start"', 'text-anchor="left"')):
            with self.subTest(item=item), self.assertRaises(ValueError):
                diagram.verify(svg(item))

    def test_path_grammar(self):
        for d in ("m 15 20 l 1 1", "M 15 20 C 20 35 60 70 89 30", "M 15 20 L 60 20 Z EXTRA"):
            with self.subTest(d=d), self.assertRaisesRegex(ValueError, "path"):
                diagram.verify(svg(path(d)))

    def test_closed_attributes_and_namespaces(self):
        for raw in (svg(BOX).replace(b'<svg ', b'<svg xmlns:foreign="https://invalid.example/" '),
                    svg(BOX).replace(b'height="80"', b'height="80" transform="scale(4)"')):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                diagram.verify(raw)


_TEST = "tests.test_architecture.ArchitectureTests.test_"
MUTATIONS = [("scripts/architecture", _TEST + method, old, new) for method, old, new in (
    ("generated_geometry", "label(x + 24, y + 46, name", "label(x + 5, y + 46, name"),
    ("rectangle_inside", "_contains(box, text, pad + 8000)", "_contains(box, text, pad + 6000)"),
    ("rectangle_outside", "_clear(text, _expand(box, pad), 8000)", "_clear(text, _expand(box, pad), 6000)"),
    ("text_gap", "_clear(text, other, 4000)", "_clear(text, other, 3000)"),
    ("connector_stroke", "_clear(text, obstacle, 8000)", "_clear(text, obstacle, 7000)"),
    ("viewbox_shape_margin", "_contains(canvas, bounds, 8000)", "_contains(canvas, bounds, 5000)"),
    ("sans_wide_glyph", '1010 if c in "W@Mm%w"', '650 if c in "W@Mm%w"'),
)]
