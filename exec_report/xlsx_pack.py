"""Deterministic SpreadsheetML executive pack and independent read-back checks."""

from copy import copy
import io
import re
import stat
import struct
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib

from . import reconcile as finance
from .policy import display_characters, formula_prefix


class XlsxError(ValueError):
    """An executive workbook contains unsafe, inexact or inconsistent data."""


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
SHEET_NAMES = ("Executive Summary", "Segment Variance", "Region Variance", "Account Detail")
MEMBERS = ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
           "xl/_rels/workbook.xml.rels", "xl/styles.xml",
           *(f"xl/worksheets/sheet{i}.xml" for i in range(1, 5)))
METADATA = ("report_id", "title", "currency", "period_mode", "current_period", "prior_period", "policy_sha256")
LINE_HEADER = ("code", "line_label", "polarity", "current_actual", "prior_actual", "vs_prior_delta",
               "vs_prior_pct", "vs_prior_direction", "current_budget", "vs_budget_delta",
               "vs_budget_pct", "vs_budget_direction", "material_alert")
LINE_LABELS = {code: ("Cost of Goods Sold" if code == "cogs" else code.replace("_", " ").title())
               for code in finance.LINES}
ACCOUNT_HEADER = ("account_code", "label", "category", *LINE_HEADER[2:])
MARGIN_HEADER = ("metric", "current_actual", "prior_actual", "current_budget")
ALERT_HEADER = ("scope", "code", "vs_budget_delta", "vs_budget_pct", "vs_budget_direction")
METRICS = ("gross_margin", "operating_margin")
DIM_MARGIN_COLUMNS = tuple(f"{metric}_{period}" for metric in METRICS for period in ("current", "prior", "budget"))

HEADER, TEXT, AMOUNT, MARGIN, DELTA = range(1, 6)
CENT_LIMIT = 900_719_925_474_099
BPS_LIMIT = 99_999_999_999  # Seven whole digits and four fractional digits in a ratio cell.

STYLES_XML = f'''<styleSheet xmlns="{MAIN_NS}">
<numFmts count="3">
<numFmt numFmtId="164" formatCode='#,##0.00;(#,##0.00);"0.00"'/>
<numFmt numFmtId="165" formatCode="0.00%"/>
<numFmt numFmtId="166" formatCode="+0.00%;-0.00%;0.00%"/>
</numFmts>
<fonts count="2">
<font><sz val="11"/><color rgb="FF222D39"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
</fonts>
<fills count="3">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF264563"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border><left/><right/><top/><bottom style="thin"><color rgb="FFCBD6E0"/></bottom><diagonal/></border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="6">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="left"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right"/></xf>
<xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right"/></xf>
<xf numFmtId="166" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right"/></xf>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>'''.encode("ascii")


def _xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _package_parts():
    types = ET.Element("Types", xmlns=TYPES_NS)
    ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    ET.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    workbook = ET.Element("workbook", {"xmlns": MAIN_NS, "xmlns:r": OFFICE_REL_NS})
    sheets = ET.SubElement(workbook, "sheets")
    root_rels = ET.Element("Relationships", xmlns=PKG_REL_NS)
    ET.SubElement(root_rels, "Relationship", Id="rId1", Type=OFFICE_REL_NS + "/officeDocument", Target="xl/workbook.xml")
    rels = ET.Element("Relationships", xmlns=PKG_REL_NS)
    media = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    for part, suffix in (("xl/workbook.xml", "sheet.main"), ("xl/styles.xml", "styles")):
        ET.SubElement(types, "Override", PartName="/" + part, ContentType=media + suffix + "+xml")
    for i, name in enumerate(SHEET_NAMES, start=1):
        target = f"worksheets/sheet{i}.xml"
        rid = f"rId{i}"
        ET.SubElement(types, "Override", PartName="/xl/" + target, ContentType=media + "worksheet+xml")
        ET.SubElement(sheets, "sheet", {"name": name, "sheetId": str(i), "r:id": rid})
        ET.SubElement(rels, "Relationship", Id=rid, Type=OFFICE_REL_NS + "/worksheet", Target=target)
    ET.SubElement(rels, "Relationship", Id="rId5", Type=OFFICE_REL_NS + "/styles", Target="styles.xml")
    return _xml(types), _xml(root_rels), _xml(workbook), _xml(rels), STYLES_XML


def _numeric(value, style):
    if type(value) is not int:
        raise XlsxError("expected integer financial measure")
    magnitude = abs(value)
    sign = "-" if value < 0 else ""
    if style == AMOUNT:
        if magnitude > CENT_LIMIT:
            raise XlsxError("amount exceeds exact cent range")
        return sign + f"{magnitude // 100}.{magnitude % 100:02d}"
    if magnitude > BPS_LIMIT:
        raise XlsxError("ratio exceeds workbook range")
    return sign + f"{magnitude // 10_000}.{magnitude % 10_000:04d}"


def _encode_text(text):
    """Quote each underscore that introduces an OOXML escape, including overlapping ones."""
    return re.sub(r"_(?=x[0-9A-Fa-f]{4}_)", "_x005F_", text)


class _Worksheet:
    def __init__(self):
        self.root = ET.Element("worksheet", xmlns=MAIN_NS)
        self.cols = ET.SubElement(self.root, "cols")
        self.data = ET.SubElement(self.root, "sheetData")
        self.widths = {}

    def row(self, cells):
        index = len(self.data) + 1
        row = ET.SubElement(self.data, "row", r=str(index))
        for col, (style, value) in enumerate(cells, start=1):
            address = f"{chr(64 + col)}{index}"  # All four schemas fit in A:N.
            cell = ET.SubElement(row, "c", r=address, s=str(style))
            missing_ratio = style in (MARGIN, DELTA) and value is None
            if style in (TEXT, HEADER) or missing_ratio:
                text = "N/A" if missing_ratio else value
                if type(text) is not str or len(text) > 256 or not display_characters(text) or formula_prefix(text):
                    raise XlsxError("unsafe inline string")
                cell.set("t", "inlineStr")
                ET.SubElement(ET.SubElement(cell, "is"), "t", {"xml:space": "preserve"}).text = _encode_text(text)
                width = sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text) + 5
            else:
                number = _numeric(value, style)
                ET.SubElement(cell, "v").text = number
                width = len(number) + 9  # Allow grouping separators, parentheses, percent and padding.
            self.widths[col] = max(self.widths.get(col, 0), min(255, width))

    def header(self, columns):
        self.row((HEADER, column) for column in columns)

    def finish(self):
        for col, width in self.widths.items():
            ET.SubElement(self.cols, "col", min=str(col), max=str(col), width=str(width), customWidth="1")
        return _xml(self.root)


def _measures(row):
    prior, budget = row["vs_prior"], row["vs_budget"]
    alert = budget["material_alert"]
    if type(alert) is not bool:
        raise XlsxError("expected boolean material alert")
    return ((TEXT, row["polarity"]), (AMOUNT, row["current_actual_cents"]), (AMOUNT, row["prior_actual_cents"]),
            (AMOUNT, prior["delta_cents"]), (DELTA, prior["delta_bps"]), (TEXT, prior["direction"]),
            (AMOUNT, row["current_budget_cents"]), (AMOUNT, budget["delta_cents"]), (DELTA, budget["delta_bps"]),
            (TEXT, budget["direction"]), (TEXT, "YES" if alert else "NO"))


def _lines(sheet, statement, prefix=()):
    for line in statement["lines"]:
        code = line["code"]
        sheet.row((*prefix, (TEXT, code), (TEXT, LINE_LABELS[code]), *_measures(line)))


def _margins(statement, metric):
    return [(MARGIN, statement["margins"][period][metric + "_bps"]) for period in finance.COLUMNS]


def _executive_sheet(summary):
    sheet = _Worksheet()
    for key in METADATA:
        sheet.row(((HEADER, key), (TEXT, summary[key])))
    sheet.header(LINE_HEADER)
    _lines(sheet, summary["headline"])
    sheet.header(MARGIN_HEADER)
    for metric in METRICS:
        sheet.row(((TEXT, metric), *_margins(summary["headline"], metric)))
    sheet.header(ALERT_HEADER)
    for alert in summary["material_variances"]:
        sheet.row(((TEXT, alert["scope"]), (TEXT, alert["code"]), (AMOUNT, alert["delta_cents"]),
                   (DELTA, alert["delta_bps"]), (TEXT, alert["direction"])))
    return sheet.finish()


def _dimension_sheet(dimension, statements):
    sheet = _Worksheet()
    sheet.header((dimension, *LINE_HEADER))
    for statement in statements:
        _lines(sheet, statement, ((TEXT, statement[dimension]),))
    sheet.header((dimension, *DIM_MARGIN_COLUMNS))
    for statement in statements:
        margins = [cell for metric in METRICS for cell in _margins(statement, metric)]
        sheet.row(((TEXT, statement[dimension]), *margins))
    return sheet.finish()


def _account_sheet(accounts):
    sheet = _Worksheet()
    sheet.header(ACCOUNT_HEADER)
    for row in accounts:
        sheet.row(((TEXT, row["account_code"]), (TEXT, row["label"]), (TEXT, row["category"]), *_measures(row)))
    return sheet.finish()


def render_xlsx(summary: dict) -> bytes:
    """Render summary in policy order, with exact decimal text for every numeric cell."""
    if summary["format_version"] != 1:
        raise XlsxError("unsupported summary version")
    parts = (*_package_parts(), _executive_sheet(summary), _dimension_sheet("segment", summary["by_segment"]),
             _dimension_sheet("region", summary["by_region"]), _account_sheet(summary["by_account"]))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in zip(MEMBERS, parts, strict=True):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)
    return out.getvalue()


_MEMBER_LIMIT = 4_194_304
_TOTAL_LIMIT = 16_777_216
_XML_ENCODING = re.compile(br"""^(?:\xef\xbb\xbf)?<\?xml\s+[^?]*?\bencoding\s*=\s*['"]([^'"]+)['"]""")
_CENT_TEXT = re.compile(r"-?(0|[1-9][0-9]{0,12})\.[0-9]{2}")
_RATIO_TEXT = re.compile(r"-?(0|[1-9][0-9]{0,6})\.[0-9]{4}")
_MAIN = "{" + MAIN_NS + "}"


def _require(condition, error):
    if not condition:
        raise XlsxError(error)


def _bounded_member(archive, info, previous):
    data = bytearray()
    # ZipExtFile clips output to file_size. Read up to one byte beyond our
    # limit even when the directory understates the uncompressed length.
    bounded = copy(info)
    bounded.file_size = _MEMBER_LIMIT + 1
    with archive.open(bounded) as stream:
        while chunk := stream.read(65_536):
            data.extend(chunk)
            _require(len(data) <= _MEMBER_LIMIT, "MEMBER_SIZE")
            _require(previous + len(data) <= _TOTAL_LIMIT, "TOTAL_SIZE")
    _require(len(data) == info.file_size, "MEMBER_SIZE")
    return bytes(data)


def _parse_xml(data):
    forbidden = (b"<!DOCTYPE", b"<!ENTITY", b"<?xml-stylesheet", b"\x00")
    _require(not any(marker in data for marker in forbidden), "XML_FORBIDDEN")
    # An encoding override alone would let the verifier and a spreadsheet
    # application interpret the very same inline string differently.
    declared = _XML_ENCODING.match(data)
    _require(declared is None or declared[1].lower() == b"utf-8", "XML_ENCODING")
    depth = 0
    parser = ET.iterparse(io.BytesIO(data), events=("start", "end"), parser=ET.XMLParser(encoding="utf-8"))
    for event, _ in parser:
        if event == "start":
            depth += 1
            _require(depth <= 32, "XML_DEPTH")
        else:
            depth -= 1
    return parser.root


def _read_archive(raw_bytes):
    _require(isinstance(raw_bytes, bytes) and len(raw_bytes) <= 16_777_216, "ARCHIVE_SIZE")
    parts = {}
    total = 0
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
        _require(not archive.comment, "ARCHIVE_COMMENT")
        entries = archive.infolist()
        for info in entries:
            _require(not info.comment, "ARCHIVE_COMMENT")
            _require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "ARCHIVE_COMPRESSION")
            name = info.orig_filename
            _require(not ({"", ".", ".."} & set(name.split("/"))) and "\\" not in name
                     and "\x00" not in name, "UNSAFE_MEMBER")
            _require(not stat.S_ISLNK(info.external_attr >> 16), "UNSAFE_MEMBER: symlink")
            flags_offset = info.header_offset + 6
            local_flags = int.from_bytes(raw_bytes[flags_offset:flags_offset + 2], "little")
            _require(not ((info.flag_bits | local_flags) & 0x41), "ENCRYPTED_MEMBER")
        names = [info.filename for info in entries]
        _require(len(names) == len(MEMBERS) and set(names) == set(MEMBERS), "INVENTORY")
        for info in entries:
            data = _bounded_member(archive, info, total)
            total += len(data)
            parts[info.filename] = _parse_xml(data)
    return parts


def _xml_shape(node):
    """Match package declarations by expanded XML names, independently of prefixes."""
    return (node.tag, tuple(sorted(node.attrib.items())), (node.text or "").strip(),
            tuple(_xml_shape(child) for child in node))


def _check_declarations(root, namespace, root_name, expected):
    _require(root.tag == f"{{{namespace}}}{root_name}" and not root.attrib, "PACKAGE_MAPPING")
    observed = []
    for entry in root:
        _require(not len(entry) and entry.get("TargetMode") != "External", "PACKAGE_MAPPING")
        observed.append((entry.tag, tuple(sorted(entry.attrib.items()))))
    required = [(f"{{{namespace}}}{name}", tuple(sorted(values.items())))
                for name, values in expected]
    _require(sorted(observed) == sorted(required), "PACKAGE_MAPPING")


def _check_package(parts):
    media = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    content_types = [
        ("Default", {"Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml"}),
        ("Default", {"Extension": "xml", "ContentType": "application/xml"}),
        ("Override", {"PartName": "/xl/workbook.xml", "ContentType": media + "sheet.main+xml"}),
        ("Override", {"PartName": "/xl/styles.xml", "ContentType": media + "styles+xml"}),
    ]
    workbook_rels = []
    for i in range(1, 5):
        target = f"worksheets/sheet{i}.xml"
        content_types.append(("Override", {"PartName": "/xl/" + target, "ContentType": media + "worksheet+xml"}))
        workbook_rels.append(("Relationship", {"Id": f"rId{i}", "Target": target,
                                                "Type": OFFICE_REL_NS + "/worksheet"}))
    workbook_rels.append(("Relationship", {"Id": "rId5", "Type": OFFICE_REL_NS + "/styles",
                                          "Target": "styles.xml"}))
    root_rels = [("Relationship", {"Id": "rId1", "Type": OFFICE_REL_NS + "/officeDocument",
                                  "Target": "xl/workbook.xml"})]
    _check_declarations(parts[MEMBERS[0]], TYPES_NS, "Types", content_types)
    _check_declarations(parts[MEMBERS[1]], PKG_REL_NS, "Relationships", root_rels)
    _check_declarations(parts[MEMBERS[3]], PKG_REL_NS, "Relationships", workbook_rels)
    book = parts[MEMBERS[2]]
    _require(book.tag == _MAIN + "workbook" and not book.attrib
             and [child.tag for child in book] == [_MAIN + "sheets"], "WORKBOOK_SHEETS")
    sheets = book[0]
    _require(not sheets.attrib and len(sheets) == 4, "WORKBOOK_SHEETS")
    for i, (sheet, name) in enumerate(zip(sheets, SHEET_NAMES, strict=True), 1):
        expected = {"name": name, "sheetId": str(i), f"{{{OFFICE_REL_NS}}}id": f"rId{i}"}
        _require(sheet.tag == _MAIN + "sheet" and sheet.attrib == expected and not len(sheet),
                 "WORKBOOK_SHEETS")
    _require(_xml_shape(parts[MEMBERS[4]]) == _xml_shape(ET.fromstring(STYLES_XML)), "WORKBOOK_STYLES")


def _read_cell(cell):
    style_index = cell.get("s")
    _require(style_index in ("1", "2", "3", "4", "5"), "CELL_TYPE")
    style = int(style_index)
    kind = cell.get("t", "n")
    _require(set(cell.attrib) <= {"r", "s", "t"} and len(cell) == 1, "CELL_TYPE")
    if kind == "inlineStr":
        inline = cell[0]
        _require(inline.tag == _MAIN + "is" and not inline.attrib and len(inline) == 1, "CELL_TYPE")
        label = inline[0]
        _require(label.tag == _MAIN + "t" and not len(label)
                 and set(label.attrib) <= {"{http://www.w3.org/XML/1998/namespace}space"}, "CELL_TYPE")
        stored_text = label.text or ""
        value = re.sub(r"_x([0-9A-Fa-f]{4})_", lambda match: chr(int(match[1], 16)), stored_text)
        _require(_encode_text(value) == stored_text, "UNSAFE_TEXT: noncanonical Excel escape")
        _require(len(value) <= 256 and display_characters(value) and not formula_prefix(value), "UNSAFE_TEXT")
        if style in (MARGIN, DELTA):
            _require(value == "N/A", "NUMERIC_CELL")
            return style, None
        _require(style in (HEADER, TEXT), "CELL_TYPE")
        return style, value
    _require(kind == "n" and style in (AMOUNT, MARGIN, DELTA), "CELL_TYPE")
    node = cell[0]
    _require(node.tag == _MAIN + "v" and not node.attrib and not len(node), "NUMERIC_CELL")
    text = node.text or ""
    pattern = _CENT_TEXT if style == AMOUNT else _RATIO_TEXT
    _require(pattern.fullmatch(text), "NUMERIC_CELL")
    value = int(text.replace(".", ""))
    _require(value != 0 or not text.startswith("-"), "NUMERIC_CELL: negative zero")
    if style == AMOUNT:
        _require(abs(value) <= 900_719_925_474_099, "NUMERIC_CELL")
    return style, value


def _sheet_rows(root):
    _require(not any(node.tag.rsplit("}", 1)[-1] == "f" for node in root.iter()),
             "FORMULA_CELL_FORBIDDEN")
    _require(root.tag == _MAIN + "worksheet" and not root.attrib and
             [child.tag for child in root] == [_MAIN + "cols", _MAIN + "sheetData"], "WORKSHEET")
    columns, data = root
    _require(len(columns) and not columns.attrib and not data.attrib, "WORKSHEET")
    width_count = len(columns)
    _require(width_count <= 14, "WORKSHEET")
    for i, col in enumerate(columns, 1):
        _require(col.tag == _MAIN + "col" and not len(col) and
                 set(col.attrib) == {"min", "max", "width", "customWidth"}, "WORKSHEET")
        width = col.get("width")
        _require(col.get("min") == col.get("max") == str(i) and col.get("customWidth") == "1"
                 and re.fullmatch(r"[1-9][0-9]{0,2}", width) and int(width) <= 255,
                 "WORKSHEET: invalid column dimensions")
    rows = []
    for number, row in enumerate(data, 1):
        _require(row.tag == _MAIN + "row" and row.attrib == {"r": str(number)}
                 and 1 <= len(row) <= 14, "CELL_COORDINATE")
        cells = []
        for column, cell in enumerate(row):
            address = chr(ord("A") + column) + str(number)
            _require(cell.tag == _MAIN + "c" and cell.get("r") == address, "CELL_COORDINATE")
            cells.append(_read_cell(cell))
        rows.append(cells)
    _require(max((len(row) for row in rows), default=0) == width_count, "WORKSHEET: column count")
    return rows


def _values(row, styles):
    _require(tuple(cell[0] for cell in row) == styles, "ROW_LAYOUT")
    return [value for _, value in row]


def _header(row, names):
    _require(_values(row, (HEADER,) * len(names)) == list(names), "TABLE_HEADER")


def _read_measures(cells, polarity):
    actual, prior, pop_delta, pop_bps, pop_direction, budget, delta, bps, direction, alert = cells
    _require(alert in ("YES", "NO"), "MATERIAL_VARIANCES")
    return {
        "polarity": polarity,
        "current_actual_cents": actual, "prior_actual_cents": prior, "current_budget_cents": budget,
        "vs_prior": {"delta_cents": pop_delta, "delta_bps": pop_bps, "direction": pop_direction},
        "vs_budget": {"delta_cents": delta, "delta_bps": bps, "direction": direction, "material_alert": alert == "YES"},
    }


_MEASURE_STYLES = (
    AMOUNT, AMOUNT, AMOUNT, DELTA, TEXT,  # current actual, prior actual and PoP variance
    AMOUNT, AMOUNT, DELTA, TEXT, TEXT,    # budget and budget variance including alert
)


def _read_line(row):
    code, label, polarity, *measures = _values(row, (TEXT,) * 3 + _MEASURE_STYLES)
    _require(code in LINE_LABELS and label == LINE_LABELS[code], "LINE_LABEL")
    _require(polarity == ("cost" if code in finance.COSTS else "positive"), "LINE_POLARITY")
    return {"code": code, **_read_measures(measures, polarity)}


def _read_executive(rows):
    _require(len(rows) >= 19, "EXECUTIVE_LAYOUT")
    summary = {"format_version": 1}
    for index, name in enumerate(METADATA):
        key, value = _values(rows[index], (HEADER, TEXT))
        _require(key == name, "METADATA")
        summary[key] = value
    _header(rows[7], LINE_HEADER)
    lines = [_read_line(row) for row in rows[8:15]]
    _header(rows[15], MARGIN_HEADER)
    margins = {key: {} for key in finance.COLUMNS}
    for row, metric in zip(rows[16:18], ("gross_margin", "operating_margin"), strict=True):
        label, *ratios = _values(row, (TEXT, MARGIN, MARGIN, MARGIN))
        _require(label == metric, "MARGIN_LABEL")
        for key, ratio in zip(finance.COLUMNS, ratios, strict=True):
            margins[key][metric + "_bps"] = ratio
    summary["headline"] = {"lines": lines, "margins": margins}
    _header(rows[18], ALERT_HEADER)
    alerts = []
    for row in rows[19:]:
        scope, code, delta, bps, direction = _values(row, (TEXT, TEXT, AMOUNT, DELTA, TEXT))
        alerts.append({"scope": scope, "code": code, "delta_cents": delta, "delta_bps": bps,
                       "direction": direction, "material_alert": True})
    summary["material_variances"] = alerts
    return summary


def _read_dimension(rows, dimension):
    # Each policy group supplies seven P&L rows and one later margins row.
    group_count, remainder = divmod(len(rows) - 2, 8)
    _require(1 <= group_count <= 16 and remainder == 0, "DIMENSION_LAYOUT")
    _header(rows[0], (dimension, *LINE_HEADER))
    margin_header = 1 + 7 * group_count
    _header(rows[margin_header], (dimension, *DIM_MARGIN_COLUMNS))
    groups = []
    seen = set()
    for i in range(group_count):
        margin_row = rows[margin_header + 1 + i]
        name, *ratios = _values(margin_row, (TEXT,) + (MARGIN,) * 6)
        _require(name not in seen, "DIMENSION_LAYOUT")
        seen.add(name)
        start = 1 + 7 * i
        lines = []
        for row in rows[start:start + 7]:
            _require(row[0] == (TEXT, name), "DIMENSION_LAYOUT")
            lines.append(_read_line(row[1:]))
        margins = {key: {"gross_margin_bps": ratios[j], "operating_margin_bps": ratios[j + 3]}
                   for j, key in enumerate(finance.COLUMNS)}
        groups.append({dimension: name, "lines": lines, "margins": margins})
    return groups


def _read_accounts(rows):
    _require(2 <= len(rows) <= 129, "ACCOUNT_LAYOUT")
    _header(rows[0], ACCOUNT_HEADER)
    accounts = []
    codes = set()
    for row in rows[1:]:
        code, label, category, polarity, *measures = _values(row, (TEXT,) * 4 + _MEASURE_STYLES)
        _require(code not in codes and category in finance.CATEGORIES, "ACCOUNT_LAYOUT")
        codes.add(code)
        _require(polarity == ("cost" if category in finance.COSTS else "positive"), "LINE_POLARITY")
        accounts.append({"account_code": code, "label": label, "category": category,
                         **_read_measures(measures, polarity)})
    return accounts


def _check_variances(line):
    actual = line["current_actual_cents"]
    for key, baseline in (("vs_prior", "prior_actual_cents"), ("vs_budget", "current_budget_cents")):
        computed = finance._variance(actual, line[baseline], line["polarity"])
        _require(all(line[key][field] == value for field, value in computed.items()), "VARIANCE_MISMATCH")


def _check_financials(summary):
    finance._verify_cross_foot(summary)
    for statement in [summary["headline"], *summary["by_segment"], *summary["by_region"]]:
        amounts = {line["code"]: line for line in statement["lines"]}
        for line in statement["lines"]:
            _check_variances(line)
        for column in finance.COLUMNS:
            key = column + "_cents"
            for metric, code in (("gross_margin_bps", "gross_profit"), ("operating_margin_bps", "operating_income")):
                margin = finance._basis_points(amounts[code][key], amounts["net_revenue"][key])
                _require(statement["margins"][column][metric] == margin, "MARGIN_MISMATCH")
    for account in summary["by_account"]:
        _check_variances(account)
    _require(summary["material_variances"] == finance._material_variances(summary), "MATERIAL_VARIANCES")


def verify_xlsx_bytes(raw_bytes: bytes, expected_summary: dict | None = None) -> dict:
    """Reconstruct the report from bounded package parts and check all displayed measures."""
    try:
        parts = _read_archive(raw_bytes)
        _check_package(parts)
        executive, segments, regions, accounts = (_sheet_rows(parts[name]) for name in MEMBERS[5:])
        summary = _read_executive(executive)
        summary["by_segment"] = _read_dimension(segments, "segment")
        summary["by_region"] = _read_dimension(regions, "region")
        summary["by_account"] = _read_accounts(accounts)
        _check_financials(summary)
        if expected_summary is not None:
            _require(summary == expected_summary, "EXPECTED_SUMMARY")
        return summary
    except XlsxError:
        raise
    except finance.ReconciliationError as exc:
        raise XlsxError(str(exc)) from exc
    except (ET.ParseError, zipfile.BadZipFile, ValueError, OSError, RuntimeError,
            EOFError, LookupError, OverflowError, struct.error, zlib.error) as exc:
        raise XlsxError("invalid XLSX archive or XML") from exc
