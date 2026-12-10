"""Draw the reporting flow and verify text clearance against the SVG's actual geometry."""
import argparse
from io import BytesIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
OUTPUT = Path(__file__).resolve().parents[1] / "docs/architecture.svg"
# Six stations run left-to-right, then right-to-left, then left-to-right.
STATIONS = (
    (28, 90, "Reporting inputs", "Closed reporting policy", "General ledger and budget CSVs"),
    (634, 90, "Bounded ingestion", "O_NOFOLLOW descriptor reads", "Period cutoff and formula-prefix guard"),
    (634, 292, "Exact-cent reconciliation", "Seven-line P&L waterfall and polarity variances", "Cross-foot headline, segments, regions and accounts"),
    (28, 292, "Board artifacts", "4-sheet ZIP_STORED XLSX and canonical JSON", "Multi-page vector PDF 1.4"),
    (28, 494, "Pre-stage read-back and publish", "Read XLSX and PDF back against the summary", "renameat2(RENAME_NOREPLACE) publication"),
    (634, 494, "Closed-directory verification", "verify-pack checks JSON, XLSX and PDF", "Optional policy binding and alert replay"),
)
_ATTRS = {"rect": {"x", "y", "width", "height", "fill", "stroke", "stroke-width"},
          "line": {"x1", "y1", "x2", "y2", "stroke", "stroke-width"},
          "path": {"d", "fill", "stroke", "stroke-width"},
          "text": {"x", "y", "fill", "font-family", "font-size", "font-weight", "text-anchor"}}


def render():
    root = ET.Element("svg", xmlns=SVG, viewBox="0 0 1200 668")

    def label(x, y, text, size, color, bold=False, mono=False):
        ET.SubElement(root, "text", {
            "x": str(x), "y": str(y), "font-family": "monospace" if mono else "sans-serif",
            "font-size": str(size), "font-weight": "700" if bold else "400",
            "fill": color, "text-anchor": "start",
        }).text = text

    label(28, 53, "From journal to verified board pack", 30, "#142f46", bold=True)
    for x, y, name, detail, control in STATIONS:
        ET.SubElement(root, "rect", {"x": str(x), "y": str(y), "width": "538", "height": "146",
                                     "fill": "#eef5f4", "stroke": "#587b80", "stroke-width": "2"})
        label(x + 24, y + 46, name, 22, "#17374b", bold=True)
        label(x + 24, y + 83, detail, 14, "#204756")
        label(x + 24, y + 116, control, 14, "#285050", mono=True)
    # Explicit triangle geometry makes the arrow tips measurable without marker transforms.
    for x1, y1, x2, y2 in ((567, 163, 632, 163), (903, 237, 903, 290), (633, 365, 568, 365),
                           (297, 439, 297, 492), (567, 567, 632, 567)):
        dx, dy = (x2 > x1) - (x2 < x1), (y2 > y1) - (y2 < y1)
        bx, by = x2 - 12 * dx, y2 - 12 * dy
        ET.SubElement(root, "line", {"x1": str(x1), "y1": str(y1), "x2": str(bx), "y2": str(by),
                                     "stroke": "#137466", "stroke-width": "3"})
        points = f"M {bx-5*dy} {by+5*dx} L {x2} {y2} L {bx+5*dy} {by-5*dx} Z"
        ET.SubElement(root, "path", {"d": points, "fill": "#137466", "stroke": "#137466", "stroke-width": "1"})
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8") + b"\n"


# Geometry uses integer thousandths of a CSS pixel. Bounding envelopes include
# diagonal strokes and filled arrowheads conservatively, including their interior.
def _number(text):
    if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,3})", text):
        raise ValueError("invalid integer SVG coordinate")
    return int(text) * 1000


def _clear(a, b, gap):
    return a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1]


def _contains(outer, inner, pad):
    return (outer[0] + pad <= inner[0] and outer[1] + pad <= inner[1]
            and inner[2] <= outer[2] - pad and inner[3] <= outer[3] - pad)


def _expand(box, pad):
    return box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad


def _envelope(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _text_box(node):
    x, y = _number(node.get("x")), _number(node.get("y"))
    size = _number(node.get("font-size")) // 1000
    family, anchor = node.get("font-family"), node.get("text-anchor")
    if not (1 <= size <= 100 and family in ("sans-serif", "monospace")
            and anchor in ("start", "middle", "end") and node.get("font-weight") in ("400", "700")):
        raise ValueError("unsupported SVG text metrics")
    text = node.text
    if not text or not text.isascii() or not text.isprintable():
        raise ValueError("invalid SVG text")
    if family == "monospace":
        width = size * 650 * len(text)
    else:
        # Reserve extra advance for wide glyphs in generic substituted sans fonts.
        width = size * sum(1010 if c in "W@Mm%w" else 810 if c.isupper() else 700 for c in text)
    offset = {"start": 0, "middle": width // 2, "end": width}[anchor]
    return x - offset, y - 850 * size, x - offset + width, y + 300 * size


def _path_bounds(node, pad):
    # Closed grammar: one absolute move and explicit straight line segments.
    if not re.fullmatch(r"M -?[0-9]+ -?[0-9]+(?: L -?[0-9]+ -?[0-9]+)+(?: Z)?", node.get("d")):
        raise ValueError("unsupported SVG path")
    numbers = [_number(n) for n in re.findall(r"-?[0-9]+", node.get("d"))]
    points = list(zip(numbers[::2], numbers[1::2]))
    closed = node.get("d").endswith(" Z")
    if node.get("fill") != "none":
        if not closed or len(points) < 3:
            raise ValueError("filled path requires a polygon")
        return [_expand(_envelope(points), pad)]
    if closed:
        points.append(points[0])
    return [_expand(_envelope((p, q)), pad) for p, q in zip(points, points[1:])]


def verify(raw):
    if len(raw) > 65536 or any(token in raw for token in (b"<!", b"<?", b"\0")):
        raise ValueError("invalid SVG framing")
    parser = ET.iterparse(BytesIO(raw), events=("start-ns",))
    try:
        ns = [names for _, names in parser]
    except ET.ParseError as exc:
        raise ValueError("invalid SVG document") from exc
    root = parser.root
    if ns != [("", SVG)] or root.tag != f"{{{SVG}}}svg" or set(root.attrib) != {"viewBox"}:
        raise ValueError("invalid SVG root")
    if (root.text or "").strip() or not re.fullmatch(r"0 0 [1-9][0-9]{0,3} [1-9][0-9]{0,3}", root.get("viewBox")):
        raise ValueError("invalid SVG canvas")
    canvas = tuple(_number(n) for n in root.get("viewBox").split())
    boxes, obstacles, texts = [], [], []
    for node in root:
        tag = node.tag.removeprefix("{" + SVG + "}")
        if tag not in _ATTRS or len(node) or set(node.attrib) != _ATTRS[tag] or (node.tail or "").strip():
            raise ValueError("unsupported SVG element or attribute")
        for key in ("fill", "stroke"):
            if key in node.attrib and not re.fullmatch("#[0-9a-fA-F]{6}", node.get(key)):
                if not (tag == "path" and key == "fill" and node.get(key) == "none"):
                    raise ValueError("invalid SVG paint")
        if tag == "text":
            texts.append(_text_box(node))
            continue
        if (node.text or "").strip():
            raise ValueError("unexpected SVG shape contents")
        stroke = _number(node.get("stroke-width"))
        if not 1000 <= stroke <= 16000:
            raise ValueError("invalid SVG stroke")
        pad = stroke // 2
        if tag == "rect":
            x, y, w, h = [_number(node.get(k)) for k in ("x", "y", "width", "height")]
            if min(w, h) <= 0:
                raise ValueError("invalid SVG rectangle")
            boxes.append(((x, y, x+w, y+h), pad))
        elif tag == "path":
            obstacles.extend(_path_bounds(node, pad))
        else:
            points = [(_number(node.get("x"+i)), _number(node.get("y"+i))) for i in ("1", "2")]
            obstacles.append(_expand(_envelope(points), pad))
    for bounds in [*texts, *obstacles, *(_expand(box, pad) for box, pad in boxes)]:
        if not _contains(canvas, bounds, 8000):
            raise ValueError("outer canvas clearance")
    for i, text in enumerate(texts):
        if any(not _clear(text, other, 4000) for other in texts[:i]):
            raise ValueError("text-to-text clearance")
        if any(not _clear(text, obstacle, 8000) for obstacle in obstacles):
            raise ValueError("connector clearance")
        for box, pad in boxes:
            if not (_contains(box, text, pad + 8000) or _clear(text, _expand(box, pad), 8000)):
                raise ValueError("rectangle clearance")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    expected = render()
    verify(expected)
    if args.check:
        raw = OUTPUT.read_bytes()
        verify(raw)
        if raw != expected:
            raise SystemExit("architecture source differs from generated SVG")
    else:
        OUTPUT.write_bytes(expected)
    print("ARCHITECTURE PASS")


if __name__ == "__main__":
    main()
