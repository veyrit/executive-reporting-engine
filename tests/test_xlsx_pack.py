"""Exercise the published workbook as an independent OOXML data source."""
import ast
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import stat
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from exec_report import reconcile as engine
from exec_report import xlsx_pack as pack
from tests.test_reconcile import CURRENT, PRIOR, inputs, policy, report, row


SPREADSHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
SHEET = "xl/worksheets/sheet1.xml"


def replace_part(raw, name, transform, *, compression=None):
    """Rewrite one part while retaining the other parts and directory metadata."""
    with ZipFile(BytesIO(raw)) as source, BytesIO() as result:
        with ZipFile(result, "w") as target:
            for entry in source.infolist():
                data = source.read(entry)
                if entry.filename == name:
                    data = transform(data)
                    if data is None:
                        continue
                    if compression is not None:
                        entry.compress_type = compression
                target.writestr(entry, data)
        return result.getvalue()


def edit_xml(raw, name, edit):
    def transform(data):
        root = ET.fromstring(data)
        edit(root)
        return ET.tostring(root, encoding="utf-8")
    return replace_part(raw, name, transform)


def edit_cell(raw, address, edit, sheet=SHEET):
    def change(root):
        cell = root.find(f".//{SPREADSHEET}c[@r='{address}']")
        if cell is None:
            raise AssertionError(f"fixture lacks {address}")
        edit(cell)
    return edit_xml(raw, sheet, change)


def cell_value(cell, value):
    child = cell.find(f".//{SPREADSHEET}t")
    if child is None:
        child = cell.find(SPREADSHEET + "v")
    child.text = value


class ReadBackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = report()
        cls.raw = pack.render_xlsx(cls.summary)

    def reject(self, raw, diagnostic=None):
        if diagnostic:
            with self.assertRaisesRegex(pack.XlsxError, diagnostic):
                pack.verify_xlsx_bytes(raw)
        else:
            with self.assertRaises(pack.XlsxError):
                pack.verify_xlsx_bytes(raw)

    def test_zero_float_ast_all_runtime_files(self):
        modules = sorted(Path(pack.__file__).parent.glob("*.py"))
        self.assertIn("xlsx_pack.py", [p.name for p in modules])
        for module in modules:
            tree = ast.parse(module.read_bytes())
            for node in ast.walk(tree):
                implicit = isinstance(node, ast.Constant) and isinstance(node.value, float)
                call = isinstance(node, ast.Call) and (
                    isinstance(node.func, ast.Name) and node.func.id == "float"
                    or isinstance(node.func, ast.Attribute) and node.func.attr == "float")
                self.assertFalse(implicit or call, f"{module.name}:{getattr(node, 'lineno', 0)}")

    def test_reconstruct_all_slices(self):
        self.assertTrue(self.summary["material_variances"])
        self.assertEqual(pack.verify_xlsx_bytes(self.raw), self.summary)
        self.assertEqual(pack.verify_xlsx_bytes(self.raw, deepcopy(self.summary)), self.summary)

    def test_empty_material_table(self):
        summary = engine.reconcile(policy(variance_alert_cents=10**15, variance_alert_bps=100_000), *inputs())
        self.assertEqual(summary["material_variances"], [])
        raw = pack.render_xlsx(summary)
        with ZipFile(BytesIO(raw)) as archive:
            last = ET.fromstring(archive.read(SHEET)).findall(f".//{SPREADSHEET}row")[-1]
            self.assertEqual([t.text for t in last.iter(SPREADSHEET + "t")],
                             ["scope", "code", "vs_budget_delta", "vs_budget_pct", "vs_budget_direction"])
        self.assertEqual(pack.verify_xlsx_bytes(raw), summary)

    def test_signed_rounding_and_nonpositive_baseline(self):
        def sale(period, value):
            return row(period, "product", "retail", "north", value)

        for current, prior, budget, expected in ((33, 32, 32, 312), (35, 32, 32, 938),
                                                  (31, 32, 32, -312), (-11, -12, 0, None)):
            with self.subTest(current=current):
                summary = engine.reconcile(policy(), [sale(CURRENT, current), sale(PRIOR, prior)],
                                           [sale(CURRENT, budget)])
                self.assertEqual(summary["headline"]["lines"][0]["vs_prior"]["delta_bps"], expected)
                if current < 0:
                    for col in engine.COLUMNS:
                        self.assertIsNone(summary["headline"]["margins"][col]["gross_margin_bps"])
                self.assertEqual(pack.verify_xlsx_bytes(pack.render_xlsx(summary)), summary)

    def test_expected_summary_mismatch(self):
        expected = deepcopy(self.summary)
        expected["title"] += "!"
        with self.assertRaisesRegex(pack.XlsxError, "EXPECTED_SUMMARY"):
            pack.verify_xlsx_bytes(self.raw, expected)

    def test_round_trip_xml_escaping(self):
        summary = deepcopy(self.summary)
        summary["title"] = 'Deals < €50 & "new" 水'
        self.assertEqual(pack.verify_xlsx_bytes(pack.render_xlsx(summary)), summary)

    def test_spreadsheetml_literal_and_unsafe_escapes(self):
        summary = deepcopy(self.summary)
        summary["title"] = "_x003D_ and _x005F_x000D_"
        self.assertEqual(pack.verify_xlsx_bytes(pack.render_xlsx(summary)), summary)
        for value in ("_x003D_1", "_x000D_title"):
            self.reject(edit_cell(self.raw, "B2", lambda c: cell_value(c, value)), "UNSAFE_TEXT")

    def test_non_zip_and_truncation(self):
        for data in (b"bad", self.raw[:-20]):
            self.reject(data)

    def test_archive_size(self):
        self.reject(self.raw.ljust(16_777_217, b" "), "ARCHIVE_SIZE")

    def test_archive_comment(self):
        buf = BytesIO(self.raw)
        with ZipFile(buf, "a") as z:
            z.comment = b"unexpected"
        self.reject(buf.getvalue(), "ARCHIVE_COMMENT")

    def test_inventory(self):
        self.reject(replace_part(self.raw, SHEET, lambda _: None))
        buf = BytesIO(self.raw)
        with ZipFile(buf, "a") as z:
            z.writestr("additional.xml", b"<xml/>")
        self.reject(buf.getvalue())

    def test_duplicate_member(self):
        buf = BytesIO(self.raw)
        with ZipFile(buf, "a") as z:
            with self.assertWarns(UserWarning):
                z.writestr(SHEET, z.read(SHEET))
        self.reject(buf.getvalue())

    def test_unsafe_path(self):
        for name in ("../a", "/file", "a//b", "a/./b", "a\\b"):
            buf = BytesIO(self.raw)
            with ZipFile(buf, "a") as z:
                z.writestr(name, b"<xml/>")
            with self.subTest(name=name):
                self.reject(buf.getvalue())

    def test_symlink(self):
        buf = BytesIO(self.raw)
        with ZipFile(buf, "a") as z:
            z.getinfo(SHEET).external_attr = (stat.S_IFLNK | 0o777) << 16
            z.comment = b""  # Flush the updated central directory.
        self.reject(buf.getvalue())

    def test_encryption_flags(self):
        for bit in (1, 64):
            buf = bytearray(self.raw)
            for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
                buf[buf.index(signature) + offset] |= bit
            with self.subTest(bit=bit):
                self.reject(bytes(buf), "ENCRYPTED_MEMBER")

    def test_streamed_member_limit(self):
        # Valid, compressible XML whitespace crosses the cap without enlarging the archive.
        data = replace_part(self.raw, SHEET, lambda xml: xml.ljust(4_194_305, b" "), compression=ZIP_DEFLATED)
        self.reject(data, "MEMBER_SIZE")

    def test_streamed_total_limit(self):
        with ZipFile(BytesIO(self.raw)) as archive:
            total = sum(entry.file_size for entry in archive.infolist())
        with patch.object(pack, "_TOTAL_LIMIT", total - 1):
            self.reject(self.raw, "TOTAL_SIZE")

    def test_forbidden_xml_tokens(self):
        for token in (b"<!DOCTYPE", b"<!ENTITY", b"<?xml-stylesheet", b"\x00"):
            with self.subTest(token=token):
                self.reject(replace_part(self.raw, SHEET, lambda data: data + b"<!--" + token + b"-->"),
                            "XML_FORBIDDEN")

    def test_conflicting_xml_encoding(self):
        data = replace_part(self.raw, SHEET, lambda xml: xml.replace(b"encoding='utf-8'", b"encoding='iso-8859-1'"))
        self.reject(data, "XML_ENCODING")

    def test_xml_depth(self):
        def deep(root):
            node = root
            for _ in range(32):
                node = ET.SubElement(node, "nested")
        self.reject(edit_xml(self.raw, SHEET, deep), "XML_DEPTH")

    def test_understated_member_size(self):
        # The archive still contains the original complete content and CRC.
        # Understate only its declared length in both ZIP headers.
        data = bytearray(self.raw)
        with ZipFile(BytesIO(data)) as archive:
            first = archive.infolist()[0]
            local_size = first.header_offset + 22
            directory_size = archive.start_dir + 24
        for offset in (local_size, directory_size):
            data[offset:offset + 4] = (first.file_size - 1).to_bytes(4, "little")
        self.reject(bytes(data), "MEMBER_SIZE")

    def test_unsupported_compression(self):
        # Set the first member's method to BZIP2 in the local and central headers.
        data = bytearray(self.raw)
        with ZipFile(BytesIO(data)) as archive:
            offsets = (archive.infolist()[0].header_offset + 8, archive.start_dir + 10)
        for offset in offsets:
            data[offset:offset + 2] = (12).to_bytes(2, "little")
        self.reject(bytes(data), "ARCHIVE_COMPRESSION")

    def test_column_visibility_and_range(self):
        def change_column(attribute, value):
            def edit(root):
                root.find(f".//{SPREADSHEET}col").set(attribute, value)
            return edit
        for attr, value in (("width", "0"), ("width", "256"), ("max", "2"),
                            ("min", "0"), ("hidden", "1"), ("customWidth", "0")):
            with self.subTest(attribute=attr, value=value):
                self.reject(edit_xml(self.raw, SHEET, change_column(attr, value)), "WORKSHEET")

    def test_content_types(self):
        name = "[Content_Types].xml"
        self.reject(replace_part(self.raw, name, lambda b: b.replace(b"sheet4.xml", b"sheet3.xml")))

    def test_package_relationships(self):
        self.reject(replace_part(self.raw, "_rels/.rels", lambda b: b.replace(b"workbook.xml", b"unknown.xml")))

    def test_external_relationships(self):
        def external(root):
            root.find(PACKAGE_REL + "Relationship").set("TargetMode", "External")
        for name in ("_rels/.rels", "xl/_rels/workbook.xml.rels"):
            self.reject(edit_xml(self.raw, name, external))

    def test_sheet_target(self):
        name = "xl/_rels/workbook.xml.rels"
        self.reject(replace_part(self.raw, name, lambda b: b.replace(b"sheet1.xml", b"sheet4.xml")))

    def test_sheet_names_and_order(self):
        name = "xl/workbook.xml"
        self.reject(replace_part(self.raw, name, lambda b: b.replace(b"Account Detail", b"Segment Variance")))
        def reverse(root):
            sheets = root.find(SPREADSHEET + "sheets")
            sheets[:] = sheets[::-1]
        self.reject(edit_xml(self.raw, name, reverse))

    def test_formula(self):
        def inject(cell):
            ET.SubElement(cell, SPREADSHEET + "f").text = "SUM(D2:D5)"
        self.reject(edit_cell(self.raw, "D9", inject), "FORMULA_CELL_FORBIDDEN")

    def test_inline_formula_prefix(self):
        for text in ("=CMD()", " +1", "-", "  @abc"):
            self.reject(edit_cell(self.raw, "B2", lambda c: cell_value(c, text)), "UNSAFE_TEXT")

    def test_inline_control_and_length(self):
        for text in ("Report\x0b", "Report\x7f", "x" * 257):
            self.reject(edit_cell(self.raw, "B2", lambda c: cell_value(c, text)))

    def test_unsupported_types(self):
        for kind in ("s", "str", "e", "b"):
            self.reject(edit_cell(self.raw, "D9", lambda c: c.set("t", kind)), "CELL_TYPE")

    def test_numeric_type_explicit(self):
        data = edit_cell(self.raw, "D9", lambda c: c.set("t", "n"))
        self.assertEqual(pack.verify_xlsx_bytes(data), self.summary)

    def test_duplicate_or_wrong_cell_coordinate(self):
        for coordinate in ("C9", "E9", "D8", "D09", "d9", "D10000000"):
            self.reject(edit_cell(self.raw, "D9", lambda c: c.set("r", coordinate)))

    def test_row_order(self):
        def swap(root):
            rows = root.find(SPREADSHEET + "sheetData")
            rows[0], rows[1] = rows[1], rows[0]
        self.reject(edit_xml(self.raw, SHEET, swap))

    def test_numeric_grammar(self):
        for addr, values in (("D9", ("1", "01.23", "+1.23", "1.230", "1e2", "12345678901234.00",
                                     "9007199254741.00")),
                             ("G9", ("01.0000", "+0.4212", ".4212", "0.421", "10000000.0000"))):
            for value in values:
                with self.subTest(addr=addr, value=value):
                    self.reject(edit_cell(self.raw, addr, lambda c: cell_value(c, value)), "NUMERIC_CELL")

    def test_one_cent_drift(self):
        self.reject(edit_cell(self.raw, "D9", lambda c: cell_value(c, "140.01")))

    def test_cross_foot_from_account_cells(self):
        # An internally consistent extra cent in an idle account has valid deltas
        # and percentages, but cannot reconcile to the headline gross revenue.
        led, budgets = inputs()
        for period in (CURRENT, PRIOR):
            led.append(row(period, "future", "retail", "south", 1))
        budgets.append(row(CURRENT, "future", "retail", "south", 1))
        changed = pack.render_xlsx(engine.reconcile(policy(), led, budgets))
        accounts = "xl/worksheets/sheet4.xml"
        with ZipFile(BytesIO(changed)) as z:
            data = z.read(accounts)
        self.reject(replace_part(self.raw, accounts, lambda _: data), "CROSS_FOOT_MISMATCH")

    def test_variance_bps_drift(self):
        self.reject(edit_cell(self.raw, "G9", lambda c: cell_value(c, "0.2175")), "VARIANCE_MISMATCH")

    def test_direction_drift(self):
        self.reject(edit_cell(self.raw, "L9", lambda c: cell_value(c, "unfavorable")), "VARIANCE_MISMATCH")

    def test_margin_drift(self):
        self.reject(edit_cell(self.raw, "B17", lambda c: cell_value(c, "0.9999")), "MARGIN_MISMATCH")

    def test_alert_flag_drift(self):
        self.reject(edit_cell(self.raw, "M9", lambda c: cell_value(c, "NO")), "MATERIAL_VARIANCES")

    def test_alert_list_drift(self):
        self.reject(edit_cell(self.raw, "C20", lambda c: cell_value(c, "1.20")), "MATERIAL_VARIANCES")


class WorkbookWriterTests(unittest.TestCase):
    def sheet_xml(self, summary, name=SHEET):
        with ZipFile(BytesIO(pack.render_xlsx(summary))) as archive:
            return ET.fromstring(archive.read(name))

    def test_archive_metadata(self):
        summary = report()
        first = pack.render_xlsx(summary)
        self.assertEqual(first, pack.render_xlsx(deepcopy(summary)))
        with ZipFile(BytesIO(first)) as archive:
            self.assertEqual(archive.namelist(), ["[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                             "xl/_rels/workbook.xml.rels", "xl/styles.xml",
                             *(f"xl/worksheets/sheet{i}.xml" for i in range(1, 5))])
            self.assertEqual(archive.comment, b"")
            for info in archive.infolist():
                self.assertEqual(info.compress_type, 0)
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(info.create_system, 3)
                self.assertEqual(info.external_attr, 0o100644 << 16)
                self.assertEqual((info.extra, info.comment), (b"", b""))

    def test_numeric_serialization(self):
        summary = report()
        line = summary["headline"]["lines"][0]
        line.update(current_actual_cents=155500, prior_actual_cents=-4503, current_budget_cents=0)
        line["vs_prior"].update(delta_cents=1, delta_bps=-305)
        line["vs_budget"].update(delta_cents=-1, delta_bps=4212)
        summary["headline"]["margins"]["current_actual"]["gross_margin_bps"] = 0
        sheet = self.sheet_xml(summary)
        for address, style, value in (
                ("D9", "3", "1555.00"), ("E9", "3", "-45.03"), ("F9", "3", "0.01"),
                ("G9", "5", "-0.0305"), ("I9", "3", "0.00"), ("J9", "3", "-0.01"),
                ("K9", "5", "0.4212"), ("B17", "4", "0.0000")):
            cell = sheet.find(f".//{SPREADSHEET}c[@r='{address}']")
            self.assertIn(cell.get("t"), (None, "n"))
            self.assertEqual((cell.get("s"), cell.findtext(SPREADSHEET + "v")), (style, value), address)

    def test_missing_ratio(self):
        summary = report()
        summary["headline"]["lines"][0]["vs_prior"]["delta_bps"] = None
        summary["headline"]["margins"]["prior_actual"]["operating_margin_bps"] = None
        sheet = self.sheet_xml(summary)
        for address, style in (("G9", "5"), ("C18", "4")):
            cell = sheet.find(f".//{SPREADSHEET}c[@r='{address}']")
            self.assertEqual((cell.get("s"), cell.get("t")), (style, "inlineStr"))
            self.assertEqual(cell.findtext(f"{SPREADSHEET}is/{SPREADSHEET}t"), "N/A")
            self.assertIsNone(cell.find(SPREADSHEET + "v"))

    def test_numeric_range(self):
        summary = report()
        line = summary["headline"]["lines"][0]
        for cents in (-900_719_925_474_099, 900_719_925_474_099):
            line["current_actual_cents"] = cents
            value = self.sheet_xml(summary).findtext(f".//{SPREADSHEET}c[@r='D9']/{SPREADSHEET}v")
            self.assertEqual(value, ("-" if cents < 0 else "") + "9007199254740.99")
        for cents in (-900_719_925_474_100, 900_719_925_474_100, True, "1"):
            line["current_actual_cents"] = cents
            with self.subTest(cents=cents), self.assertRaises(pack.XlsxError):
                pack.render_xlsx(summary)

    def test_percentage_range(self):
        summary = report()
        variance = summary["headline"]["lines"][0]["vs_budget"]
        variance["delta_bps"] = -99_999_999_999
        value = self.sheet_xml(summary).findtext(f".//{SPREADSHEET}c[@r='K9']/{SPREADSHEET}v")
        self.assertEqual(value, "-9999999.9999")
        for overflow in (-100_000_000_000, 100_000_000_000):
            variance["delta_bps"] = overflow
            with self.subTest(overflow=overflow), self.assertRaises(pack.XlsxError):
                pack.render_xlsx(summary)

    def test_text_limits(self):
        summary = report()
        for bad in ("\x00", "x" * 257, "=CMD()", "   @f", " -5", "+5"):
            summary["title"] = bad
            with self.subTest(value=bad), self.assertRaises(pack.XlsxError):
                pack.render_xlsx(summary)
        for valid in ("x" * 256, " R&D <今年> "):
            summary["title"] = valid
            cell = self.sheet_xml(summary).find(f".//{SPREADSHEET}c[@r='B2']")
            text = cell.find(f"{SPREADSHEET}is/{SPREADSHEET}t")
            self.assertEqual(text.text, valid)
            self.assertEqual(text.get("{http://www.w3.org/XML/1998/namespace}space"), "preserve")

    def test_literal_ooxml_escapes(self):
        summary = report()
        for literal, encoded in (("_x003D_", "_x005F_x003D_"),
                                 ("_x005F_x0000_", "_x005F_x005F_x005F_x0000_")):
            summary["title"] = literal
            sheet = self.sheet_xml(summary)
            node = sheet.find(f".//{SPREADSHEET}c[@r='B2']/{SPREADSHEET}is/{SPREADSHEET}t")
            self.assertEqual(node.text, encoded)

    def test_worksheet_element_and_styles(self):
        with ZipFile(BytesIO(pack.render_xlsx(report()))) as archive:
            styles = ET.fromstring(archive.read("xl/styles.xml"))
            formats = {elem.get("numFmtId"): elem.get("formatCode") for elem in styles.iter(SPREADSHEET + "numFmt")}
            self.assertEqual(formats, {"164": '#,##0.00;(#,##0.00);"0.00"', "165": "0.00%",
                                       "166": "+0.00%;-0.00%;0.00%"})
            xfs = styles.find(SPREADSHEET + "cellXfs")
            self.assertEqual([xf.get("numFmtId") for xf in xfs][3:6], ["164", "165", "166"])
            self.assertGreater(int(xfs[1].get("fillId")), 0)
            self.assertGreater(int(xfs[1].get("fontId")), 0)
            self.assertGreater(int(xfs[1].get("borderId")), 0)
            self.assertTrue(any(x.get("style") == "thin" for x in styles.iter()))
            for i, count in enumerate((13, 14, 14, 14), start=1):
                sheet = ET.fromstring(archive.read(f"xl/worksheets/sheet{i}.xml"))
                self.assertEqual(sheet.tag, SPREADSHEET + "worksheet")
                if i == 1:
                    self.assertEqual(sheet.findtext(f".//{SPREADSHEET}c[@r='B12']/{SPREADSHEET}is/{SPREADSHEET}t"),
                                     "Cost of Goods Sold")
                self.assertIsNone(sheet.find(f".//{SPREADSHEET}f"))
                cols = sheet.find(SPREADSHEET + "cols")
                self.assertEqual(len(cols), count)
                for n, col in enumerate(cols, start=1):
                    self.assertEqual((col.get("min"), col.get("max"), col.get("customWidth")), (str(n), str(n), "1"))
                    self.assertGreater(int(col.get("width")), 0)
                self.assertTrue(all(cell.get("t") in (None, "n", "inlineStr") for cell in sheet.iter(SPREADSHEET + "c")))


_WRITER_TEST = "tests.test_xlsx_pack.WorkbookWriterTests.test_"
WRITER_MUTATIONS = [("xlsx_pack", _WRITER_TEST + name, old, new) for name, old, new in (
    ("archive_metadata", "info.compress_type = zipfile.ZIP_STORED", "info.compress_type = zipfile.ZIP_DEFLATED"),
    ("archive_metadata", "date_time=(1980, 1, 1, 0, 0, 0)", "date_time=(1981, 1, 1, 0, 0, 0)"),
    ("archive_metadata", "info.create_system = 3", "info.create_system = 0"),
    ("archive_metadata", "info.external_attr = 0o100644 << 16", "info.external_attr = 0o100664 << 16"),
    ("numeric_serialization", 'sign = "-" if value < 0 else ""', 'sign = ""'),
    ("numeric_serialization", "magnitude // 100}", "magnitude // 10}"),
    ("numeric_serialization", "magnitude % 100:02d", "magnitude % 100:d"),
    ("numeric_serialization", "magnitude // 10_000}", "magnitude // 100}"),
    ("numeric_serialization", "magnitude % 10_000:04d", "magnitude % 10_000:d"),
    ("missing_ratio", 'text = "N/A" if missing_ratio', 'text = "NA" if missing_ratio'),
    ("numeric_range", "if magnitude > CENT_LIMIT:", "if magnitude > CENT_LIMIT + 1:"),
    ("percentage_range", "if magnitude > BPS_LIMIT:", "if magnitude > BPS_LIMIT + 1:"),
    ("text_limits", "or len(text) > 256", "or len(text) > 257"),
    ("text_limits", "or not display_characters(text) or formula_prefix(text):", "or formula_prefix(text):"),
    ("text_limits", "or not display_characters(text) or formula_prefix(text):", "or not display_characters(text):"),
    ("worksheet_element_and_styles", 'width=str(width), customWidth="1"', 'width=str(width), customWidth="0"'),
)]


_READER_TEST = "tests.test_xlsx_pack.ReadBackTests.test_"
READER_MUTATIONS = [("xlsx_pack", _READER_TEST + name, old, new) for name, old, new in (
    ("archive_size", "len(raw_bytes) <= 16_777_216", "True"),
    ("archive_comment", "not archive.comment", "True"),
    ("encryption_flags", "& 0x41", "& 0x01"),
    ("encryption_flags", "& 0x41", "& 0x40"),
    ("symlink", "not stat.S_ISLNK(info.external_attr >> 16)", "True"),
    ("duplicate_member", "len(names) == len(MEMBERS) and set(names)", "set(names)"),
    ("streamed_member_limit", 'len(data) <= _MEMBER_LIMIT, "MEMBER_SIZE"', 'True, "MEMBER_SIZE"'),
    ("streamed_total_limit", 'previous + len(data) <= _TOTAL_LIMIT', 'len(data) <= _TOTAL_LIMIT'),
    ("forbidden_xml_tokens", 'b"<!DOCTYPE", b"<!ENTITY"', 'b"<!ENTITY"'),
    ("forbidden_xml_tokens", 'b"<!DOCTYPE", b"<!ENTITY"', 'b"<!DOCTYPE"'),
    ("forbidden_xml_tokens", 'b"<?xml-stylesheet", ', ''),
    ("xml_depth", 'depth <= 32', 'depth <= 33'),
    ("formula", 'node.tag.rsplit("}", 1)[-1] == "f"', 'node.tag == "f"'),
    ("inline_formula_prefix", 'and not formula_prefix(value)', ''),
    ("numeric_grammar", '[0-9]{0,6}', '[0-9]{0,7}'),
    ("numeric_grammar", 'abs(value) <= 900_719_925_474_099', 'True'),
    ("duplicate_or_wrong_cell_coordinate", 'and cell.get("r") == address', ''),
    ("cross_foot_from_account_cells", "    finance._verify_cross_foot(summary)", "    pass"),
    ("variance_bps_drift", "for field, value in computed.items()", 'for field, value in computed.items() if field != "delta_bps"'),
    ("direction_drift", "for field, value in computed.items()", 'for field, value in computed.items() if field != "direction"'),
    ("margin_drift", 'statement["margins"][column][metric] == margin', "True"),
    ("alert_flag_drift", 'summary["material_variances"] == finance._material_variances(summary)', 'True'),
    ("expected_summary_mismatch", 'summary == expected_summary', 'True'),
)]

MUTATIONS = [
    *WRITER_MUTATIONS,
    *READER_MUTATIONS,
    ("cli", "tests.test_cli.CliTests.test_xlsx_verifies_before_staging",
     "        verify_xlsx_bytes(workbook, summary)", "        pass"),
    ("publish", "tests.test_publish.PublishTests.test_xlsx_ambiguous_digest",
     "if key in digest_keys:", "if False:"),
    ("publish", "tests.test_publish.PublishTests.test_xlsx_extra_artifacts",
     '"artifacts": artifacts,', '"artifacts": {"summary.json": artifacts["summary.json"]},'),
]
