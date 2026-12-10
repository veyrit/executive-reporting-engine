import csv
import hashlib
import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from exec_report import ledger
from exec_report.policy import AccountSpec, Limits, Policy


def encode(header, rows, terminator="\n"):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator=terminator)
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))) / "input"
        self.policy = Policy(
            "board", "Board review", "EUR", "monthly", "2026-12", "2026-11", True, 100, 100,
            Limits(20000, 10, 10000, 10), ("store",), ("north",),
            {"sales": AccountSpec("sales", "Sales", "gross_revenue")}, "0" * 64, 0, "0" * 64,
        )
        self.item = ["sale:1", "2026-12", "2026-12-15", "sales", "store", "north", "123.45", ""]
        self.target = ["2026-12", "sales", "store", "north", "100.33"]

    def actual(self, *rows):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, rows))
        return ledger.load_ledger(self.path, self.policy)

    def budget(self, *rows):
        self.path.write_bytes(encode(ledger.BUDGET_HEADER, rows))
        return ledger.load_budget(self.path, self.policy)

    def expect_code(self, code, func, *args):
        with self.assertRaises(ledger.LedgerError) as raised:
            func(*args)
        self.assertEqual(raised.exception.error_code, code)

    def test_exact_cents(self):
        for amount, cents in (("0.00", 0), ("0.01", 1), ("-0.01", -1), ("12.30", 1230),
                              ("9999999999999.99", 999_999_999_999_999),
                              ("-9999999999999.99", -999_999_999_999_999)):
            self.assertEqual(ledger.parse_cents(amount), cents)

    def test_quoted_memo(self):
        self.item[-1] = 'Refund, reason "returned" (€)'
        table = self.actual(self.item)
        self.assertEqual(table.rows[0].memo, self.item[-1])
        self.assertEqual(table.rows[0].amount_cents, 12345)
        raw = self.path.read_bytes()
        self.assertEqual((table.raw_sha256, table.raw_bytes), (hashlib.sha256(raw).hexdigest(), len(raw)))

    def test_conventional_line_endings(self):
        for ending in ("\r", "\n", "\r\n"):
            self.path.write_bytes(encode(ledger.LEDGER_HEADER, [self.item], ending))
            self.assertEqual(ledger.load_ledger(self.path, self.policy).rows[0].entry_id, "sale:1")

    def test_no_final_newline(self):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, [self.item]).rstrip(b"\n"))
        self.assertEqual(len(ledger.load_ledger(self.path, self.policy).rows), 1)

    def test_quote_in_unquoted_cell(self):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, [self.item])[:-1] + b'not"aquote\n')
        self.expect_code("INVALID_CSV", ledger.load_ledger, self.path, self.policy)

    def test_text_after_closing_quote(self):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, [self.item])[:-1] + b'"memo"tail\n')
        self.expect_code("INVALID_CSV", ledger.load_ledger, self.path, self.policy)

    def test_unclosed_quote_without_row_concatenation(self):
        raw = encode(ledger.LEDGER_HEADER, [self.item])
        self.path.write_bytes(raw[:-1] + b'"lost\n' + raw.split(b"\n")[1] + b'"\n')
        self.expect_code("INVALID_CSV", ledger.load_ledger, self.path, self.policy)

    def test_quoted_multiline_memo(self):
        self.item[-1] = "first\nsecond"
        self.expect_code("INVALID_CSV", self.actual, self.item)

    def test_missing_header(self):
        self.path.write_bytes(b"")
        self.expect_code("INVALID_HEADER", ledger.load_ledger, self.path, self.policy)

    def test_header_drift(self):
        self.path.write_bytes(encode(("serial", *ledger.LEDGER_HEADER[1:]), [self.item]))
        self.expect_code("INVALID_HEADER", ledger.load_ledger, self.path, self.policy)

    def test_ragged_rows(self):
        for row in (self.item[:-1], [*self.item, "extra"]):
            self.expect_code("INVALID_CSV", self.actual, row)

    def test_invalid_utf8(self):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, [self.item])[:-1] + b"\xff")
        self.expect_code("INVALID_UTF8", ledger.load_ledger, self.path, self.policy)

    def test_csv_nul_and_bom(self):
        raw = encode(ledger.LEDGER_HEADER, [self.item])
        for invalid in (b"\xef\xbb\xbf" + raw, raw + b"\x00"):
            self.path.write_bytes(invalid)
            self.expect_code("INVALID_CSV_INPUT", ledger.load_ledger, self.path, self.policy)

    def test_ledger_symlink(self):
        source = self.path.with_name("source")
        source.write_bytes(encode(ledger.LEDGER_HEADER, [self.item]))
        self.path.symlink_to(source)
        self.expect_code("INVALID_CSV_INPUT", ledger.load_ledger, self.path, self.policy)

    def test_empty_ledger(self):
        self.expect_code("EMPTY_LEDGER", self.actual)

    def test_empty_budget(self):
        parsed = self.budget()
        self.assertEqual(parsed.rows, ())
        self.assertEqual(parsed.raw_bytes, self.path.stat().st_size)

    def test_ledger_byte_limit(self):
        self.policy = replace(self.policy, limits=replace(self.policy.limits, max_ledger_bytes=20))
        self.expect_code("INVALID_CSV_INPUT", self.actual, self.item)

    def test_budget_byte_limit(self):
        self.policy = replace(self.policy, limits=replace(self.policy.limits, max_budget_bytes=10))
        self.expect_code("INVALID_CSV_INPUT", self.budget, self.target)

    def test_ledger_row_limit(self):
        self.policy = replace(self.policy, limits=replace(self.policy.limits, max_ledger_rows=1))
        other = ["more", *self.item[1:]]
        self.expect_code("ROW_LIMIT", self.actual, self.item, other)

    def test_budget_row_limit(self):
        self.policy = replace(self.policy, limits=replace(self.policy.limits, max_budget_rows=1))
        self.expect_code("ROW_LIMIT", self.budget, self.target, ["2026-11", *self.target[1:]])

    def test_duplicate_entry_across_period(self):
        prior = list(self.item)
        prior[1:3] = ["2026-11", "2026-11-01"]
        self.expect_code("DUPLICATE_ENTRY_ID", self.actual, self.item, prior)

    def test_refund_entry(self):
        self.item[6] = "-123.45"
        self.assertEqual(self.actual(self.item).rows[0].amount_cents, -12345)

    def test_current_and_prior_budget(self):
        prior = ["2026-11", *self.target[1:]]
        rows = self.budget(self.target, prior).rows
        self.assertEqual([r.period for r in rows], ["2026-12", "2026-11"])
        self.assertEqual([r.amount_cents for r in rows], [10033, 10033])

    def test_duplicate_budget_key(self):
        adjusted = [*self.target[:-1], "-0.01"]
        self.expect_code("DUPLICATE_BUDGET_KEY", self.budget, self.target, adjusted)

    def test_budget_out_of_scope(self):
        self.target[0] = "2027-01"
        self.expect_code("OUT_OF_SCOPE_PERIOD", self.budget, self.target)

    def test_budget_bad_dimensions(self):
        for index, code in ((1, "UNKNOWN_ACCOUNT"), (2, "UNKNOWN_SEGMENT"), (3, "UNKNOWN_REGION")):
            row = list(self.target)
            row[index] = "none"
            self.expect_code(code, self.budget, row)

    def test_budget_amount_precision(self):
        self.target[-1] = "1.111"
        self.expect_code("INVALID_AMOUNT", self.budget, self.target)

    def test_quarter_boundary(self):
        self.policy = replace(self.policy, period_mode="quarterly", current_period="2026-Q4",
                              prior_period="2026-Q3")
        self.item[1:3] = ["2026-Q4", "2026-09-30"]
        self.expect_code("PERIOD_DATE_MISMATCH", self.actual, self.item)
        self.item[2] = "2026-10-01"
        self.assertEqual(self.actual(self.item).rows[0].posted_date, "2026-10-01")

    def test_quarter_end_day(self):
        self.policy = replace(self.policy, period_mode="quarterly", current_period="2026-Q4", prior_period="2026-Q3")
        self.item[1:3] = ["2026-Q3", "2026-09-30"]
        self.assertEqual(self.actual(self.item).rows[0].period, "2026-Q3")

    def test_leap_day(self):
        self.policy = replace(self.policy, current_period="2024-02", prior_period="2023-02")
        self.item[1:3] = ["2024-02", "2024-02-29"]
        self.assertEqual(self.actual(self.item).rows[0].posted_date, "2024-02-29")

    def test_memo_formula_prefixes(self):
        for prefix in ("=", "+", "-", "@"):
            self.item[-1] = prefix + "x"
            self.expect_code("FORMULA_INJECTION_RISK", self.actual, self.item)

    def test_memo_formula_after_whitespace(self):
        self.item[-1] = " \u2003 =x"
        self.expect_code("FORMULA_INJECTION_RISK", self.actual, self.item)

    def test_memo_can_contain_outer_spaces(self):
        self.item[-1] = "  credit memo  "
        self.assertEqual(self.actual(self.item).rows[0].memo, self.item[-1])

    def test_exact_memo_limit(self):
        self.item[-1] = "é" * 120
        self.assertEqual(self.actual(self.item).rows[0].memo, self.item[-1])

    def test_all_quoted_columns(self):
        self.path.write_bytes(encode(ledger.LEDGER_HEADER, []) +
                              (",".join(f'"{value}"' for value in self.item)).encode())
        self.assertEqual(ledger.load_ledger(self.path, self.policy).rows[0].amount_cents, 12345)


def rejects_cell(column, value, code):
    def test(self):
        self.item[column] = value
        self.expect_code(code, self.actual, self.item)
    return test


for name, column, invalid, code in (
    ("invalid_entry_id", 0, "-starts-with-punctuation", "INVALID_ENTRY_ID"),
    ("wide_entry_id", 0, "e" * 65, "INVALID_ENTRY_ID"),
    ("scope", 1, "2025-12", "OUT_OF_SCOPE_PERIOD"),
    ("date_month", 2, "2026-11-30", "PERIOD_DATE_MISMATCH"),
    ("impossible_leap_day", 2, "2026-02-29", "INVALID_DATE"),
    ("date_missing_hyphens", 2, "20261215", "INVALID_DATE"),
    ("iso_week_date", 2, "2026-W51-1", "INVALID_DATE"),
    ("unknown_account", 3, "orders", "UNKNOWN_ACCOUNT"),
    ("unknown_segment", 4, "blank", "UNKNOWN_SEGMENT"),
    ("unknown_region", 5, "east", "UNKNOWN_REGION"),
    ("negative_zero", 6, "-0.00", "INVALID_AMOUNT"),
    ("leading_zero", 6, "01.00", "INVALID_AMOUNT"),
    ("integer_amount", 6, "10", "INVALID_AMOUNT"),
    ("extra_decimal", 6, "0.123", "INVALID_AMOUNT"),
    ("one_decimal", 6, "0.1", "INVALID_AMOUNT"),
    ("amount_exponent", 6, "1e3", "INVALID_AMOUNT"),
    ("amount_comma", 6, "1,000.00", "INVALID_AMOUNT"),
    ("amount_currency", 6, "€10.00", "INVALID_AMOUNT"),
    ("amount_formula", 6, "+1.23", "INVALID_AMOUNT"),
    ("amount_space", 6, " 1.23", "INVALID_AMOUNT"),
    ("amount_overflow", 6, "10000000000000.00", "INVALID_AMOUNT"),
    ("amount_nonascii", 6, "١.٢٣", "INVALID_AMOUNT"),
    ("long_memo", 7, "x" * 121, "INVALID_MEMO"),
    ("memo_control", 7, "total\x01", "INVALID_MEMO"),
    ("memo_delete", 7, "del\x7f", "INVALID_MEMO"),
    ("memo_noncharacter", 7, "z\ufffe", "INVALID_MEMO"),
):
    setattr(LedgerTests, "test_" + name, rejects_cell(column, invalid, code))


MUTATIONS = [
    ("ledger", "tests.test_ledger.LedgerTests.test_quote_in_unquoted_cell",
     "if framing.fullmatch(line) is None:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_header_drift",
     "if tuple(next(reader, ())) != header:", "if len(next(reader, ())) != len(header):"),
    ("ledger", "tests.test_ledger.LedgerTests.test_ledger_row_limit",
     "if count > row_limit:", "if count > row_limit + 1:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_duplicate_entry_across_period",
     "if entry_id in ids:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_duplicate_budget_key",
     "if key in keys:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_scope",
     "if period not in (policy.prior_period, policy.current_period):", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_unknown_account",
     "if account not in policy.accounts:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_unknown_region",
     "if region not in policy.regions:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_date_month",
     "if expected != period:", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_quarter_boundary",
     "(posted.month - 1) // 3 + 1", "posted.month // 3 + 1"),
    ("ledger", "tests.test_ledger.LedgerTests.test_negative_zero",
     'or text == "-0.00":', ":"),
    ("ledger", "tests.test_ledger.LedgerTests.test_refund_entry",
     'return -cents if text.startswith("-") else cents', "return cents"),
    ("ledger", "tests.test_ledger.LedgerTests.test_memo_formula_prefixes",
     "if formula_prefix(memo):", "if False:"),
    ("ledger", "tests.test_ledger.LedgerTests.test_memo_formula_after_whitespace",
     "if formula_prefix(memo):", 'if memo.startswith(("=", "+", "-", "@")):'),
    ("ledger", "tests.test_ledger.LedgerTests.test_long_memo",
     "if len(memo) > 120 or", "if len(memo) > 121 or"),
    ("ledger", "tests.test_ledger.LedgerTests.test_empty_ledger",
     "if not rows:", "if False:"),
]
