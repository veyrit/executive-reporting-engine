"""Render the quarterly evidence cards with a 5x7 bitmap font and stored DEFLATE."""
from dataclasses import dataclass
import struct

WIDTH, HEIGHT = 1000, 750
PAPER, WHITE = "edf2f3", "ffffff"
NAVY, INK, MUTED = "182d43", "172f42", "405b67"
TEAL, AMBER, EDGE = "086352", "994817", "adc1c6"

# Seven five-bit rows per glyph, top to bottom. Every advancing cell is six pixels wide.
_PATTERNS = """
A 0e11111f111111
B 1e11111e11111e
C 0e11101010110e
D 1e11111111111e
E 1f10101e10101f
F 1f10101e101010
G 0e11101711110f
H 1111111f111111
I 0e04040404040e
J 0702020212120c
K 11121418141211
L 1010101010101f
M 111b1515111111
N 11191915131311
O 0e11111111110e
P 1e11111e101010
Q 0e11111115120d
R 1e11111e141211
S 0f10100e01011e
T 1f040404040404
U 1111111111110e
V 11111111110a04
W 1111111515150a
X 11110a040a1111
Y 11110a04040404
Z 1f01020408101f
a 00000e010f110f
b 1010161911111e
c 00000e1110100e
d 01010d1311110f
e 00000e111f100e
f 0609081c080808
g 00000f11110f0e
h 10101619111111
i 04000c0404040e
j 0200060202120c
k 101011121c1211
l 0c04040404040e
m 00001a15151515
n 00001619111111
o 00000e1111110e
p 00001e11111e10
q 00000f11110f01
r 00001619101010
s 00000f100e011e
t 08081c08080906
u 0000111111130d
v 00001111110a04
w 0000111115150a
x 0000110a040a11
y 00001111110f0e
z 00001f0204081f
0 0e11131519110e
1 040c040404040e
2 0e11010204081f
3 1e01010e01011e
4 02060a121f0202
5 1f10101e01011e
6 0e10101e11110e
7 1f010204080808
8 0e11110e11110e
9 0e11110f01010e
. 00000000000c0c
, 00000000000c08
- 0000001f000000
+ 0004041f040400
/ 01010204081010
: 000c0c000c0c00
% 19190204081313
& 0c12140c15120d
_ 0000000000001f
( 02040808080402
) 08040202020408
""".strip()
FONT = {symbol: bytes.fromhex(rows) for symbol, rows in (line.split() for line in _PATTERNS.splitlines())}
FONT[" "] = bytes(7)


@dataclass(frozen=True)
class Span:
    x: int
    y: int
    text: str
    scale: int = 2
    color: str = INK

    def bounds(self):
        return self.x, self.y, self.x + (6 * len(self.text) - 1) * self.scale, self.y + 7 * self.scale


@dataclass(frozen=True)
class Panel:
    box: tuple
    spans: tuple
    fill: str = WHITE
    edge: str = EDGE


def _disjoint(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def verify_layout(panels):
    boxes = []
    for panel in panels:
        left, top, right, bottom = panel.box
        if not (8 <= left < right <= WIDTH - 8 and 8 <= top < bottom <= HEIGHT - 8):
            raise ValueError("panel outside card margin")
        if any(not _disjoint(other, panel.box) for other in boxes):
            raise ValueError("overlapping panels")
        boxes.append(panel.box)
        text_boxes = []
        for span in panel.spans:
            if not span.text or type(span.scale) is not int or span.scale < 1 or any(c not in FONT for c in span.text):
                raise ValueError("unsupported evidence text")
            x0, y0, x1, y1 = span.bounds()
            # The one-pixel border is inside the half-open panel rectangle.
            if not (left + 9 <= x0 < x1 <= right - 9 and top + 9 <= y0 < y1 <= bottom - 9):
                raise ValueError("text inside panel padding")
            if any(not _disjoint(other, span.bounds()) for other in text_boxes):
                raise ValueError("overlapping evidence text")
            text_boxes.append(span.bounds())


def _header(title, subtitle):
    return Panel((20, 20, 980, 120), (Span(42, 37, title, 4, WHITE), Span(44, 88, subtitle, 2, "b9e5d9")),
                 NAVY, NAVY)


def _number(cents, signed=False):
    sign = "-" if cents < 0 else "+" if signed and cents > 0 else ""
    return sign + f"{abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def _digest_panel(rows, top):
    spans = [Span(42, top + 18, "SHA-256", 2, TEAL)]
    for i, (label, digest) in enumerate(rows):
        y = top + 50 + i * 30
        spans.extend((Span(42, y, label, 2, MUTED), Span(192, y, digest)))
    return Panel((20, top, 980, 730), tuple(spans))


def _metrics(items, top, bottom):
    result = []
    for i, (name, value) in enumerate(items):
        x = 20 + i * 243
        result.append(Panel((x, top, x + 231, bottom),
                            (Span(x + 14, top + 12, name, 2, MUTED), Span(x + 14, top + 37, str(value), 3, TEAL))))
    return result


def layout(kind, data):
    if kind == "before":
        counts = data["period_rows"]
        prior, current = sorted(counts)
        panels = [_header("Before Board-Pack Reconciliation", "Raw General Ledger & Budget Inputs")]
        panels += _metrics(((prior + " rows", counts[prior]), (current + " rows", counts[current]),
                            ("Budget rows", data["budget_rows"]), ("Ledger rows", sum(counts.values()))), 136, 214)
        spans = [Span(40, 253, "Journal by category", 3)]
        for i, (category, count) in enumerate(sorted(data["category_rows"].items())):
            y = 314 + 38 * i
            spans += [Span(42, y, category.replace("_", " ").capitalize()), Span(401, y, str(count), 2, TEAL)]
        panels.append(Panel((20, 232, 485, 494), tuple(spans)))
        reversal, = data["reversals"]
        zero, = data["zero_budget_targets"]
        panels.append(Panel((501, 232, 980, 494), (
            Span(521, 253, "Entries to review", 3), Span(521, 312, "Credit reversal", 2, TEAL),
            Span(521, 338, reversal["entry_id"] + " / " + reversal["account"]),
            Span(521, 362, _number(reversal["amount_cents"]) + " " + data["currency"]),
            Span(521, 402, "Zero-budget spend", 2, TEAL),
            Span(521, 430, zero["account"] + " / " + _number(zero["actual_cents"]) + " " + data["currency"]),
            Span(521, 458, "Target " + _number(zero["target_cents"])))))
        panels.append(_digest_panel(sorted(data["input_sha256"].items()), 514))
    elif kind == "after":
        summary, verified = data["headline"], data["verification"]
        panels = [_header("After Board-Pack Publication", "Reconciled JSON, XLSX & Vector PDF")]
        headings = (("P&L waterfall", 42), (data["period"] + " " + data["currency"], 350),
                    ("vs budget", 564), ("Direction", 778))
        spans = [Span(x, 156, label, 2, TEAL) for label, x in headings]
        for i, line in enumerate(summary["lines"]):
            y = 196 + i * 32
            var = line["vs_budget"]
            color = {"favorable": TEAL, "unfavorable": AMBER, "unchanged": MUTED}[var["direction"]]
            spans.extend((Span(42, y, line["code"].replace("_", " ").capitalize()),
                          Span(350, y, _number(line["current_actual_cents"])),
                          Span(564, y, _number(var["delta_cents"], True), 2, color),
                          Span(778, y, var["direction"], 2, color)))
        panels.append(Panel((20, 136, 980, 424), tuple(spans)))
        margins = summary["margins"]["current_actual"]
        def pct(bps):
            return "N/A" if bps is None else _number(bps) + "%"
        panels += _metrics((("Gross margin", pct(margins["gross_margin_bps"])),
                            ("Operating margin", pct(margins["operating_margin_bps"])),
                            ("Material alerts", verified["material_variance_alerts"]),
                            ("PDF pages", verified["pdf_pages"])), 442, 520)
        panels.append(_digest_panel([(label, verified[key + "_sha256"]) for label, key in
                                     (("Summary", "summary"), ("Workbook", "xlsx"),
                                      ("Board PDF", "pdf"), ("Receipt", "receipt"))], 538))
    else:
        raise ValueError("unknown evidence card")
    verify_layout(panels)
    return panels


def _crc_table():
    values = []
    for initial in range(256):
        crc = initial
        for _ in range(8):
            crc = (crc >> 1) ^ (0xedb88320 if crc & 1 else 0)
        values.append(crc)
    return tuple(values)


_CRC = _crc_table()


def crc32(data):
    crc = 0xffffffff
    for byte in data:
        crc = _CRC[(crc ^ byte) & 255] ^ (crc >> 8)
    return crc ^ 0xffffffff


def adler32(data):
    a, b = 1, 0
    for byte in data:
        a += byte
        b += a
    return (b % 65521) << 16 | (a % 65521)


def stored_stream(raw):
    out = bytearray(b"\x78\x01")
    for start in range(0, max(1, len(raw)), 65535):
        block = raw[start:start + 65535]
        n = len(block)
        out.extend(struct.pack("<BHH", int(start + n == len(raw)), n, n ^ 65535))
        out.extend(block)
    out.extend(struct.pack(">I", adler32(raw)))
    return bytes(out)


def _chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", crc32(name + data))


def render(kind, projection):
    panels = layout(kind, projection)
    stride = 1 + WIDTH * 3
    image = bytearray((b"\0" + bytes.fromhex(PAPER) * WIDTH) * HEIGHT)

    def rect(x0, y0, x1, y1, color):
        row = bytes.fromhex(color) * (x1 - x0)
        for y in range(y0, y1):
            offset = stride * y + 1 + 3 * x0
            image[offset:offset + len(row)] = row

    for panel in panels:
        x0, y0, x1, y1 = panel.box
        rect(x0, y0, x1, y1, panel.edge)
        rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, panel.fill)
        for span in panel.spans:
            scale = span.scale
            for i, c in enumerate(span.text):
                for j, bits in enumerate(FONT[c]):
                    for col in range(5):
                        if bits & (16 >> col):
                            x, y = span.x + (6 * i + col) * scale, span.y + j * scale
                            rect(x, y, x + scale, y + scale, span.color)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
            + _chunk(b"IDAT", stored_stream(image)) + _chunk(b"IEND", b""))
