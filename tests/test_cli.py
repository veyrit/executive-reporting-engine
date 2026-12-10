from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.fixtures import write_fixture


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.policy, self.ledger, self.budget = write_fixture(self.root)
        self.out = self.root / "pack"

    def command(self, *args, rc=0, mask=0o022):
        result = subprocess.run([sys.executable, "-E", "-s", "-B", "-m", "exec_report", *args],
                                cwd=ROOT, umask=mask, capture_output=True)
        self.assertEqual(result.returncode, rc, result.stderr)
        if rc:
            self.assertEqual(result.stdout, b"")
            self.assertEqual(len(result.stderr.splitlines()), 1)
            self.assertNotIn(b"Traceback", result.stderr)
            return result.stderr
        self.assertEqual(result.stderr, b"")
        obj = json.loads(result.stdout)
        self.assertEqual(result.stdout, (json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                                    ensure_ascii=True) + "\n").encode("ascii"))
        return obj

    def build(self, **kwargs):
        return self.command("reconcile", "--policy", self.policy, "--ledger", self.ledger,
                            "--budget", self.budget, "--out", self.out, **kwargs)

    def test_validate(self):
        info = self.command("validate-policy", "--policy", self.policy)
        policy = json.loads(self.policy.read_bytes())
        raw = json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        self.assertEqual(info, {"report_id": "board", "accounts": 4, "currency": "USD",
                                "prior_period": "2026-Q3", "current_period": "2026-Q4",
                                "period_mode": "quarterly", "segments": 2, "regions": 2,
                                "policy_sha256": hashlib.sha256(raw).hexdigest()})

    def test_published_totals(self):
        result = self.build()
        self.assertEqual(set(result), {"current_net_revenue_cents", "current_operating_income_cents",
                                       "ledger_rows", "material_variance_alerts", "policy_sha256",
                                       "receipt_sha256", "report_id", "summary_sha256"})
        self.assertEqual((result["current_net_revenue_cents"], result["current_operating_income_cents"]),
                         (155500, 65497))
        self.assertEqual(set(p.name for p in self.out.iterdir()), {"summary.json", "receipt.json"})
        for name in ("summary", "receipt"):
            self.assertEqual(result[name + "_sha256"], hashlib.sha256((self.out / (name + ".json")).read_bytes()).hexdigest())

    def test_receipt_input_binding(self):
        cli = self.build()
        receipt = json.loads((self.out / "receipt.json").read_bytes())
        expected = {}
        for key, path in (("policy", self.policy), ("ledger", self.ledger), ("budget", self.budget)):
            data = path.read_bytes()
            expected[key] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        self.assertEqual(receipt["inputs"], expected)
        self.assertEqual(receipt["counts"], {"current_period_rows": 6, "prior_period_rows": 3, "budget_rows": 7,
                                             "ledger_rows": 9, "material_variance_alerts": cli["material_variance_alerts"]})
        self.assertNotIn("Invoice batch", json.dumps(receipt))

    def test_reconcile_umasks(self):
        for path in (self.policy, self.ledger, self.budget):
            path.chmod(0o644)
        first = self.build(mask=0o022)
        content = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.out = self.root / "second"
        for path in (self.policy, self.ledger, self.budget):
            path.chmod(0o664)
        self.assertEqual(self.build(mask=0o002), first)
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, content)

    def test_missing_argument(self):
        self.command("reconcile", "--policy", self.policy, rc=2)
        self.assertFalse(self.out.exists())

    def test_no_abbreviations(self):
        self.command("validate-policy", "--pol", self.policy, rc=2)

    def test_missing_file(self):
        self.budget.unlink()
        self.build(rc=2)
        self.assertFalse(self.out.exists())

    def test_policy_error(self):
        self.policy.write_bytes(b"{}")
        self.build(rc=2)
        self.assertFalse(self.out.exists())

    def test_budget_error(self):
        self.budget.write_text(self.budget.read_text().replace("500.00", "1e2"))
        self.build(rc=2)
        self.assertFalse(self.out.exists())

    def test_existing_destination(self):
        self.out.mkdir()
        existing = self.out / "original"
        existing.write_bytes(b"original")
        self.build(rc=2)
        self.assertEqual(list(self.out.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"original")

    def test_duplicate_ledger_diagnostic(self):
        content = self.ledger.read_text()
        self.ledger.write_text(content + content.splitlines()[1] + "\n")
        self.assertIn(b"DUPLICATE_ENTRY_ID", self.build(rc=2))
        self.assertFalse(self.out.exists())

    def test_missing_budget_target(self):
        self.budget.write_bytes(self.budget.read_bytes().splitlines(keepends=True)[0])
        self.assertIn(b"MISSING_BUDGET_TARGET", self.build(rc=2))
        self.assertFalse(self.out.exists())

    def test_unrequired_budget_zero(self):
        policy = json.loads(self.policy.read_bytes())
        policy["require_complete_budget"] = False
        self.policy.write_text(json.dumps(policy))
        self.budget.write_bytes(self.budget.read_bytes().splitlines(keepends=True)[0])
        self.build()
        statement = json.loads((self.out / "summary.json").read_bytes())["headline"]
        for line in statement["lines"]:
            self.assertEqual(line["current_budget_cents"], 0)
            self.assertIsNone(line["vs_budget"]["delta_bps"])

    def xlsx_args(self):
        return ("build-xlsx", "--policy", str(self.policy), "--ledger", str(self.ledger),
                "--budget", str(self.budget), "--out", str(self.out))

    def test_xlsx_published_outputs(self):
        from exec_report.xlsx_pack import verify_xlsx_bytes
        result = self.command(*self.xlsx_args())
        self.assertEqual(set(result), {"current_net_revenue_cents", "current_operating_income_cents",
                                       "ledger_rows", "material_variance_alerts", "policy_sha256",
                                       "receipt_sha256", "report_id", "summary_sha256", "xlsx_sha256"})
        self.assertEqual((result["current_net_revenue_cents"], result["current_operating_income_cents"]),
                         (155500, 65497))
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        contents = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.assertEqual(contents.keys(), {"summary.json", "receipt.json", "executive-pack.xlsx"})
        for name, data in contents.items():
            key = {"summary.json": "summary", "receipt.json": "receipt", "executive-pack.xlsx": "xlsx"}[name]
            self.assertEqual(result[key + "_sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(stat.S_IMODE((self.out / name).stat().st_mode), 0o600)
            self.assertEqual((self.out / name).stat().st_nlink, 1)
        summary = json.loads(contents["summary.json"])
        self.assertEqual(verify_xlsx_bytes(contents["executive-pack.xlsx"]), summary)
        self.assertEqual(result["material_variance_alerts"], len(summary["material_variances"]))
        self.assertEqual(result["policy_sha256"], summary["policy_sha256"])
        self.assertEqual(result["report_id"], summary["report_id"])
        self.assertEqual(result["ledger_rows"], 9)
        self.assertEqual(json.loads(contents["receipt.json"])["artifacts"]["executive-pack.xlsx"],
                         {"bytes": len(contents["executive-pack.xlsx"]), "sha256": result["xlsx_sha256"]})

    def test_xlsx_umasks(self):
        first = self.command(*self.xlsx_args(), mask=0o022)
        content = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.out = self.root / "group-writable-inputs"
        for path in (self.policy, self.budget, self.ledger):
            path.chmod(0o664)
        self.assertEqual(self.command(*self.xlsx_args(), mask=0o002), first)
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, content)

    def test_xlsx_existing_destination(self):
        self.out.mkdir()
        existing = self.out / "original"
        existing.write_bytes(b"original")
        self.assertIn(b"OUTPUT_EXISTS", self.command(*self.xlsx_args(), rc=2))
        self.assertEqual(list(self.out.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertEqual(list(self.root.glob(".stage-*")), [])

    def test_xlsx_verifies_before_staging(self):
        from exec_report import cli
        invalid = b"invalid workbook"
        with (patch.object(cli, "render_xlsx", return_value=invalid),
              patch.object(cli, "verify_xlsx_bytes", wraps=cli.verify_xlsx_bytes) as verify,
              patch.object(cli, "publish_directory") as publisher,
              redirect_stderr(StringIO()) as errors, redirect_stdout(StringIO()) as output):
            rc = cli.main(self.xlsx_args())
        self.assertEqual(rc, 2)
        verify.assert_called_once()
        self.assertEqual(len(verify.call_args.args), 2)
        self.assertEqual(verify.call_args.args[0], invalid)
        self.assertEqual(verify.call_args.args[1]["report_id"], "board")
        publisher.assert_not_called()
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(len(errors.getvalue().splitlines()), 1)
        self.assertFalse(self.out.exists())

    def test_xlsx_invalid_input(self):
        self.ledger.unlink()
        self.command(*self.xlsx_args(), rc=2)
        self.assertFalse(self.out.exists())

    def full_args(self):
        return ("build-pack", *self.xlsx_args()[1:])

    def test_full_pack_receipts_and_modes(self):
        from exec_report.pdf_pack import pdf_page_count, verify_pdf_bytes

        built = self.command(*self.full_args())
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        names = {"summary": "summary.json", "receipt": "receipt.json",
                 "pdf": "executive-pack.pdf", "xlsx": "executive-pack.xlsx"}
        self.assertEqual({p.name for p in self.out.iterdir()}, set(names.values()))
        summary = json.loads((self.out / "summary.json").read_bytes())
        pdf = (self.out / "executive-pack.pdf").read_bytes()
        self.assertEqual(verify_pdf_bytes(pdf), summary)
        pages = pdf_page_count(pdf)
        self.assertGreaterEqual(pages, 2)
        receipt = {"current_net_revenue_cents": 155500, "current_operating_income_cents": 65497,
                   "report_id": "board", "policy_sha256": summary["policy_sha256"],
                   "material_variance_alerts": 29}
        for key, filename in names.items():
            path = self.out / filename
            self.assertEqual((stat.S_IMODE(path.stat().st_mode), path.stat().st_nlink), (0o600, 1))
            receipt[key + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(built, dict(receipt, ledger_rows=9))
        expected = dict(receipt, pdf_pages=pages, artifacts_verified=3)
        for options, bound in (((), False), (("--policy", self.policy), True)):
            with self.subTest(bound=bound):
                verified = self.command("verify-pack", "--pack-dir", self.out, *options)
                self.assertEqual(verified, dict(expected, policy_bound=bound))

    def test_full_pack_round_trips_policy_labels(self):
        from exec_report.pdf_pack import verify_pdf_bytes

        policy = json.loads(self.policy.read_bytes())
        policy["title"] = r"Quarterly (Δ) /URI review for \u0394 and 🧮"
        policy["accounts"][0]["label"] = "Page 1 of 2"
        self.policy.write_text(json.dumps(policy), encoding="utf-8")
        built = self.command(*self.full_args())
        pdf = (self.out / "executive-pack.pdf").read_bytes()
        read_back = verify_pdf_bytes(pdf)
        self.assertEqual(read_back["title"], policy["title"])
        self.assertEqual(read_back["by_account"][0]["label"], policy["accounts"][0]["label"])
        verified = self.command("verify-pack", "--pack-dir", self.out, "--policy", self.policy)
        self.assertEqual(verified["pdf_sha256"], built["pdf_sha256"])
        self.assertTrue(verified["policy_bound"])

    def test_full_pack_umasks(self):
        first = self.command(*self.full_args(), mask=0o022)
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        for path in (self.policy, self.ledger, self.budget):
            path.chmod(0o664)
        self.out = self.root / "second"
        self.assertEqual(self.command(*self.full_args(), mask=0o002), first)
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, before)

    def test_full_pack_existing_destination(self):
        self.out.mkdir()
        before = self.out.stat()
        self.assertIn(b"OUTPUT_EXISTS", self.command(*self.full_args(), rc=2))
        self.assertEqual(self.out.stat().st_ino, before.st_ino)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(list(self.root.glob(".stage-*")), [])

    def test_full_pack_both_readers_before_staging(self):
        from exec_report import cli

        for kind in ("xlsx", "pdf"):
            with (self.subTest(kind=kind),
                  patch.object(cli, "render_" + kind, return_value=b"invalid"),
                  patch.object(cli, "publish_directory") as publisher,
                  patch.object(cli, "verify_" + kind + "_bytes",
                               wraps=getattr(cli, "verify_" + kind + "_bytes")) as reader,
                  redirect_stderr(StringIO()) as errors, redirect_stdout(StringIO()) as output):
                self.assertEqual(cli.main(self.full_args()), 2)
                reader.assert_called_once()
                self.assertEqual(len(reader.call_args.args), 2)
                self.assertEqual(reader.call_args.args[0], b"invalid")
                self.assertEqual(reader.call_args.args[1]["report_id"], "board")
                publisher.assert_not_called()
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(len(errors.getvalue().splitlines()), 1)
                self.assertFalse(self.out.exists())

    def test_verify_pack_rejects_workbook_only(self):
        self.command(*self.xlsx_args())
        self.command("verify-pack", "--pack-dir", self.out, rc=2)
        self.assertEqual(len(list(self.out.iterdir())), 3)

    def test_verify_pack_checks_policy_and_artifact_integrity(self):
        self.command(*self.full_args())
        policy = json.loads(self.policy.read_bytes())
        policy["variance_alert_bps"] += 1
        self.policy.write_text(json.dumps(policy))
        self.command("verify-pack", "--pack-dir", self.out, "--policy", self.policy, rc=2)
        self.assertFalse(self.command("verify-pack", "--pack-dir", self.out)["policy_bound"])
        (self.out / "executive-pack.pdf").write_bytes(b"changed")
        self.command("verify-pack", "--pack-dir", self.out, rc=2)


MUTATIONS = [
    ("cli", "tests.test_cli.CliTests.test_full_pack_both_readers_before_staging",
     "        verify_xlsx_bytes(workbook, summary)",
     '        if args.command == "build-xlsx":\n            verify_xlsx_bytes(workbook, summary)'),
    ("cli", "tests.test_cli.CliTests.test_full_pack_both_readers_before_staging",
     "            verify_pdf_bytes(pdf, summary)", "            pass"),
    ("cli", "tests.test_cli.CliTests.test_full_pack_both_readers_before_staging",
     "verify_pdf_bytes(pdf, summary)", "verify_pdf_bytes(pdf)"),
    ("cli", "tests.test_cli.CliTests.test_verify_pack_checks_policy_and_artifact_integrity",
     "return verify_pack_directory(args.pack_dir, args.policy)", "return verify_pack_directory(args.pack_dir)"),
]
