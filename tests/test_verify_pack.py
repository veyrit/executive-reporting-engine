"""Verification of the four-file directory, policy bindings and cross-artifact drift."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from exec_report import verify_pack as verifier
from exec_report.ledger import load_budget, load_ledger
from exec_report.pdf_pack import render_pdf
from exec_report.policy import load_policy
from exec_report.reconcile import reconcile
from exec_report.xlsx_pack import render_xlsx
from tests.fixtures import frozen_file_times, policy_obj, write_fixture


def document(obj):
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def fingerprint(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class PackVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            policy_file, ledger, budget = write_fixture(temp)
            policy = load_policy(policy_file)
            cls.summary = reconcile(policy, load_ledger(ledger, policy).rows, load_budget(budget, policy).rows)
            cls.inputs = {key: fingerprint(p.read_bytes()) for key, p in
                          (("policy", policy_file), ("ledger", ledger), ("budget", budget))}
            cls.policy_bytes = policy_file.read_bytes()
        cls.files = {"summary.json": document(cls.summary), "executive-pack.xlsx": render_xlsx(cls.summary),
                     "executive-pack.pdf": render_pdf(cls.summary)}
        cls.receipt = {
            "format_version": 1, "inputs": cls.inputs,
            "counts": {"ledger_rows": 9, "current_period_rows": 6, "prior_period_rows": 3,
                       "budget_rows": 7, "material_variance_alerts": len(cls.summary["material_variances"])},
            "artifacts": {name: fingerprint(raw) for name, raw in cls.files.items()},
        }

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.policy_file = self.root / "policy.json"
        self.policy_file.write_bytes(self.policy_bytes)
        self.pack = self.root / "board"
        self.pack.mkdir(mode=0o700)
        for name, raw in self.files.items():
            self.write(name, raw)
        self.write("receipt.json", document(self.receipt))

    def write(self, name, raw):
        path = self.pack / name
        path.write_bytes(raw)
        path.chmod(0o600)

    def bind_artifact(self, name, data):
        self.write(name, data)
        receipt = json.loads((self.pack / "receipt.json").read_bytes())
        receipt["artifacts"][name] = fingerprint(data)
        self.write("receipt.json", document(receipt))

    def receipt_update(self, change):
        receipt = deepcopy(self.receipt)
        change(receipt)
        self.write("receipt.json", document(receipt))

    def reject(self, message, *, path=None, policy=None):
        with self.assertRaisesRegex(verifier.PackVerifyError, message):
            verifier.verify_pack_directory(self.pack if path is None else path, policy)

    def test_verification_receipt(self):
        result = verifier.verify_pack_directory(self.pack)
        self.assertGreaterEqual(result["pdf_pages"], 2)
        self.assertEqual(result, {
            "artifacts_verified": 3, "current_net_revenue_cents": 155500,
            "current_operating_income_cents": 65497, "material_variance_alerts": 29,
            "pdf_pages": result["pdf_pages"], "pdf_sha256": fingerprint(self.files["executive-pack.pdf"])["sha256"],
            "policy_bound": False, "policy_sha256": self.summary["policy_sha256"],
            "receipt_sha256": fingerprint(document(self.receipt))["sha256"], "report_id": "board",
            "summary_sha256": fingerprint(self.files["summary.json"])["sha256"],
            "xlsx_sha256": fingerprint(self.files["executive-pack.xlsx"])["sha256"],
        })
        self.assertEqual(verifier.verify_pack_directory(self.pack, self.policy_file), result | {"policy_bound": True})

    def test_extra_entries(self):
        for name in ("extra.csv", ".hidden", "leaked.key", "subdir", "pipe", "dangling"):
            with self.subTest(name=name):
                path = self.pack / name
                if name == "subdir":
                    path.mkdir()
                elif name == "pipe":
                    os.mkfifo(path)
                elif name == "dangling":
                    path.symlink_to("missing")
                else:
                    path.touch()
                self.reject("inventory")
                if name == "subdir":
                    path.rmdir()
                else:
                    path.unlink()

    def test_three_file_pack(self):
        (self.pack / "executive-pack.pdf").unlink()
        self.reject("inventory")

    def test_symlink_parent(self):
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.reject("safely read", path=alias / "board")

    def test_symlink_pack_directory(self):
        alias = self.root / "alias"
        alias.symlink_to(self.pack, target_is_directory=True)
        self.reject("safely read", path=alias)

    def test_directory_mode(self):
        self.pack.chmod(0o755)
        self.reject("mode 0700")

    def test_directory_owner(self):
        with patch.object(verifier.os, "geteuid", return_value=os.geteuid() + 1):
            self.reject("must be owned")

    def test_file_mode(self):
        (self.pack / "executive-pack.pdf").chmod(0o644)
        self.reject("file mode")

    def test_file_owner(self):
        fd = os.open(self.pack, os.O_DIRECTORY)
        try:
            with patch.object(verifier.os, "geteuid", return_value=os.geteuid() + 1):
                with self.assertRaisesRegex(verifier.PackVerifyError, "owned regular"):
                    verifier._read_file(fd, "summary.json", 4_194_304)
        finally:
            os.close(fd)

    def test_hardlinked_file(self):
        os.link(self.pack / "summary.json", self.root / "link")
        self.reject("links")

    def test_symlinked_file(self):
        file = self.pack / "executive-pack.pdf"
        elsewhere = self.root / "original"
        file.rename(elsewhere)
        file.symlink_to(elsewhere)
        self.reject("safely read")
        elsewhere.unlink()
        self.reject("safely read")

    def test_nonregular_file(self):
        path = self.pack / "receipt.json"
        path.unlink()
        os.mkfifo(path)
        self.reject("regular file")
        path.unlink()
        path.mkdir()
        self.reject("regular file")

    def test_size_caps(self):
        for name, limit in (("receipt.json", 65_536), ("summary.json", 4_194_304),
                            ("executive-pack.pdf", 16_777_216), ("executive-pack.xlsx", 16_777_216)):
            with self.subTest(name=name):
                path = self.pack / name
                original = path.read_bytes()
                with path.open("wb") as stream:
                    stream.truncate(limit + 1)
                self.reject("exceeds byte limit")
                path.write_bytes(original)

    def test_short_read(self):
        with patch.object(verifier.os, "read", return_value=b""):
            self.reject("length changed")

    def test_identity_checked_after_read(self):
        read = verifier.os.read
        receipt = self.pack / "receipt.json"
        scratch = self.root / "clock"
        scratch.touch()
        changed = False

        def change_ctime(fd, limit):
            nonlocal changed
            data = read(fd, limit)
            before = os.fstat(fd)
            if not changed and os.path.samestat(before, receipt.stat()):
                # Poll a different inode on the same filesystem for the next tick.
                deadline = time.monotonic() + 1
                while True:
                    scratch.chmod(0o600)
                    if scratch.stat().st_ctime_ns > before.st_ctime_ns:
                        break
                    self.assertLess(time.monotonic(), deadline, "filesystem clock did not advance")
                    time.sleep(0.002)
                receipt.chmod(0o640)
                receipt.chmod(0o600)
                self.assertGreater(os.fstat(fd).st_ctime_ns, before.st_ctime_ns)
                changed = True
            return data
        with patch.object(verifier.os, "read", side_effect=change_ctime):
            self.reject("changed during read")

    def test_mode_change_same_ctime_tick(self):
        receipt = self.pack / "receipt.json"
        read = os.read

        def change_mode(fd, limit):
            block = read(fd, limit)
            if os.path.samestat(os.fstat(fd), receipt.stat()):
                receipt.chmod(0o640)
            return block

        with frozen_file_times(), patch.object(os, "read", change_mode):
            self.reject("pack file changed during read")

    def test_same_size_overwrite_same_tick(self):
        with frozen_file_times(), self.assertRaisesRegex(verifier.PackVerifyError, "file changed during verification"):
            with verifier._pack_files(self.pack) as data:
                self.assertTrue(data["summary.json"].endswith(b"\n"))
                with (self.pack / "summary.json").open("r+b") as stream:
                    stream.seek(-1, os.SEEK_END)
                    stream.write(b" ")

    def test_late_entry_same_tick(self):
        with frozen_file_times(), patch.object(os, "listdir", wraps=os.listdir) as listed:
            with self.assertRaisesRegex(verifier.PackVerifyError, "directory changed during verification"):
                with verifier._pack_files(self.pack):
                    (self.pack / ".late").touch()
            self.assertEqual(listed.call_count, 2)
            self.assertNotEqual(listed.call_args_list[0].args, listed.call_args_list[1].args)

    def test_replaced_name_during_verification(self):
        original = verifier.verify_pdf_bytes
        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            target = self.pack / "summary.json"
            target.rename(self.root / "original")
            self.write(target.name, self.files[target.name])
            return result
        with patch.object(verifier, "verify_pdf_bytes", side_effect=replace):
            self.reject("file changed during verification")

    def test_added_name_during_verification(self):
        original = verifier.verify_pdf_bytes
        def add(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.pack / ".late").touch()
            return result
        with patch.object(verifier, "verify_pdf_bytes", side_effect=add):
            self.reject("directory changed")

    def test_invalid_json_framing(self):
        for name in ("receipt.json", "summary.json"):
            original = (self.pack / name).read_bytes()
            for raw in (b"\xef\xbb\xbf" + original, original + b"\x00"):
                with self.subTest(name=name):
                    if name == "summary.json":
                        self.bind_artifact(name, raw)
                    else:
                        self.write(name, raw)
                    self.reject("JSON framing")
            self.write(name, original)

    def test_strict_json(self):
        for data in (b'{"format_version":1,"format_version":1}', b'{"format_version":1.0}', b"\xff"):
            with self.subTest(data=data):
                self.write("receipt.json", data)
                self.reject("duplicate|integers|utf-8")

    def test_receipt_schema(self):
        for path, bad in (((), "unexpected"), (("counts",), "unexpected"), (("inputs",), "extra"),
                          (("artifacts",), "receipt.json"), (("inputs", "policy"), "unknown")):
            receipt = deepcopy(self.receipt)
            item = receipt
            for key in path:
                item = item[key]
            item[bad] = 1
            self.write("receipt.json", document(receipt))
            self.reject("fields")

    def test_invalid_fingerprint(self):
        for key, value in (("bytes", True), ("bytes", 0), ("bytes", -1), ("sha256", "z" * 64),
                           ("sha256", "0" * 63), ("sha256", None)):
            self.receipt_update(lambda r: r["inputs"]["budget"].update({key: value}))
            self.reject("invalid fingerprint")

    def test_counts(self):
        for delta in ({"ledger_rows": 0, "current_period_rows": 0, "prior_period_rows": 0},
                      {"ledger_rows": 10}, {"budget_rows": -1}, {"ledger_rows": True}):
            self.receipt_update(lambda r: r["counts"].update(delta))
            self.reject("count")

    def test_receipt_version(self):
        for version in (2, True):
            self.receipt_update(lambda r: r.update(format_version=version))
            self.reject("version")

    def test_alert_count(self):
        self.receipt_update(lambda r: r["counts"].update(material_variance_alerts=0))
        self.reject("alert count")

    def test_artifact_fingerprints(self):
        for name, data in self.files.items():
            for edited in (data + b" ", bytes([data[0] ^ 1]) + data[1:]):
                with self.subTest(name=name):
                    self.write(name, edited)
                    self.reject("artifact fingerprint")
                    self.write(name, data)

    def test_summary_schema(self):
        for mutate in (
            lambda s: s.update(format_version=True), lambda s: s.update(title=" +sheet"),
            lambda s: s.update(prior_period=s["current_period"]), lambda s: s.update(extra=None),
            lambda s: s["headline"]["lines"][0].update(current_actual_cents=True),
            lambda s: s["by_segment"][0]["lines"][1]["vs_budget"].update(material_alert=1),
            lambda s: s["by_region"][0]["margins"]["current_actual"].update(gross_margin_bps=True),
            lambda s: s["by_account"][1].update(polarity="positive"),
            lambda s: s["material_variances"][0].update(material_alert=1),
        ):
            summary = deepcopy(self.summary)
            mutate(summary)
            self.bind_artifact("summary.json", document(summary))
            self.reject("summary|invalid")

    def test_summary_financials(self):
        for mutate, diagnostic in (
            (lambda s: s["by_account"][0].update(current_actual_cents=1), "CROSS_FOOT"),
            (lambda s: s["headline"]["lines"][0]["vs_prior"].update(delta_bps=-42), "VARIANCE"),
            (lambda s: s["by_segment"][0]["lines"][0]["vs_prior"].update(direction="unchanged"), "VARIANCE"),
            (lambda s: s["by_region"][0]["margins"]["current_actual"].update(gross_margin_bps=42), "MARGIN"),
            (lambda s: s["material_variances"].reverse(), "MATERIAL"),
        ):
            summary = deepcopy(self.summary)
            mutate(summary)
            self.bind_artifact("summary.json", document(summary))
            self.reject(diagnostic)

    def test_workbook_against_json(self):
        other = self.summary | {"title": "Another board pack"}
        self.bind_artifact("executive-pack.xlsx", render_xlsx(other))
        self.reject("EXPECTED_SUMMARY")

    def test_pdf_against_json(self):
        other = self.summary | {"title": "Another board pack"}
        self.bind_artifact("executive-pack.pdf", render_pdf(other))
        self.reject("PDF_EXPECTED_SUMMARY")

    def test_raw_policy_binding(self):
        self.policy_file.write_bytes(self.policy_bytes + b"\n")
        self.reject("policy source fingerprint", policy=self.policy_file)

    def test_policy_metadata(self):
        self.bind_artifact("summary.json", document(self.summary | {"policy_sha256": "0" * 64}))
        self.reject("policy metadata", policy=self.policy_file)

    def test_policy_dimension_order(self):
        for key in ("by_segment", "by_region"):
            other = deepcopy(self.summary)
            other[key].reverse()
            self.bind_artifact("summary.json", document(other))
            self.reject("policy dimension", policy=self.policy_file)

    def test_policy_accounts(self):
        other = deepcopy(self.summary)
        other["by_account"][0]["label"] = "Another label"
        self.bind_artifact("summary.json", document(other))
        self.reject("policy account", policy=self.policy_file)

    def test_rebound_thresholds(self):
        changed = policy_obj() | {"variance_alert_bps": 100_000}
        self.policy_file.write_bytes(document(changed))
        self.reject("policy source fingerprint", policy=self.policy_file)
        # Rebind all four artifacts to the policy's new identity while retaining
        # the old (internally consistent) alert flags. Only policy replay can
        # detect these stale decisions.
        other = self.summary | {"policy_sha256": load_policy(self.policy_file).policy_sha256}
        self.receipt_update(lambda r: r["inputs"].update(policy=fingerprint(self.policy_file.read_bytes())))
        self.bind_artifact("summary.json", document(other))
        self.bind_artifact("executive-pack.xlsx", render_xlsx(other))
        self.bind_artifact("executive-pack.pdf", render_pdf(other))
        self.assertFalse(verifier.verify_pack_directory(self.pack)["policy_bound"])
        self.reject("policy material alert", policy=self.policy_file)


_TEST = "tests.test_verify_pack.PackVerifyTests.test_"
MUTATIONS = [("verify_pack", _TEST + name, old, new) for name, old, new in (
    ("extra_entries", "set(os.listdir(fd)) == EXPECTED_PACK_FILES", "set(os.listdir(fd)) >= EXPECTED_PACK_FILES"),
    ("three_file_pack", "set(os.listdir(fd)) == EXPECTED_PACK_FILES", "set(os.listdir(fd)) <= EXPECTED_PACK_FILES"),
    ("symlink_pack_directory", "fd = os.open(name, _DIR_FLAGS, dir_fd=parent)",
     "fd = os.open(name, os.O_DIRECTORY, dir_fd=parent)"),
    ("directory_mode", "stat.S_IMODE(directory.st_mode) == 0o700", "True"),
    ("directory_owner", "directory.st_uid == os.geteuid() and ", ""),
    ("file_mode", "stat.S_IMODE(before.st_mode) == 0o600 and ", ""),
    ("hardlinked_file", " and before.st_nlink == 1", ""),
    ("symlinked_file", "os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK", "os.O_RDONLY | os.O_NONBLOCK"),
    ("file_owner", " and before.st_uid == os.geteuid()", ""),
    ("size_caps", "before.st_size <= limit", "True"),
    ("short_read", "len(data) == before.st_size", "True"),
    ("identity_checked_after_read", " and before.st_ctime_ns == after.st_ctime_ns", ""),
    ("invalid_fingerprint", 'type(meta["bytes"]) is int and meta["bytes"] > 0', 'type(meta["bytes"]) is int'),
    ("counts", 'counts["ledger_rows"] >= 1 and ', ""),
    ("counts", '== counts["ledger_rows"], "inconsistent ledger counts"', '>= 0, "inconsistent ledger counts"'),
    ("artifact_fingerprints", "meta == _fingerprint(data[name])", "True"),
    ("alert_count", ' and len(alerts) == counts["material_variance_alerts"]', ""),
    ("summary_financials", "    _check_financials(summary)", "    pass"),
    ("workbook_against_json", 'verify_xlsx_bytes(data["executive-pack.xlsx"], expected_summary=summary)',
     'verify_xlsx_bytes(data["executive-pack.xlsx"])'),
    ("pdf_against_json", "verify_pdf_bytes(pdf, expected_summary=summary)", "verify_pdf_bytes(pdf)"),
    ("raw_policy_binding", 'receipt["inputs"]["policy"] == {"bytes": policy.raw_bytes, "sha256": policy.raw_sha256}', "True"),
    ("policy_dimension_order", 'tuple(group[dimension] for group in groups) == getattr(policy, dimension + "s")', "True"),
    ("policy_accounts", "[(a.account_code, a.label, a.category) for a in policy.accounts.values()]",
     '[(a.account_code, row["label"], a.category) for a, row in zip(policy.accounts.values(), accounts)]'),
    ("rebound_thresholds", 'variance["material_alert"] == expected', "True"),
)]

FORWARD_MUTATIONS = [("verify_pack", _TEST + name, old, new) for name, old, new in (
    ("mode_change_same_ctime_tick", " and _stat_fields(before) == _stat_fields(after)", ""),
    ("same_size_overwrite_same_tick", " and after_data == data[name]", ""),
    ("late_entry_same_tick", "set(os.listdir(fresh_fd)) == EXPECTED_PACK_FILES", "True"),
    ("late_entry_same_tick", "set(os.listdir(fresh_fd))", "set(os.listdir(fd))"),
)]
