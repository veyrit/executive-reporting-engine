"""Deterministic landscape PDF board report with financial data in visible text."""

import re

from . import reconcile as finance
from . import xlsx_pack
from .policy import CURRENCY, PERIODS, SLUG, display_characters, formula_prefix, safe_label


class PdfError(ValueError):
    """A board report contains invalid, hidden or inconsistent data."""


TABLE_HEADER = ("P&L line", "Polarity", "Actual", "Prior", "vs prior", "Prior %", "Direction",
                "Budget", "vs budget", "Budget %", "Direction", "Alert")
ACCOUNT_HEADER = ("Category", *TABLE_HEADER[1:])
MARGIN_HEADER = ("Metric", "Current actual", "Prior actual", "Current budget")
ALERT_HEADER = ("Scope", "Code", "vs budget", "Budget %", "Direction")
_TABLE_X = (24, 109, 150, 221, 292, 363, 418, 473, 544, 615, 671, 740)
_MARGIN_X = (24, 209, 396, 583)
_ALERT_X = (24, 292, 532, 619, 693)
_NAVY = "0.086 0.165 0.251"
_INK = "0.098 0.153 0.204"
_PALE = "0.941 0.957 0.969"
_RULE = "0.780 0.827 0.863"
_WHITE = "1 1 1"
_BAR_COLORS = {"favorable": "0.078 0.443 0.341", "unfavorable": "0.702 0.322 0.047",
               "unchanged": "0.345 0.392 0.439"}


def _visible_text(value):
    """Visible ASCII spelling, with a disjoint alphabet for literal and encoded backslashes."""
    if type(value) is not str or not display_characters(value) or formula_prefix(value):
        raise PdfError("unsafe PDF text")
    pieces = []
    for char in value:
        if char == "\\":
            pieces.append("\\\\")
        elif ord(char) <= 126:
            pieces.append(char)
        elif ord(char) <= 0xFFFF:
            pieces.append(f"\\u{ord(char):04X}")
        else:
            pieces.append(f"\\U{ord(char):08X}")
    return "".join(pieces)


def _literal(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _money(cents):
    if type(cents) is not int:
        raise PdfError("amount requires integer cents")
    whole, fraction = divmod(abs(cents), 100)
    return ("-" if cents < 0 else "") + f"{whole}.{fraction:02d}"


def _percent(bps):
    return "N/A" if bps is None else _money(bps) + "%"


def _wrapped(field, value, length):
    # Keep every Unicode spelling on one physical line for a human reader.
    chunks = [""]
    for glyph in re.findall(r"\\\\|\\u[0-9A-F]{4}|\\U[0-9A-F]{8}|.", _visible_text(value)):
        if len(chunks[-1]) + len(glyph) > length:
            chunks.append("")
        chunks[-1] += glyph
    return [f"{field}: " + chunks[0], *(f"{field} (continued): " + chunk for chunk in chunks[1:])]


class _Page:
    def __init__(self):
        self.lines = ["q"]
        self.color = None

    def fill(self, color):
        if self.color != color:
            self.lines.append(color + " rg")
            self.color = color

    def rect(self, x, y, width, height, color):
        self.fill(color)
        self.lines.append(f"{x} {y} {width} {height} re f")

    def text(self, x, y, text, size=9, font="F1", color=_INK):
        self.fill(color)
        self.lines.append(f"BT /{font} {size} Tf 1 0 0 1 {x} {y} Tm ({_literal(text)}) Tj ET")

    def cells(self, y, positions, values, *, header=False, shade=False):
        if header or shade:
            self.rect(20, y - 4, 752, 13, _NAVY if header else _PALE)
        ends = (*positions[1:], 772)
        for x, end, text in zip(positions, ends, values, strict=True):
            # Courier glyphs are exactly 3/5 em wide. Fit using integer points.
            size = min(8, (end - x - 3) * 5 // (3 * max(1, len(text))))
            if size < 1:
                raise PdfError("table cell exceeds the visible column")
            self.text(x, y, text, size, "F3", _WHITE if header else _INK)

    def footer(self, number, count):
        self.rect(20, 32, 752, 1, _RULE)
        self.text(666, 15, f"Page {number} of {count}", 9, "F1")
        return ("\n".join([*self.lines, "Q", ""])).encode("ascii")


def _measures(row):
    prior, budget = row["vs_prior"], row["vs_budget"]
    if type(budget["material_alert"]) is not bool:
        raise PdfError("material alert requires a boolean")
    return (_visible_text(row["polarity"]), _money(row["current_actual_cents"]), _money(row["prior_actual_cents"]),
            _money(prior["delta_cents"]), _percent(prior["delta_bps"]), _visible_text(prior["direction"]),
            _money(row["current_budget_cents"]), _money(budget["delta_cents"]), _percent(budget["delta_bps"]),
            _visible_text(budget["direction"]), "YES" if budget["material_alert"] else "NO")


def _statement(page, header_y, statement, headline=False):
    page.cells(header_y, _TABLE_X, TABLE_HEADER, header=True)
    for index, row in enumerate(statement["lines"], 1):
        page.cells(header_y - 13 * index, _TABLE_X, (_visible_text(row["code"]), *_measures(row)), shade=index % 2 == 0)

    top = header_y - 112
    page.text(24, top, "Headline Margins" if headline else "Margins", 11, "F2")
    page.cells(top - 16, _MARGIN_X, MARGIN_HEADER, header=True)
    for i, metric in enumerate(("gross_margin", "operating_margin"), 1):
        values = [_percent(statement["margins"][col][metric + "_bps"]) for col in finance.COLUMNS]
        page.cells(top - 16 - 13 * i, _MARGIN_X, (metric, *values), shade=i == 2)


def _chart(page, lines):
    page.text(24, 180, "Budget variance by P&L line", 13, "F2")
    maximum = max(1, *(abs(row["vs_budget"]["delta_cents"]) for row in lines))
    page.rect(430, 52, 1, 116, _RULE)
    for index, row in enumerate(lines):
        variance = row["vs_budget"]
        delta = variance["delta_cents"]
        width = max(1, abs(delta) * 170 // maximum)
        x = 430 - width if delta < 0 else 430
        y = 157 - 17 * index
        page.rect(x, y, width, 7, _BAR_COLORS[variance["direction"]])
        page.text(24, y, _visible_text(row["code"]), 9, "F3")
        page.text(648, y, _money(delta), 8, "F3")


def _scorecard(summary):
    page = _Page()
    title_lines = _wrapped("Title", summary["title"], 145)
    bottom = 516 - 10 * (len(title_lines) - 1)
    page.rect(0, bottom, 792, 612 - bottom, _NAVY)
    page.text(24, 591, "Executive Scorecard", 11, "F2", _WHITE)
    for i, title in enumerate(title_lines):
        if len(title) <= 47 and len(title_lines) == 1:
            page.text(24, 568, title, 15, "F2", _WHITE)
        else:
            page.text(24, 568 - 10 * i, title, 7, "F3", _WHITE)
    for label, key, x, y in (("Report ID", "report_id", 24, 36), ("Currency", "currency", 405, 36),
                             ("Mode", "period_mode", 557, 36), ("Current period", "current_period", 24, 22),
                             ("Prior period", "prior_period", 245, 22), ("Policy SHA-256", "policy_sha256", 24, 8)):
        page.text(x, bottom + y, label + ": " + _visible_text(summary[key]), 8, "F3", _WHITE)

    page.text(557, bottom + 8, f"Format version: {summary['format_version']}", 8, "F3", _WHITE)
    headline = summary["headline"]
    amounts = {line["code"]: _money(line["current_actual_cents"]) for line in headline["lines"]}
    margins = headline["margins"]["current_actual"]
    cards = (("Net Revenue", amounts["net_revenue"], None),
             ("Gross Profit / Gross Margin", amounts["gross_profit"], _percent(margins["gross_margin_bps"])),
             ("Operating Income / Operating Margin", amounts["operating_income"], _percent(margins["operating_margin_bps"])),
             ("Material Budget Alerts", str(len(summary["material_variances"])), None))
    for i, (label, value, ratio) in enumerate(cards):
        x = 20 + i * 190
        page.rect(x, bottom - 53, 182, 46, _PALE)
        page.rect(x, bottom - 53, 2, 46, _RULE)
        page.text(x + 8, bottom - 19, label, 8, "F2")
        page.text(x + 8, bottom - 35, value, 12, "F3")
        if ratio is not None:
            page.text(x + 8, bottom - 47, ratio, 8, "F3")
    page.text(24, bottom - 72, "Headline P&L", 13, "F2")
    _statement(page, bottom - 88, headline, headline=True)
    _chart(page, headline["lines"])
    return page


def _section(title):
    page = _Page()
    page.rect(0, 562, 792, 50, _NAVY)
    page.text(24, 579, title, 19, "F2", _WHITE)
    return page


def _dimension_pages(summary, dimension):
    groups = summary["by_" + dimension]
    title = dimension.title()
    for start in range(0, len(groups), 2):
        page = _section(title + " Variance")
        for i, group in enumerate(groups[start:start + 2]):
            y = 535 - 250 * i
            page.text(24, y, title + ": " + _visible_text(group[dimension]), 10, "F3")
            _statement(page, y - 19, group)
        yield page


def _account_pages(accounts):
    page = _section("Account Detail")
    page.cells(542, _TABLE_X, ACCOUNT_HEADER, header=True)
    y = 522
    for account in accounts:
        label = _wrapped("Label", account["label"], 132)
        height = 34 + 11 * len(label)
        if y - height < 36:
            yield page
            page = _section("Account Detail")
            page.cells(542, _TABLE_X, ACCOUNT_HEADER, header=True)
            y = 522
        page.text(24, y, "Account: " + _visible_text(account["account_code"]), 9, "F3")
        for i, chunk in enumerate(label):
            page.text(24, y - 13 - 11 * i, chunk, 8, "F3")
        page.cells(y - height + 15, _TABLE_X, (_visible_text(account["category"]), *_measures(account)), shade=True)
        y -= height
    yield page


def _alert_pages(alerts):
    for start in range(0, max(1, len(alerts)), 32):
        page = _section("Material Variances")
        page.cells(542, _ALERT_X, ALERT_HEADER, header=True)
        if not alerts:
            page.text(24, 523, "NONE", 10, "F3")
        for index, alert in enumerate(alerts[start:start + 32]):
            values = (_visible_text(alert["scope"]), _visible_text(alert["code"]), _money(alert["delta_cents"]),
                      _percent(alert["delta_bps"]), _visible_text(alert["direction"]))
            page.cells(522 - 15 * index, _ALERT_X, values, shade=index % 2 == 1)
        yield page


def _page_streams(summary):
    pages = [_scorecard(summary), *_dimension_pages(summary, "segment"), *_dimension_pages(summary, "region"),
             *_account_pages(summary["by_account"]), *_alert_pages(summary["material_variances"])]
    return [page.footer(i, len(pages)) for i, page in enumerate(pages, 1)]


def _pdf_document(streams):
    kids = " ".join(f"{6 + 2 * i} 0 R" for i in range(len(streams)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {len(streams)} /Kids [{kids}] >>".encode("ascii")]
    for font in ("Helvetica", "Helvetica-Bold", "Courier"):
        objects.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>".encode("ascii"))
    for i, stream in enumerate(streams):
        objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 792 612] /Resources << /Font "
                        f"<< /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> /Contents {7 + 2 * i} 0 R >>").encode("ascii"))
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")
    raw = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(raw)
    size = len(objects) + 1
    raw.extend(f"xref\n0 {size}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        raw.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    raw.extend(f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(raw)


def render_pdf(summary: dict) -> bytes:
    """Render an uncompressed, auditable PDF 1.4 board report in policy order."""
    try:
        if type(summary["format_version"]) is not int or summary["format_version"] != 1:
            raise PdfError("unsupported report format")
        return _pdf_document(_page_streams(summary))
    except (KeyError, TypeError, IndexError) as exc:
        raise PdfError("invalid report structure") from exc


# The reader accepts the single-subsection, uncompressed PDF profile emitted
# above. Dictionary names in literal report text have no PDF dictionary meaning.
_ACTIVE_NAMES = {
    b"JavaScript", b"JS", b"OpenAction", b"AA", b"Launch", b"URI", b"GoToR",
    b"GoToE", b"SubmitForm", b"ImportData", b"RichMedia", b"EmbeddedFiles",
    b"Filespec", b"AcroForm", b"Encrypt",
}
_TEXT_OPERATOR = re.compile(
    rb"BT /F[123] ([0-9]{1,3}) Tf 1 0 0 1 (-?[0-9]{1,4}) (-?[0-9]{1,4}) Tm "
    rb"\(((?:[^()\\]|\\[()\\])*)\) Tj ET"
)
_COLOR_OPERATOR = re.compile(rb"(?:0(?:\.[0-9]{1,3})?|1)(?: (?:0(?:\.[0-9]{1,3})?|1)){2} rg")
_RECT_OPERATOR = re.compile(rb"([0-9]{1,3}) ([0-9]{1,3}) ([0-9]{1,3}) ([0-9]{1,3}) re f")


def _pdf_check(condition, reason):
    if not condition:
        raise PdfError(reason)


def _objects(raw):
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    _pdf_check(type(raw) is bytes and len(raw) <= 16_777_216, "PDF_SIZE")
    _pdf_check(raw.startswith(header) and b"\x00" not in raw, "PDF_HEADER")
    end = re.search(rb"\nstartxref\n([0-9]{1,8})\n%%EOF\n\Z", raw[-64:])
    _pdf_check(end, "PDF_TRAILER")
    start = int(end[1])
    table = re.compile(rb"xref\n0 ([1-9][0-9]{0,3})\n0000000000 65535 f \n").match(raw, start)
    _pdf_check(table, "PDF_XREF")
    size = int(table[1])
    # Even one group, account or alert per page cannot exceed these policy maxima.
    _pdf_check(10 <= size <= 6 + 2 * (1 + 32 + 128 + 359) and size % 2 == 0, "PDF_OBJECT_COUNT")
    entry = table.end()
    offset = len(header)
    objects = []
    for number in range(1, size):
        record = raw[entry:entry + 20]
        _pdf_check(re.fullmatch(rb"[0-9]{10} 00000 n \n", record), "PDF_XREF_ENTRY")
        _pdf_check(int(record[:10]) == offset, "PDF_XREF_OFFSET")
        prefix = f"{number} 0 obj\n".encode("ascii")
        _pdf_check(raw.startswith(prefix, offset), "PDF_OBJECT_NUMBER")
        body_start = offset + len(prefix)
        body_end = raw.find(b"\nendobj\n", body_start, start)
        _pdf_check(body_end >= body_start, "PDF_OBJECT_BOUNDARY")
        body = raw[body_start:body_end]
        dictionary = body.partition(b"\nstream\n")[0]
        _pdf_check(len(dictionary) <= 8192, "PDF_DICTIONARY_SIZE")
        names = re.findall(rb"/([a-zA-Z]+)", dictionary)
        _pdf_check(not _ACTIVE_NAMES.intersection(names), "PDF_ACTIVE_NAME")
        _pdf_check(b"Filter" not in names, "PDF_FILTER")
        objects.append(body)
        entry += 20
        offset = body_end + len(b"\nendobj\n")
    _pdf_check(offset == start, "PDF_ORPHAN_OBJECT")
    trailer = f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    _pdf_check(raw[entry:] == trailer, "PDF_TRAILER")
    return objects


def _document_streams(raw):
    objects = _objects(raw)
    pages = (len(objects) - 5) // 2
    _pdf_check(objects[0] == b"<< /Type /Catalog /Pages 2 0 R >>", "PDF_CATALOG")
    kids = " ".join(f"{6 + 2*i} 0 R" for i in range(pages))
    tree = f"<< /Type /Pages /Count {pages} /Kids [{kids}] >>".encode()
    _pdf_check(objects[1] == tree, "PDF_PAGE_TREE")
    for font, body in zip(("Helvetica", "Helvetica-Bold", "Courier"), objects[2:5], strict=True):
        expected = f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding /WinAnsiEncoding >>".encode()
        _pdf_check(body == expected, "PDF_FONT")
    streams = []
    for i in range(pages):
        expected = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 792 612] /Resources << "
                    b"/Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> /Contents "
                    + f"{7 + 2*i} 0 R >>".encode())
        _pdf_check(objects[5 + 2*i] == expected, "PDF_PAGE")
        body = objects[6 + 2*i]
        length = re.match(rb"<< /Length ([0-9]{1,8}) >>\nstream\n", body)
        _pdf_check(length and body.endswith(b"\nendstream"), "PDF_STREAM")
        content = body[length.end():-len(b"endstream")]
        _pdf_check(int(length[1]) == len(content), "PDF_STREAM_LENGTH")
        streams.append(content)
    return streams


def pdf_page_count(raw_bytes: bytes) -> int:
    """Read the page count through the validated xref and page tree."""
    return len(_document_streams(raw_bytes))


def _page_content(stream):
    lines = stream.split(b"\n", 4096)
    _pdf_check(4 <= len(lines) <= 4096 and lines[0] == b"q" and lines[-2:] == [b"Q", b""], "PDF_GRAPHICS")
    text, rectangles = [], []
    color = b"0 0 0"
    for line in lines[1:-2]:
        _pdf_check(0 < len(line) <= 4096 and line.isascii(), "PDF_OPERATOR")
        if _COLOR_OPERATOR.fullmatch(line):
            color = line[:-3]
        elif rectangle := _RECT_OPERATOR.fullmatch(line):
            x, y, width, height = map(int, rectangle.groups())
            _pdf_check(x + width <= 792 and y + height <= 612, "PDF_RECTANGLE")
            rectangles.append((x, y, width, height, color))
        elif operator := _TEXT_OPERATOR.fullmatch(line):
            size, x, y = map(int, operator.groups()[:3])
            _pdf_check(size > 0, "PDF_FONT_SIZE")
            _pdf_check(0 <= x <= 792 and 0 <= y <= 612, "PDF_TEXT_POSITION")
            literal = re.sub(rb"\\([()\\])", rb"\1", operator[4]).decode("ascii")
            _pdf_check(all(32 <= ord(c) <= 126 for c in literal), "PDF_LITERAL")
            text.append(literal)
        else:
            raise PdfError("PDF_OPERATOR")
    return text, rectangles


class _TextRows:
    """Consume each visible string once, in the declared page and column order."""

    def __init__(self, texts):
        self.texts = iter(texts)
        self.next = next(self.texts, None)

    def take(self):
        value = self.next
        _pdf_check(value is not None, "PDF_MISSING_TEXT")
        self.next = next(self.texts, None)
        return value

    def expect(self, *labels):
        for label in labels:
            _pdf_check(self.take() == label, "PDF_TABLE_HEADER")

    def field(self, prefix):
        value = self.take()
        _pdf_check(value.startswith(prefix), "PDF_FIELD")
        return value[len(prefix):]

    def label(self, name, limit):
        value = self.field(name + ": ")
        continuation = f"{name} (continued): "
        while self.next is not None and self.next.startswith(continuation):
            value += self.field(continuation)
            _pdf_check(len(value) <= 10 * limit, "PDF_LABEL_LENGTH")
        # Only literal backslashes and canonical Unicode escapes belong here.
        pieces = []
        for match in re.finditer(r"\\\\|\\u[0-9A-F]{4}|\\U[0-9A-F]{8}|[^\\]+|\\", value):
            s = match[0]
            if s == "\\\\":
                pieces.append("\\")
            elif s.startswith("\\"):
                _pdf_check(len(s) in (6, 10), "PDF_TEXT_ESCAPE")
                code = int(s[2:], 16)
                _pdf_check(127 <= code <= 0x10FFFF and (len(s) == 10) == (code > 0xFFFF), "PDF_TEXT_ESCAPE")
                pieces.append(chr(code))
            else:
                pieces.append(s)
        decoded = "".join(pieces)
        _pdf_check(safe_label(decoded, limit), "PDF_UNSAFE_LABEL")
        return decoded


def _hundredths(text):
    _pdf_check(re.fullmatch(r"-?(0|[1-9][0-9]{0,31})\.[0-9]{2}", text) and text != "-0.00", "PDF_AMOUNT")
    return int(text.replace(".", ""))


def _read_percent(text):
    if text == "N/A":
        return None
    _pdf_check(text.endswith("%"), "PDF_PERCENT")
    return _hundredths(text[:-1])


def _slug(value):
    _pdf_check(SLUG.fullmatch(value), "PDF_ID")
    return value


def _line_values(rows, category):
    polarity = rows.take()
    _pdf_check(polarity == ("cost" if category in finance.COSTS else "positive"), "PDF_POLARITY")
    row = {"polarity": polarity, "current_actual_cents": _hundredths(rows.take()),
           "prior_actual_cents": _hundredths(rows.take())}

    def variance():
        return {"delta_cents": _hundredths(rows.take()), "delta_bps": _read_percent(rows.take()),
                "direction": rows.take()}

    row["vs_prior"] = variance()
    row["current_budget_cents"] = _hundredths(rows.take())
    row["vs_budget"] = variance()
    flag = rows.take()
    _pdf_check(flag in ("YES", "NO"), "PDF_ALERT_FLAG")
    row["vs_budget"]["material_alert"] = flag == "YES"
    return row


def _read_statement(rows, heading):
    rows.expect(*TABLE_HEADER)
    lines = []
    for code in finance.LINES:
        rows.expect(code)
        lines.append({"code": code, **_line_values(rows, code)})
    rows.expect(heading, *MARGIN_HEADER)
    margins = {column: {} for column in finance.COLUMNS}
    for metric in ("gross_margin", "operating_margin"):
        rows.expect(metric)
        for column in finance.COLUMNS:
            margins[column][metric + "_bps"] = _read_percent(rows.take())
    return {"lines": lines, "margins": margins}


def _read_scorecard(rows, rectangles):
    rows.expect("Executive Scorecard")
    summary = {"title": rows.label("Title", 96),
               "report_id": _slug(rows.field("Report ID: ")), "currency": rows.field("Currency: "),
               "period_mode": rows.field("Mode: "), "current_period": rows.field("Current period: "),
               "prior_period": rows.field("Prior period: "), "policy_sha256": rows.field("Policy SHA-256: ")}
    version = rows.field("Format version: ")
    _pdf_check(version == "1", "PDF_FORMAT_VERSION")
    summary["format_version"] = int(version)
    periods = PERIODS.get(summary["period_mode"])
    _pdf_check(CURRENCY.fullmatch(summary["currency"]) and periods
               and periods.fullmatch(summary["prior_period"]) and periods.fullmatch(summary["current_period"])
               and summary["prior_period"] < summary["current_period"]
               and re.fullmatch("[0-9a-f]{64}", summary["policy_sha256"]), "PDF_METADATA")
    rows.expect("Net Revenue")
    revenue = _hundredths(rows.take())
    rows.expect("Gross Profit / Gross Margin")
    gross, gross_margin = _hundredths(rows.take()), _read_percent(rows.take())
    rows.expect("Operating Income / Operating Margin")
    income, income_margin = _hundredths(rows.take()), _read_percent(rows.take())
    rows.expect("Material Budget Alerts")
    alert_count = rows.take()
    rows.expect("Headline P&L")
    headline = _read_statement(rows, "Headline Margins")
    actual = {row["code"]: row["current_actual_cents"] for row in headline["lines"]}
    margins = headline["margins"]["current_actual"]
    _pdf_check((revenue, gross, income, gross_margin, income_margin)
               == (actual["net_revenue"], actual["gross_profit"], actual["operating_income"],
                   margins["gross_margin_bps"], margins["operating_margin_bps"]), "PDF_KPI")
    rows.expect("Budget variance by P&L line")
    _check_chart(rows, rectangles, headline["lines"])
    summary.update(headline=headline, by_segment=[], by_region=[], by_account=[], material_variances=[])
    return summary, alert_count


def _check_chart(rows, rectangles, lines):
    maximum = max(1, *(abs(row["vs_budget"]["delta_cents"]) for row in lines))
    colors = {"favorable": b"0.078 0.443 0.341", "unfavorable": b"0.702 0.322 0.047",
              "unchanged": b"0.345 0.392 0.439"}
    for i, row in enumerate(lines):
        rows.expect(row["code"])
        delta = row["vs_budget"]["delta_cents"]
        _pdf_check(_hundredths(rows.take()) == delta, "PDF_CHART_LABEL")
        width = max(1, abs(delta) * 170 // maximum)
        origin = 430 - width if delta < 0 else 430
        color = colors.get(row["vs_budget"]["direction"])
        _pdf_check((origin, 157 - 17*i, width, 7, color) in rectangles, "PDF_CHART_BAR")


def _append_detail(rows, section, summary):
    if section in ("Segment Variance", "Region Variance"):
        name = section.split()[0]
        key = name.lower()
        groups = summary["by_" + key]
        while rows.next is not None:
            group = _slug(rows.field(name + ": "))
            _pdf_check(len(groups) < 16 and all(g[key] != group for g in groups), "PDF_DIMENSION")
            groups.append({key: group, **_read_statement(rows, "Margins")})
    elif section == "Account Detail":
        rows.expect(*ACCOUNT_HEADER)
        accounts = summary["by_account"]
        while rows.next is not None:
            code = _slug(rows.field("Account: "))
            _pdf_check(len(accounts) < 128 and all(a["account_code"] != code for a in accounts), "PDF_ACCOUNT")
            label = rows.label("Label", 64)
            category = rows.take()
            _pdf_check(category in finance.CATEGORIES, "PDF_ACCOUNT_CATEGORY")
            accounts.append({"account_code": code, "label": label, "category": category,
                             **_line_values(rows, category)})
    else:
        _pdf_check(section == "Material Variances", "PDF_SECTION")
        rows.expect(*ALERT_HEADER)
        if rows.next == "NONE":
            rows.take()
            return
        while rows.next is not None:
            alerts = summary["material_variances"]
            _pdf_check(len(alerts) < 359, "PDF_ALERT_LIMIT")
            alerts.append({"scope": rows.take(), "code": rows.take(), "delta_cents": _hundredths(rows.take()),
                           "delta_bps": _read_percent(rows.take()), "direction": rows.take(), "material_alert": True})


def verify_pdf_bytes(raw_bytes: bytes, expected_summary: dict | None = None) -> dict:
    """Decode the emitted PDF profile and cross-foot the values displayed on its pages."""
    streams = _document_streams(raw_bytes)
    for page, stream in enumerate(streams, 1):
        values, rectangles = _page_content(stream)
        _pdf_check(values and values[-1] == f"Page {page} of {len(streams)}", "PDF_FOOTER")
        rows = _TextRows(values[:-1])
        if page == 1:
            summary, alert_count = _read_scorecard(rows, rectangles)
        else:
            _append_detail(rows, rows.take(), summary)
        _pdf_check(rows.next is None, "PDF_TRAILING_TEXT")
    _pdf_check(alert_count == str(len(summary["material_variances"])), "PDF_ALERT_COUNT")
    _pdf_check(summary["by_segment"] and summary["by_region"] and summary["by_account"], "PDF_SECTIONS")
    try:
        xlsx_pack._check_financials(summary)
    except (finance.ReconciliationError, xlsx_pack.XlsxError) as exc:
        raise PdfError(str(exc)) from exc
    # Seal geometry, paint order, headings and pagination after independent text
    # extraction. This catches overpainting, duplicate text, shifts and recoloring.
    _pdf_check(streams == _page_streams(summary), "PDF_VISIBLE_LAYOUT")
    if expected_summary is not None:
        _pdf_check(summary == expected_summary, "PDF_EXPECTED_SUMMARY")
    return summary
