"""Oracle boundary values, source permutations and stress-gate failure diagnostics."""
import ast
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest

from exec_report.pdf_pack import PdfError, render_pdf, verify_pdf_bytes
from exec_report.xlsx_pack import XlsxError, render_xlsx, verify_xlsx_bytes
from scripts import stress_data as model
from scripts import verify_stress as gate


class OracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = model.generate_history(300)
        cls.expected = model.reference_summary(cls.history)
        cls.accounts = {a["account_code"]: a for a in cls.expected["by_account"]}

    def test_generator_has_no_engine_import(self):
        tree = ast.parse(Path(model.__file__).read_bytes())
        imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        imports += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        self.assertTrue(all(name and name.split(".")[0] != "exec_report" for name in imports))

    def test_default_journal_and_budget_coverage(self):
        h = model.generate_history()
        self.assertEqual(len(h.ledger), 50_000)
        self.assertEqual(len({e.entry_id for e in h.ledger}), 50_000)
        self.assertTrue(any(e.cents < 0 for e in h.ledger))
        self.assertEqual({e.period for e in h.ledger}, {h.policy["prior_period"], h.policy["current_period"]})
        current = {(e.period, e.account, e.segment, e.region) for e in h.ledger if e.period == h.policy["current_period"]}
        keys = {t[:4] for t in h.budget}
        self.assertEqual(len(keys), len(h.budget))
        self.assertTrue(current <= keys)

    def test_amount_spelling(self):
        self.assertEqual([model.amount(v) for v in (-103, -1, 0, 1, 123400)],
                         ["-1.03", "-0.01", "0.00", "0.01", "1234.00"])

    def test_tie_breaks_both_directions(self):
        for n, expected in ((1, 312), (3, 938), (-1, -312), (-3, -938)):
            self.assertEqual(model.basis_points(n, 32), expected)
        self.assertEqual(self.accounts["rounding"]["vs_budget"]["delta_bps"], 312)

    def test_null_ratio_and_cents_boundary(self):
        delta = self.accounts["pilot"]["vs_budget"]
        self.assertEqual(delta, {"delta_cents": 250_000, "delta_bps": None,
                                 "direction": "unfavorable", "material_alert": True})
        self.assertIsNone(model.basis_points(-1, -2))

    def test_zero_activity_slices(self):
        self.assertEqual(self.accounts["reserve"]["current_actual_cents"], 0)
        group = self.expected["by_segment"][-1]
        self.assertEqual(group["segment"], "future")
        self.assertTrue(all(g["current_actual_cents"] == g["current_budget_cents"] == 0 for g in group["lines"]))
        self.assertTrue(all(v is None for ratios in group["margins"].values() for v in ratios.values()))

    def test_hand_calculated_waterfall(self):
        policy = model.stress_policy()
        curr = policy["current_period"]
        entries = [model.Entry(f"x{i}", curr, "2026-10-01", a, "retail", "east", cents, "Posting")
                   for i, (a, cents) in enumerate((("sales", 5000), ("service", 2000), ("credits", -100),
                                                  ("materials", 900), ("freight", 200), ("rent", 500)))]
        summary = model.reference_summary(model.History(policy, entries, []))
        lines = [line["current_actual_cents"] for line in summary["headline"]["lines"]]
        self.assertEqual(lines, [7000, -100, 7100, 1100, 6000, 500, 5500])

    def test_prior_budget_excluded(self):
        original = self.history
        prior = model.Target(original.policy["prior_period"], "rent", "retail", "east", 999_999)
        self.assertEqual(model.reference_summary(model.History(original.policy, original.ledger,
                                                               [*original.budget, prior])), self.expected)

    def test_oracle_permutation(self):
        h = self.history
        self.assertEqual(model.reference_summary(model.History(h.policy, h.ledger[::-1], h.budget[::-1])),
                         self.expected)

    def test_repeatable_sources(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            first = [path.read_bytes() for path in model.write_stress_inputs(tmp, 300)]
            self.assertEqual([p.read_bytes() for p in model.write_history(tmp, self.history)], first)

    def test_invalid_row_counts(self):
        for count in (False, 0, -1, 250_001):
            with self.subTest(count=count), self.assertRaises(ValueError):
                model.generate_history(count)

    def test_edited_document_values_reach_financial_checks(self):
        raw = gate.workbook_drift(render_xlsx(self.expected))
        with self.assertRaisesRegex(XlsxError, "CROSS_FOOT"):
            verify_xlsx_bytes(raw)
        raw = gate.pdf_drift(render_pdf(self.expected))
        with self.assertRaisesRegex(PdfError, "PDF_KPI"):
            verify_pdf_bytes(raw)


class StressGateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.first, self.second = self.root / "a", self.root / "b"
        self.policy, self.ledger, self.budget = self.paths = model.write_stress_inputs(self.root, 20)
        self.expected = {"report_id": "test"}
        self.receipt = {"counts": {"ledger_rows": 20}, "inputs": {}}
        for name, path in zip(("policy", "ledger", "budget"), self.paths, strict=True):
            self.receipt["inputs"][name] = {"bytes": path.stat().st_size, "sha256": gate.digest(path.read_bytes())}
        for directory in (self.first, self.second):
            directory.mkdir(mode=0o700)
            for name in gate.ARTIFACTS:
                (directory / name).write_bytes(model.canonical_bytes(self.expected) if name == "summary.json" else b"x")
            (directory / "receipt.json").write_bytes(model.canonical_bytes(self.receipt))
        self.verified = {"artifacts_verified": 3, "policy_bound": True}
        for key, name in zip(("summary_sha256", "xlsx_sha256", "pdf_sha256"), gate.ARTIFACTS, strict=True):
            self.verified[key] = gate.digest((self.first / name).read_bytes())

    def shuffle_sources(self):
        for key, path in (("ledger", self.ledger), ("budget", self.budget)):
            header, *rows = path.read_bytes().splitlines(keepends=True)
            path.write_bytes(header + b"".join(reversed(rows)))
            self.receipt["inputs"][key]["sha256"] = gate.digest(path.read_bytes())
        (self.second / "receipt.json").write_bytes(model.canonical_bytes(self.receipt))

    def test_expected_summary(self):
        with self.assertRaisesRegex(gate.StressError, "oracle disagreement"):
            gate.check_pack(self.first, self.verified, {"report_id": "other"})

    def test_policy_bound(self):
        with self.assertRaisesRegex(gate.StressError, "incomplete verification"):
            gate.check_pack(self.first, dict(self.verified, policy_bound=False), self.expected)

    def test_three_artifacts(self):
        with self.assertRaisesRegex(gate.StressError, "incomplete verification"):
            gate.check_pack(self.first, dict(self.verified, artifacts_verified=2), self.expected)

    def test_each_artifact_digest(self):
        for key in ("summary_sha256", "xlsx_sha256", "pdf_sha256"):
            with self.subTest(key=key), self.assertRaisesRegex(gate.StressError, "digest disagreement"):
                gate.check_pack(self.first, dict(self.verified, **{key: "a" * 64}), self.expected)

    def test_changed_source_order(self):
        with self.assertRaisesRegex(gate.StressError, "source order did not change"):
            gate.check_permutation(self.first, self.second, self.paths)

    def test_permuted_receipt_count_drift(self):
        self.shuffle_sources()
        self.receipt["counts"]["ledger_rows"] -= 1
        (self.second / "receipt.json").write_bytes(model.canonical_bytes(self.receipt))
        with self.assertRaisesRegex(gate.StressError, "other receipt fields"):
            gate.check_permutation(self.first, self.second, self.paths)

    def test_permuted_artifact_drift(self):
        self.shuffle_sources()
        for name in gate.ARTIFACTS:
            path = self.second / name
            before = path.read_bytes()
            path.write_bytes(before + b" ")
            with self.subTest(name=name), self.assertRaisesRegex(gate.StressError, "changed an artifact"):
                gate.check_permutation(self.first, self.second, self.paths)
            path.write_bytes(before)

    def test_exit_status(self):
        for code in (0, 1, 3):
            with self.subTest(code=code), self.assertRaisesRegex(gate.StressError, "expected exit 2"):
                gate.check_rejection(CompletedProcess([], code, b"", b"error\n"), b"error")

    def test_rejection_diagnostic(self):
        for stdout, stderr in ((b"published", b"error\n"), (b"", b"wrong reason\n"), (b"", b"error\nextra\n")):
            with self.subTest(stderr=stderr), self.assertRaisesRegex(gate.StressError, "diagnostic"):
                gate.check_rejection(CompletedProcess([], 2, stdout, stderr), b"error")

    def test_residual_output(self):
        failed = CompletedProcess([], 2, b"", b"error\n")
        out = self.root / "rejected"
        out.mkdir()
        with self.assertRaisesRegex(gate.StressError, "residual"):
            gate.check_rejection(failed, b"error", out)
        out.rmdir()
        (self.root / ".stage-failure").mkdir()
        with self.assertRaisesRegex(gate.StressError, "residual"):
            gate.check_rejection(failed, b"error", out)

    def test_pins_are_independent(self):
        with self.assertRaisesRegex(gate.StressError, "oracle pin"):
            gate.check_pins("0" * 64, gate.OUTPUTS_SHA256)
        with self.assertRaisesRegex(gate.StressError, "outputs pin"):
            gate.check_pins(gate.ORACLE_SHA256, "0" * 64)


_GATE = "tests.test_stress.StressGateTests.test_"
MUTATIONS = [("scripts/verify_stress", _GATE + name, original, mutant) for name, original, mutant in (
    ("expected_summary", "actual == expected", "True"),
    ("policy_bound", ' and verified["policy_bound"] is True', ""),
    ("three_artifacts", 'verified["artifacts_verified"] == 3 and ', ""),
    ("each_artifact_digest", "verified[key] == observed[name]", "True"),
    ("changed_source_order", 'original["inputs"][name]["sha256"] != after', 'True'),
    ("permuted_receipt_count_drift", "original == shuffled", "True"),
    ("permuted_artifact_drift", "(first / name).read_bytes() == (second / name).read_bytes()", "True"),
    ("exit_status", "result.returncode == 2", "True"),
    ("rejection_diagnostic", " and diagnostic in result.stderr", ""),
    ("residual_output", 'not out.exists() and not list(out.parent.glob(".stage-*"))', "not out.exists()"),
    ("pins_are_independent", "oracle_pin == ORACLE_SHA256", "True"),
    ("pins_are_independent", "outputs_pin == OUTPUTS_SHA256", "True"),
)]
