"""Independent byte offset, object graph, visible financial and paint checks."""
from copy import deepcopy
import re
from types import SimpleNamespace
import unittest

from exec_report import pdf_pack as pdf
from exec_report import reconcile as finance
from tests.test_reconcile import CURRENT, PRIOR, policy, report, row


def change_pdf(raw, *, body_edit=None, stream_edit=None):
    """Edit test parts, rebuilding xref and stream lengths to reach deeper checks."""
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    result = bytearray(header)
    offsets = []
    for item in re.finditer(rb"^(\d+) 0 obj\n(.*?)\nendobj\n", raw, re.MULTILINE | re.DOTALL):
        number, body = int(item[1]), item[2]
        if stream_edit and b"\nstream\n" in body:
            _, content = body.split(b"\nstream\n", 1)
            data = stream_edit((number - 7) // 2, content.removesuffix(b"endstream"))
            body = f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"endstream"
        if body_edit:
            body = body_edit(number, body)
        offsets.append(len(result))
        result.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = len(result)
    size = len(offsets) + 1
    result.extend(f"xref\n0 {size}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        result.extend(f"{offset:010d} 00000 n \n".encode())
    result.extend(f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(result)


class PdfReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = report()
        cls.raw = pdf.render_pdf(cls.summary)

    def reject(self, raw, code):
        with self.assertRaisesRegex(pdf.PdfError, code):
            pdf.verify_pdf_bytes(raw)

    def alter_first_page(self, old, new):
        def edit(i, stream):
            if i == 0:
                self.assertIn(old, stream)
                return stream.replace(old, new, 1)
            return stream
        return change_pdf(self.raw, stream_edit=edit)

    def test_round_trip_visible(self):
        self.assertEqual(pdf.verify_pdf_bytes(self.raw), self.summary)
        self.assertEqual(pdf.verify_pdf_bytes(self.raw, self.summary), self.summary)
        self.assertGreaterEqual(pdf.pdf_page_count(self.raw), 2)

    def test_literal_pdf_words_and_unicode_escapes(self):
        s = deepcopy(self.summary)
        s["title"] = r"(Page 1 of 7) /JavaScript /URI /Launch /Filter 3 Tr \u0000" + "漢🔷"
        s["by_account"][0]["label"] = "Label (continued): \\ () /AA"
        self.assertEqual(pdf.verify_pdf_bytes(pdf.render_pdf(s)), s)

    def test_size(self):
        self.reject(self.raw.ljust(16_777_217, b"x"), "PDF_SIZE")

    def test_header_nul_eof(self):
        self.reject(self.raw.replace(b"PDF-1.4", b"PDF-1.5", 1), "PDF_HEADER")
        self.reject(self.raw.replace(b"Helvetica", b"Helv\0tica", 1), "PDF_HEADER")
        self.reject(self.raw[:-2], "PDF_TRAILER")

    def test_xref_entries(self):
        start = int(re.search(rb"startxref\n(\d+)\n%%EOF", self.raw)[1])
        xref, records = self.raw[start:].split(b"0000000000 65535 f \n", 1)
        count = int(xref.split()[-1])
        for number in range(1, count):
            rec = records[(number - 1) * 20:number * 20]
            self.assertRegex(rec, rb"^\d{10} 00000 n \n$")
            pos = int(rec[:10])
            self.assertTrue(self.raw.startswith(f"{number} 0 obj\n".encode(), pos))

    def test_xref_offset(self):
        self.assertIn(b"0000000015 00000 n ", self.raw)
        self.reject(self.raw.replace(b"0000000015 00000 n ", b"0000000016 00000 n "), "PDF_XREF_OFFSET")

    def test_xref_object_number(self):
        self.reject(self.raw.replace(b"\n3 0 obj\n", b"\n2 0 obj\n"), "PDF_OBJECT_NUMBER")

    def test_startxref_and_trailer(self):
        _, xref, end = self.raw.rsplit(b"\n", 3)[:3]
        self.assertEqual(end, b"%%EOF")
        self.reject(self.raw.replace(b"startxref\n" + xref, b"startxref\n" + str(int(xref) + 1).encode()),
                    "PDF_XREF")
        self.reject(self.raw.replace(b"/Root 1 0 R >>", b"/Root 2 0 R >>"), "PDF_TRAILER")

    def test_stream_length(self):
        def change_length(i, obj):
            if i == 7:
                match = re.match(rb"<< /Length (\d+)", obj)
                return obj.replace(match[1], str(int(match[1]) - 1).encode(), 1)
            return obj
        self.reject(change_pdf(self.raw, body_edit=change_length), "PDF_STREAM_LENGTH")

    def test_active_names(self):
        for key in (b"JavaScript", b"JS", b"OpenAction", b"AA", b"Launch", b"URI", b"GoToR",
                    b"GoToE", b"SubmitForm", b"ImportData", b"RichMedia", b"EmbeddedFiles",
                    b"Filespec", b"AcroForm", b"Encrypt"):
            with self.subTest(key=key):
                self.reject(change_pdf(self.raw, body_edit=lambda i, b: b.replace(b"/Catalog", b"/Catalog /" + key + b" 0")
                                       if i == 1 else b), "PDF_ACTIVE_NAME")

    def test_filter(self):
        data = change_pdf(self.raw, body_edit=lambda i, b: b.replace(b"/Length", b"/Filter /FlateDecode /Length")
                          if i == 7 else b)
        self.reject(data, "PDF_FILTER")

    def test_page_graph(self):
        for source, target, reason in ((b"/Pages 2 0 R", b"/Pages 1 0 R", "PDF_CATALOG"),
                                       (b"/Kids [6 0 R", b"/Kids [7 0 R", "PDF_PAGE_TREE"),
                                       (b"WinAnsiEncoding", b"MacRomaEncoding", "PDF_FONT"),
                                       (b"/F1 3 0 R", b"/F1 5 0 R", "PDF_PAGE"),
                                       (b"[0 0 792 612]", b"[0 0 612 792]", "PDF_PAGE")):
            with self.subTest(source=source):
                self.reject(self.raw.replace(source, target, 1), reason)

    def test_graphics_pairs(self):
        self.reject(self.alter_first_page(b"q\n", b"Q\n"), "PDF_GRAPHICS")
        self.reject(self.alter_first_page(b") Tj ET", b") Tj"), "PDF_OPERATOR")

    def test_invisible_text(self):
        self.reject(self.alter_first_page(b" Tf 1 0 0 1 ", b" Tf 3 Tr 1 0 0 1 "), "PDF_OPERATOR")

    def test_font_size(self):
        self.reject(self.alter_first_page(b"11 Tf", b"0 Tf"), "PDF_FONT_SIZE")

    def test_text_position(self):
        for new in (b"793 591 Tm", b"24 -1 Tm", b"24 613 Tm"):
            self.reject(self.alter_first_page(b"24 591 Tm", new), "PDF_TEXT_POSITION")

    def test_footers(self):
        self.reject(self.alter_first_page(b"(Page 1 of ", b"(Page 2 of "), "PDF_FOOTER")
        self.reject(change_pdf(self.raw, stream_edit=lambda i, b: re.sub(rb"^BT [^\n]+\(Page [0-9]+ of [0-9]+\) Tj ET\n",
                                                                        b"", b, flags=re.MULTILINE)),
                    "PDF_FOOTER")

    def test_format_version(self):
        self.reject(self.alter_first_page(b"(Format version: 1)", b"(Format version: 2)"), "PDF_FORMAT_VERSION")

    def test_kpi(self):
        net = next(r for r in self.summary["headline"]["lines"] if r["code"] == "net_revenue")
        cents = net["current_actual_cents"]
        old = f"({cents // 100}.{cents % 100:02})".encode()
        new = f"({cents // 100}.{(cents + 1) % 100:02})".encode()
        self.reject(self.alter_first_page(old, new), "PDF_KPI")

    def test_chart_color(self):
        self.reject(self.alter_first_page(b"0.078 0.443 0.341 rg", b"0.345 0.392 0.439 rg"), "PDF_CHART_BAR")

    def test_chart_geometry(self):
        lines = self.summary["headline"]["lines"]
        maximum = max(abs(row["vs_budget"]["delta_cents"]) for row in lines)
        for i, line in enumerate(lines):
            delta = line["vs_budget"]["delta_cents"]
            w = max(1, abs(delta) * 170 // maximum)
            x, y = (430 - w if delta < 0 else 430), 157 - 17 * i
            bar = f"{x} {y} {w} 7 re f".encode()
            self.reject(self.alter_first_page(bar, f"{x+1} {y} {w} 7 re f".encode()), "PDF_CHART_BAR")

    def test_layout_replay(self):
        self.reject(self.alter_first_page(b"24 591 Tm", b"24 509 Tm"), "PDF_VISIBLE_LAYOUT")
        self.reject(self.alter_first_page(b"Q\n", b"1 1 1 rg\n0 0 792 612 re f\nQ\n"), "PDF_VISIBLE_LAYOUT")

    def test_cross_foot_drift(self):
        s = deepcopy(self.summary)
        s["by_account"][0]["current_actual_cents"] += 1
        self.reject(pdf.render_pdf(s), "CROSS_FOOT_MISMATCH")

    def test_visible_derived_values(self):
        for field, value in (("delta_bps", -99999), ("direction", "unchanged")):
            s = deepcopy(self.summary)
            s["by_account"][0]["vs_prior"][field] = value
            self.reject(pdf.render_pdf(s), "VARIANCE_MISMATCH")
        s = deepcopy(self.summary)
        s["by_region"][0]["margins"]["prior_actual"]["gross_margin_bps"] = -12345
        self.reject(pdf.render_pdf(s), "MARGIN_MISMATCH")

    def test_alert_table_parity(self):
        s = deepcopy(self.summary)
        item = s["by_account"][0]["vs_budget"]
        item["material_alert"] = not item["material_alert"]
        self.reject(pdf.render_pdf(s), "MATERIAL_VARIANCES")

    def test_expected_summary(self):
        expected = deepcopy(self.summary)
        expected["title"] += "!"
        with self.assertRaisesRegex(pdf.PdfError, "PDF_EXPECTED_SUMMARY"):
            pdf.verify_pdf_bytes(self.raw, expected)

    def test_decimal_grammar(self):
        for amount in (b"0.000", b"-0.00", b"1e+03", b"+1.00"):
            self.reject(self.alter_first_page(b"(128.00)", b"(" + amount + b")"), "PDF_AMOUNT")

    def test_bar_chart_labels(self):
        def replace_last(i, data):
            if i == 0:
                tail = data.index(b"(Budget variance by P&L line)")
                return data[:tail] + data[tail:].replace(b"(20.00)", b"(20.01)", 1)
            return data
        self.reject(change_pdf(self.raw, stream_edit=replace_last), "PDF_CHART_LABEL")


_PDF_TEST = "tests.test_pdf_pack.PdfReaderTests.test_"
READER_MUTATIONS = [("pdf_pack", _PDF_TEST + method, old, new) for method, old, new in (
    ("size", "len(raw) <= 16_777_216", "True"),
    ("xref_offset", "int(record[:10]) == offset", "True"),
    ("xref_object_number", "raw.startswith(prefix, offset)", "True"),
    ("stream_length", "int(length[1]) == len(content)", "True"),
    ("active_names", 'b"JavaScript", b"JS"', 'b"JS"'),
    ("active_names", 'b"URI", b"GoToR"', 'b"GoToR"'),
    ("filter", 'b"Filter" not in names', 'True'),
    ("invisible_text", ' Tf 1 0 0 1 (-?[0-9]', ' Tf (?:3 Tr )?1 0 0 1 (-?[0-9]'),
    ("text_position", "0 <= x <= 792 and 0 <= y <= 612", "True"),
    ("font_size", '_pdf_check(size > 0, "PDF_FONT_SIZE")', 'pass'),
    ("graphics_pairs", 'lines[0] == b"q" and ', ''),
    ("footers", 'values and values[-1] == f"Page {page} of {len(streams)}"', 'bool(values)'),
    ("kpi", '_pdf_check((revenue, gross, income, gross_margin, income_margin)', '_pdf_check(True or (revenue, gross, income, gross_margin, income_margin)'),
    ("chart_geometry", '(origin, 157 - 17*i, width, 7, color) in rectangles', 'True'),
    ("layout_replay", 'streams == _page_streams(summary)', 'True'),
    ("cross_foot_drift", 'xlsx_pack._check_financials(summary)', 'pass'),
    ("expected_summary", '_pdf_check(summary == expected_summary,', '_pdf_check(True,'),
    ("bar_chart_labels", '_hundredths(rows.take()) == delta', 'isinstance(_hundredths(rows.take()), int)'),
)]


def _written_streams(raw):
    streams = []
    for match in re.finditer(rb"<< /Length ([0-9]+) >>\nstream\n", raw):
        end = match.end() + int(match[1])
        if raw[end:end + 9] != b"endstream":
            raise AssertionError("stream length differs from declared length")
        streams.append(raw[match.end():end])
    return streams


class PdfWriterTests(unittest.TestCase):
    def test_document_offsets_and_determinism(self):
        raw = pdf.render_pdf(report())
        self.assertEqual(raw, pdf.render_pdf(report()))
        self.assertTrue(raw.startswith(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"))
        self.assertTrue(raw.endswith(b"%%EOF\n"))
        start = int(raw.split(b"startxref\n")[-1].splitlines()[0])
        self.assertEqual(raw[start:start + 5], b"xref\n")
        lines = raw[start:].splitlines()
        size = int(lines[1].split()[1])
        self.assertEqual(lines[2], b"0000000000 65535 f ")
        for number in range(1, size):
            entry = lines[2 + number]
            self.assertRegex(entry, rb"^[0-9]{10} 00000 n $")
            position = int(entry[:10])
            self.assertTrue(raw[position:].startswith(f"{number} 0 obj\n".encode()))
        self.assertEqual(raw.count(b"\nendobj\n"), size - 1)
        self.assertEqual(raw.count(b"/MediaBox [0 0 792 612]"), len(_written_streams(raw)))
        for name in (b"Helvetica", b"Helvetica-Bold", b"Courier"):
            self.assertEqual(raw.count(b"/BaseFont /" + name + b" /Encoding /WinAnsiEncoding"), 1)
        for forbidden in (b"/Filter", b"/CreationDate", b"/ModDate", b"/ID", b"/Metadata"):
            self.assertNotIn(forbidden, raw)

    def test_percent_and_currency_display(self):
        self.assertEqual([pdf._money(n) for n in (0, -5, -1101, 120045, 900719925474099)],
                         ["0.00", "-0.05", "-11.01", "1200.45", "9007199254740.99"])
        self.assertEqual([pdf._percent(n) for n in (None, 0, -3, 4999)], ["N/A", "0.00%", "-0.03%", "49.99%"])

    def test_escape_literal_ascii_and_unicode(self):
        s = report()
        s["title"] = r"Board \u2603 (A)" + " – 💶"
        s["by_account"][0]["label"] = r"North\(Q1)" + " café"
        raw = pdf.render_pdf(s)
        self.assertIn(rb"(Title: Board \\\\u2603 \(A\) \\u2013 \\U0001F4B6) Tj", raw)
        self.assertIn(rb"(Label: North\\\\\(Q1\) caf\\u00E9) Tj", raw)
        self.assertEqual(pdf.verify_pdf_bytes(raw), s)

    def test_unsafe_labels(self):
        for field, value in (("title", "\u0001"), ("title", "  =Q1"), ("label", "+1"), ("label", "quarter\u007f1")):
            s = report()
            if field == "title":
                s["title"] = value
            else:
                s["by_account"][0]["label"] = value
            with self.subTest(field=field, value=value), self.assertRaises(pdf.PdfError):
                pdf.render_pdf(s)

    def test_wrapped_escape_stays_legible(self):
        pieces = pdf._wrapped("Label", "💶" * 28, 132)
        self.assertEqual(pieces, ["Label: " + r"\U0001F4B6" * 13,
                                  "Label (continued): " + r"\U0001F4B6" * 13,
                                  "Label (continued): " + r"\U0001F4B6" * 2])

    def test_fixed_vector_chart(self):
        s = report()
        for line, delta, direction in zip(s["headline"]["lines"], (1000, -200, 1, 0, -1, 500, -500),
                                          ("favorable", "favorable", "favorable", "unchanged", "unfavorable",
                                           "unfavorable", "favorable"), strict=True):
            line["vs_budget"].update(delta_cents=delta, direction=direction)
        page = _written_streams(pdf.render_pdf(s))[0]
        for x, y, width, color in ((430, 157, 170, "0.078 0.443 0.341"), (396, 140, 34, "0.078 0.443 0.341"),
                                   (430, 123, 1, "0.078 0.443 0.341"), (430, 106, 1, "0.345 0.392 0.439"),
                                   (429, 89, 1, "0.702 0.322 0.047"), (430, 72, 85, "0.702 0.322 0.047"),
                                   (345, 55, 85, "0.078 0.443 0.341")):
            self.assertIn(f"{color} rg\n{x} {y} {width} 7 re f\n".encode(), page)

    def test_empty_alerts_and_negative_denominators(self):
        current = row(CURRENT, "product", "retail", "south", -101)
        s = finance.reconcile(policy(variance_alert_cents=10**15, variance_alert_bps=100_000), [current], [current])
        self.assertEqual(s["material_variances"], [])
        raw = pdf.render_pdf(s)
        self.assertIn(b"(NONE) Tj", _written_streams(raw)[-1])
        self.assertIn(b"(N/A) Tj", raw)
        self.assertIn(b"(-1.01) Tj", raw)
        self.assertEqual(pdf.verify_pdf_bytes(raw), s)

    def test_format_version(self):
        self.assertIn(b"(Format version: 1) Tj", pdf.render_pdf(report()))
        for invalid in (True, "1", 2):
            s = report()
            s["format_version"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(pdf.PdfError):
                pdf.render_pdf(s)

    def test_full_size_report(self):
        # Use the maximum policy dimensions, IDs, title and label sizes together.
        segments = [f"s{i:02}".ljust(64, "s") for i in range(16)]
        regions = [f"r{i:02}".ljust(64, "r") for i in range(16)]
        accounts = {f"a{i:03}".ljust(64, "x"): SimpleNamespace(label="💶" * 64, category=finance.CATEGORIES[i % 4])
                    for i in range(128)}
        spec = policy(segments=segments, regions=regions, accounts=accounts, title="💶" * 96,
                      variance_alert_cents=1, variance_alert_bps=1)
        ledger, budget = [], []
        for i, code in enumerate(accounts):
            dims = (code, segments[i // 8], regions[(i // 4) % 16])
            actual = (30_000 + i, -500, 700 + i, 1000 + i)[i % 4]
            ledger.extend((row(CURRENT, *dims, actual), row(PRIOR, *dims, -500)))
            budget.append(row(CURRENT, *dims, 100))
        s = finance.reconcile(spec, ledger, budget)
        self.assertEqual(len(s["material_variances"]), 359)
        raw = pdf.render_pdf(s)
        streams = _written_streams(raw)
        self.assertGreater(len(streams), 4)
        for i, stream in enumerate(streams, 1):
            self.assertIn(f"(Page {i} of {len(streams)}) Tj".encode(), stream)
            for text in re.finditer(rb"BT /F3 (\d+) Tf 1 0 0 1 (\d+) (\d+) Tm \((.*)\) Tj ET", stream):
                size, x, y = map(int, text.groups()[:3])
                width = len(re.sub(rb"\\([()\\])", rb"\1", text[4])) * size * 3
                self.assertLessEqual(x * 5 + width, 792 * 5)
                self.assertGreaterEqual(y - size, 0)
                self.assertLessEqual(y + size, 612)
        for section in ("Segment Variance", "Region Variance", "Account Detail", "Material Variances"):
            self.assertGreater(raw.count(f"({section}) Tj".encode()), 1)
        for heading, expected in (("Segment", segments), ("Region", regions), ("Account", list(accounts))):
            declared = re.findall(rb"\(" + heading.encode() + rb": ([a-z0-9]+)\) Tj", raw)
            self.assertEqual([value.decode("ascii") for value in declared], expected)
        self.assertEqual(pdf.verify_pdf_bytes(raw), s)


_WRITER_CASE = "tests.test_pdf_pack.PdfWriterTests.test_"
WRITER_MUTATIONS = [("pdf_pack", _WRITER_CASE + test, before, after) for test, before, after in (
    ("document_offsets_and_determinism", 'offsets.append(len(raw))', 'offsets.append(len(raw) + 1)'),
    ("document_offsets_and_determinism", 'f"{offset:010d} 00000 n ', 'f"{offset:09d} 00000 n '),
    ("percent_and_currency_display", 'divmod(abs(cents), 100)', 'divmod(abs(cents), 10)'),
    ("percent_and_currency_display", '("-" if cents < 0 else "")', '("" if cents < 0 else "")'),
    ("percent_and_currency_display", '"N/A" if bps is None', '"0.00%" if bps is None'),
    ("unsafe_labels", 'or not display_characters(value) or formula_prefix(value)', 'or formula_prefix(value)'),
    ("unsafe_labels", 'or not display_characters(value) or formula_prefix(value)', 'or not display_characters(value)'),
    ("fixed_vector_chart", 'x = 430 - width if delta < 0 else 430', 'x = 430 - width if delta > 0 else 430'),
    ("fixed_vector_chart", 'y = 157 - 17 * index', 'y = 157 - 16 * index'),
    ("empty_alerts_and_negative_denominators", 'range(0, max(1, len(alerts)), 32)', 'range(0, len(alerts), 32)'),
    ("format_version", 'type(summary["format_version"]) is not int or summary["format_version"] != 1',
     'summary["format_version"] != 1'),
    ("full_size_report", "range(0, len(groups), 2)", "range(0, len(groups), 3)"),
    ("full_size_report", 'f"Page {number} of {count}"', 'f"Page {number} of {number}"'),
)]


MUTATIONS = [*READER_MUTATIONS, *WRITER_MUTATIONS]
