import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from exec_report import policy


def document():
    return {
        "format_version": 1, "report_id": "board", "title": "Board review", "currency": "EUR",
        "period_mode": "monthly", "current_period": "2026-12", "prior_period": "2026-11",
        "require_complete_budget": True, "variance_alert_bps": 500, "variance_alert_cents": 2000,
        "limits": {"max_ledger_bytes": 10000, "max_ledger_rows": 100,
                   "max_budget_bytes": 5000, "max_budget_rows": 50},
        "segments": ["west", "east"], "regions": ["z", "n"], "accounts": [
            {"account_code": "sales", "label": "Sales", "category": "gross_revenue"},
            {"account_code": "cost", "label": "Direct cost", "category": "cogs"},
        ],
    }


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))) / "policy"
        self.obj = document()

    def load(self):
        self.path.write_text(json.dumps(self.obj), encoding="utf-8")
        return policy.load_policy(self.path)

    def test_declared_order(self):
        result = self.load()
        self.assertEqual(result.segments, ("west", "east"))
        self.assertEqual(result.regions, ("z", "n"))
        self.assertEqual(list(result.accounts), ["sales", "cost"])
        self.assertEqual(result.accounts["cost"].label, "Direct cost")

    def test_policy_digest_independent_of_serialization(self):
        self.obj["title"] = "Révision décembre"
        first = self.load()
        canonical = json.dumps(self.obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        self.path.write_text(canonical, encoding="ascii")
        second = policy.load_policy(self.path)
        self.assertEqual(second.policy_sha256, hashlib.sha256(canonical.encode("ascii")).hexdigest())
        self.assertEqual(second.policy_sha256, first.policy_sha256)
        self.assertNotEqual(second.raw_sha256, first.raw_sha256)
        self.assertEqual(second.raw_bytes, len(canonical))
        self.assertEqual(second.raw_sha256, second.policy_sha256)

    def test_canonical_nan_forbidden(self):
        with self.assertRaises(ValueError):
            policy.canonical({"x": float("nan")})

    def test_checkout_modes(self):
        for mode in (0o644, 0o664):
            self.path.write_text("{}")
            self.path.chmod(mode)
            self.assertEqual(policy.read_regular(self.path, 2), (b"{}", hashlib.sha256(b"{}").hexdigest()))

    def test_symlink_refused(self):
        self.path.write_bytes(b"{}")
        link = self.path.with_name("link")
        link.symlink_to(self.path)
        with self.assertRaises(policy.PolicyError):
            policy.read_regular(link, 5)

    def test_directory_refused(self):
        with self.assertRaises(policy.PolicyError):
            policy.read_regular(self.path.parent, 1 << 20)

    def test_fifo_refused(self):
        os.mkfifo(self.path)
        with self.assertRaises(policy.PolicyError):
            policy.read_regular(self.path, 100)

    def test_input_limit(self):
        self.path.write_bytes(b"abcd")
        with self.assertRaises(policy.PolicyError):
            policy.read_regular(self.path, 3)

    def test_growth_during_read(self):
        self.path.write_bytes(b"ab")
        original_read = os.read
        reads = []

        def grow(fd, count):
            reads.append(count)
            if len(reads) == 1:
                with self.path.open("ab") as append:
                    append.write(b"cd")
            return original_read(fd, count)

        with patch.object(policy.os, "read", side_effect=grow):
            with self.assertRaises(policy.PolicyError):
                policy.read_regular(self.path, 3)
        self.assertEqual(reads, [4])

    def test_invalid_policy_utf8(self):
        self.path.write_bytes(b'{"title":"\xff"}')
        with self.assertRaises(policy.PolicyError):
            policy.load_policy(self.path)

    def test_forbidden_input_framing(self):
        for raw in (b"\xef\xbb\xbf{}", b"one\x00two"):
            self.path.write_bytes(raw)
            with self.assertRaises(policy.PolicyError):
                policy.read_regular(self.path, 100)

    def test_duplicate_json_key(self):
        with self.assertRaises(policy.PolicyError):
            policy.strict_json('{"item":{"n":0,"n":1}}')

    def test_float_json(self):
        with self.assertRaises(policy.PolicyError):
            policy.strict_json('{"n":1.0}')

    def test_nonfinite_json(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.assertRaises(policy.PolicyError):
                policy.strict_json(value)

    def test_nesting_depth(self):
        def nested(depth):
            return "[" * depth + "true" + "]" * depth
        self.assertIsInstance(policy.strict_json(nested(16)), list)
        with self.assertRaises(policy.PolicyError):
            policy.strict_json(nested(17))

    def test_parser_recursion_failure(self):
        with self.assertRaises(policy.PolicyError):
            policy.strict_json("[" * 5000 + "]" * 5000)

    def test_missing_field(self):
        del self.obj["period_mode"]
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_unknown_field(self):
        self.obj["owner"] = "test"
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_missing_account_field(self):
        del self.obj["accounts"][0]["label"]
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_unknown_limit_field(self):
        self.obj["limits"]["bytes"] = 42
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_equality_boundaries(self):
        self.obj.update(report_id="x" * 64, title="x" * 96, current_period="2099-12", prior_period="2000-01",
                        variance_alert_cents=10**15, variance_alert_bps=100_000, require_complete_budget=False)
        self.obj["accounts"][0]["label"] = "x" * 64
        self.obj["limits"] = dict(policy.LIMIT_MAXIMA)
        self.obj["segments"] = [f"s{x}" for x in range(16)]
        self.assertEqual(self.load().title, self.obj["title"])

    def test_limit_ranges(self):
        for key, maximum in (("max_ledger_bytes", 33_554_432), ("max_ledger_rows", 250_000),
                             ("max_budget_bytes", 8_388_608), ("max_budget_rows", 50_000)):
            for invalid in (0, maximum + 1, True):
                with self.subTest(key=key, invalid=invalid):
                    self.obj["limits"][key] = invalid
                    with self.assertRaises(policy.PolicyError):
                        self.load()
            self.obj["limits"][key] = 1

    def test_quarterly_policy(self):
        self.obj.update(period_mode="quarterly", prior_period="2025-Q4", current_period="2026-Q1")
        self.assertEqual(self.load().period_mode, "quarterly")

    def test_duplicate_account_code(self):
        self.obj["accounts"].append(dict(self.obj["accounts"][0]))
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_unknown_account_field(self):
        self.obj["accounts"][0]["extra"] = 0
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_account_count_bound(self):
        self.obj["accounts"] = [dict(self.obj["accounts"][0], account_code=f"a{i}") for i in range(129)]
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_account_category(self):
        self.obj["accounts"][1]["category"] = "expense"
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_missing_revenue(self):
        self.obj["accounts"] = self.obj["accounts"][1:]
        with self.assertRaises(policy.PolicyError):
            self.load()

    def test_account_label(self):
        for label in ("=SUM()", "  +20", "x" * 65):
            self.obj["accounts"][1]["label"] = label
            with self.assertRaises(policy.PolicyError):
                self.load()

    def test_display_text(self):
        for value in ("α & β", "A=B", "C++"):
            self.assertTrue(policy.safe_label(value, 96))
        for value in ("", 10, "A\nB", "A\x00B", "A\x7fB", "A\ud800B", "A\ufffeB", "A\uffffB"):
            self.assertFalse(policy.safe_label(value, 96))


def rejects_field(key, value):
    def test(self):
        self.obj[key] = value
        with self.assertRaises(policy.PolicyError):
            self.load()
    return test


for name, key, value in (
    ("future_format", "format_version", 2),
    ("boolean_format", "format_version", True),
    ("bad_report_slug", "report_id", "Board Report"),
    ("long_report_slug", "report_id", "a" * 65),
    ("bad_currency", "currency", "Euro"),
    ("empty_title", "title", ""),
    ("long_title", "title", "x" * 97),
    ("formula_title", "title", "=A1"),
    ("space_title", "title", " Title"),
    ("formula_after_spaces", "title", " @total"),
    ("mode", "period_mode", "weekly"),
    ("mode_wrong_type", "period_mode", []),
    ("quarterly_token_in_monthly", "current_period", "2026-Q4"),
    ("impossible_month", "current_period", "2026-13"),
    ("period_fullmatch", "current_period", "2026-12\n"),
    ("ancient_prior", "prior_period", "1999-12"),
    ("equal_periods", "prior_period", "2026-12"),
    ("reversed_periods", "prior_period", "2027-01"),
    ("budget_flag_int", "require_complete_budget", 1),
    ("zero_bps", "variance_alert_bps", 0),
    ("large_bps", "variance_alert_bps", 100_001),
    ("large_cents", "variance_alert_cents", 10**15 + 1),
    ("boolean_cents", "variance_alert_cents", True),
    ("empty_segments", "segments", []),
    ("duplicate_segments", "segments", ["a", "a"]),
    ("invalid_segment", "segments", ["A"]),
    ("large_region_list", "regions", [f"r{i}" for i in range(17)]),
    ("nonlist_regions", "regions", "region"),
    ("empty_accounts", "accounts", []),
):
    setattr(PolicyTests, "test_" + name, rejects_field(key, value))


MUTATIONS = [
    ("policy", "tests.test_policy.PolicyTests.test_symlink_refused",
     "os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK", "os.O_RDONLY | os.O_NONBLOCK"),
    ("policy", "tests.test_policy.PolicyTests.test_growth_during_read",
     "if len(raw) > limit:", "if False:"),
    ("policy", "tests.test_policy.PolicyTests.test_duplicate_json_key",
     "if key in result:", "if False:"),
    ("policy", "tests.test_policy.PolicyTests.test_nesting_depth", "if depth > 16:", "if depth > 17:"),
    ("policy", "tests.test_policy.PolicyTests.test_float_json",
     "parse_float=_invalid_number", "parse_float=float"),
    ("policy", "tests.test_policy.PolicyTests.test_nonfinite_json",
     "parse_constant=_invalid_number", "parse_constant=float"),
    ("policy", "tests.test_policy.PolicyTests.test_boolean_format",
     "if type(value) is not int or", "if not isinstance(value, int) or"),
    ("policy", "tests.test_policy.PolicyTests.test_formula_title",
     "and not formula_prefix(text) and display_characters(text)", "and display_characters(text)"),
    ("policy", "tests.test_policy.PolicyTests.test_equal_periods", "or prior >= current:", "or prior > current:"),
    ("policy", "tests.test_policy.PolicyTests.test_duplicate_segments",
     "or len(set(values)) != len(values):", ":"),
    ("policy", "tests.test_policy.PolicyTests.test_missing_revenue",
     'if not any(a.category == "gross_revenue" for a in accounts.values()):', "if False:"),
    ("policy", "tests.test_policy.PolicyTests.test_duplicate_account_code",
     "or code in accounts:", ":"),
    ("policy", "tests.test_policy.PolicyTests.test_large_bps",
     '_integer(obj["variance_alert_bps"], 100_000)', '_integer(obj["variance_alert_bps"], 100_001)'),
    ("policy", "tests.test_policy.PolicyTests.test_limit_ranges",
     '"max_budget_rows": 50_000', '"max_budget_rows": 50_001'),
]
