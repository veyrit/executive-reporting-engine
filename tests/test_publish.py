"""Descriptor, integrity and no-replace publication checks."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from exec_report import publish
from tests.fixtures import frozen_file_times


class PublishTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        self.root = Path(work)
        self.parent = self.root / "packs"
        self.parent.mkdir(mode=0o700)
        self.out = self.parent / "board"
        self.sources = {}
        for name in ("policy", "ledger", "budget"):
            path = self.root / name
            data = (name + " private input\n").encode()
            path.write_bytes(data)
            self.sources[name] = (path, len(data), hashlib.sha256(data).hexdigest(), 1024)
        self.summary = {"title": "Café", "amount_cents": 21300}
        self.counts = {"ledger_rows": 4, "current_period_rows": 3, "prior_period_rows": 1,
                       "budget_rows": 2, "material_variance_alerts": 1}

    def build(self):
        return publish.publish_directory(self.out, self.summary, self.sources, self.counts)

    def assert_aborted(self):
        with self.assertRaises(publish.PublishError):
            self.build()
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.parent.glob(".stage-*")), [])

    @contextmanager
    def after_writes(self, change):
        check_inputs = publish._check_inputs

        def check(sources):
            (stage,) = self.parent.glob(".stage-*")
            change(stage)
            check_inputs(sources)

        with patch.object(publish, "_check_inputs", side_effect=check):
            yield

    def test_closed_inventory(self):
        self.build()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["receipt.json", "summary.json"])
        self.assertEqual(list(self.parent.iterdir()), [self.out])

    def test_output_permissions(self):
        self.build()
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        for path in self.out.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(path.stat().st_nlink, 1)

    def test_receipt_counts_inputs_and_artifacts(self):
        result = self.build()
        summary = (self.out / "summary.json").read_bytes()
        self.assertEqual(summary, b'{"amount_cents":21300,"title":"Caf\\u00e9"}\n')
        receipt = (self.out / "receipt.json").read_bytes()
        expected = {
            "artifacts": {"summary.json": {"bytes": len(summary), "sha256": hashlib.sha256(summary).hexdigest()}},
            "counts": self.counts, "format_version": 1,
            "inputs": {name: {"bytes": length, "sha256": digest}
                       for name, (_, length, digest, _) in self.sources.items()},
        }
        self.assertEqual(receipt, (json.dumps(expected, sort_keys=True, separators=(",", ":")) + "\n").encode())
        self.assertEqual(result, {"summary_sha256": hashlib.sha256(summary).hexdigest(),
                                  "receipt_sha256": hashlib.sha256(receipt).hexdigest()})
        self.assertNotIn(b"private input", receipt)

    def test_umask_equivalence(self):
        def run(mask, target):
            self.out = self.parent / target
            old = os.umask(mask)
            try:
                digests = self.build()
                return digests, {p.name: p.read_bytes() for p in self.out.iterdir()}
            finally:
                os.umask(old)

        self.assertEqual(run(0o022, "a"), run(0o002, "b"))

    def test_restrictive_umask(self):
        old = os.umask(0o277)
        try:
            self.build()
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        for path in self.out.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_parent_symlink(self):
        nested = self.parent / "real"
        nested.mkdir()
        (self.root / "link").symlink_to(self.parent, target_is_directory=True)
        self.out = self.root / "link" / "real" / "pack"
        self.assert_aborted()
        self.assertEqual(list(nested.iterdir()), [])

    def test_destination_is_symlink(self):
        target = self.root / "elsewhere"
        target.mkdir()
        self.out.symlink_to(target, target_is_directory=True)
        with self.assertRaises(publish.PublishError):
            self.build()
        self.assertTrue(self.out.is_symlink())
        self.assertEqual(list(target.iterdir()), [])

    def test_preexisting_destination(self):
        self.out.mkdir()
        (self.out / "existing").write_bytes(b"preserve")
        with self.assertRaises(publish.PublishError):
            self.build()
        self.assertEqual(list(self.out.iterdir()), [self.out / "existing"])
        self.assertEqual((self.out / "existing").read_bytes(), b"preserve")
        self.assertEqual(list(self.parent.iterdir()), [self.out])

    def test_concurrent_empty_destination(self):
        rename = publish._rename_new
        inode = []

        def race(*args):
            self.out.mkdir(mode=0o700)
            inode.append(self.out.stat().st_ino)
            rename(*args)

        with patch.object(publish, "_rename_new", side_effect=race):
            with self.assertRaises(publish.PublishError):
                self.build()
        self.assertEqual(inode, [self.out.stat().st_ino])
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(list(self.parent.iterdir()), [self.out])

    def test_changed_hash(self):
        source = self.sources["ledger"][0]
        def rewrite(stage):
            source.write_bytes(b"X" * source.stat().st_size)
        with self.after_writes(rewrite):
            self.assert_aborted()

    def test_changed_length(self):
        path, size, digest, limit = self.sources["budget"]
        self.sources["budget"] = path, size + 1, digest, limit
        self.assert_aborted()

    def test_missing_source(self):
        with self.after_writes(lambda stage: self.sources["policy"][0].unlink()):
            self.assert_aborted()

    def test_source_limit_on_reread(self):
        path, size, digest, _ = self.sources["ledger"]
        self.sources["ledger"] = path, size, digest, size - 1
        self.assert_aborted()

    def test_replaced_source_symlink(self):
        def switch(stage):
            path = self.sources["budget"][0]
            new_path = path.with_suffix(".saved")
            path.rename(new_path)
            path.symlink_to(new_path)
        with self.after_writes(switch):
            self.assert_aborted()

    def test_staging_inventory(self):
        with self.after_writes(lambda stage: (stage / "extra").touch()):
            with patch.object(publish, "_verify_file", wraps=publish._verify_file) as read_file:
                self.assert_aborted()
        read_file.assert_not_called()

    def test_staging_file_mode(self):
        with self.after_writes(lambda stage: (stage / "summary.json").chmod(0o644)):
            self.assert_aborted()

    def test_staging_directory_mode(self):
        with self.after_writes(lambda stage: stage.chmod(0o750)):
            self.assert_aborted()

    def test_staging_file_links(self):
        backup = self.root / "linked"
        with self.after_writes(lambda stage: os.link(stage / "receipt.json", backup)):
            self.assert_aborted()
        self.assertEqual(backup.stat().st_nlink, 1)

    def test_staging_content(self):
        def corrupt(stage):
            path = stage / "summary.json"
            path.write_bytes(b"X" * path.stat().st_size)
        with self.after_writes(corrupt):
            self.assert_aborted()

    def test_receipt_content(self):
        def corrupt(stage):
            path = stage / "receipt.json"
            raw = path.read_bytes().replace(b'"ledger_rows":4', b'"ledger_rows":5')
            path.write_bytes(raw)
        with self.after_writes(corrupt):
            self.assert_aborted()

    def test_staging_symlink(self):
        def switch(stage):
            path = stage / "summary.json"
            external = self.root / "save"
            path.rename(external)
            path.symlink_to(external)
        with self.after_writes(switch):
            self.assert_aborted()

    def test_staging_fifo(self):
        def switch(stage):
            path = stage / "summary.json"
            path.unlink()
            os.mkfifo(path, mode=0o600)
        with self.after_writes(switch):
            self.assert_aborted()

    def test_partial_write(self):
        write = os.write
        with patch.object(os, "write", side_effect=lambda fd, data: write(fd, data[:13])):
            self.build()
        self.assertEqual(json.loads((self.out / "summary.json").read_bytes()), self.summary)

    def test_second_artifact_failure(self):
        write = publish._write_file
        def fail(fd, name, data):
            if name == "receipt.json":
                raise OSError("disk full")
            write(fd, name, data)
        with patch.object(publish, "_write_file", side_effect=fail):
            self.assert_aborted()

    def test_staging_file_exclusive(self):
        write = publish._write_file
        def insert(fd, name, data):
            occupied = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
            os.close(occupied)
            write(fd, name, data)
        with patch.object(publish, "_write_file", side_effect=insert):
            self.assert_aborted()

    def test_fresh_directory_descriptor(self):
        with patch.object(os, "open", wraps=os.open) as opening:
            self.build()
        reopened = [call for call in opening.call_args_list
                    if call.args[:2] == (".", publish._DIR_FLAGS) and "dir_fd" in call.kwargs]
        self.assertEqual(len(reopened), 2)
        self.assertNotEqual(reopened[0].kwargs["dir_fd"], reopened[1].kwargs["dir_fd"])

    def test_staged_file_mode_change_same_tick(self):
        payload = b"receipt"
        path = self.root / "receipt.json"
        path.write_bytes(payload)
        path.chmod(0o600)
        read = os.read

        def change_during_read(fd, size):
            data = read(fd, size)
            if data:
                os.fchmod(fd, 0o640)
            return data

        directory = os.open(self.root, publish._DIR_FLAGS)
        self.addCleanup(os.close, directory)
        with frozen_file_times(), patch.object(os, "read", side_effect=change_during_read):
            with self.assertRaisesRegex(publish.PublishError, "file changed during verification"):
                publish._verify_file(directory, path.name, publish._fingerprint(payload))

    @contextmanager
    def after_staged_receipt(self, change):
        verify_file = publish._verify_file

        def verify(directory, name, expected):
            verify_file(directory, name, expected)
            if name == "receipt.json":
                change(directory)

        with frozen_file_times(), patch.object(publish, "_verify_file", side_effect=verify):
            yield

    def test_staging_directory_mode_change_same_tick(self):
        with self.after_staged_receipt(lambda fd: os.fchmod(fd, 0o750)):
            with self.assertRaisesRegex(publish.PublishError, "directory changed during verification"):
                self.build()
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_staging_late_entry_same_tick(self):
        def add_entry(directory):
            fd = os.open(".late", publish._WRITE_FLAGS, 0o600, dir_fd=directory)
            os.close(fd)

        with self.after_staged_receipt(add_entry):
            with self.assertRaisesRegex(publish.PublishError, "directory contents changed"):
                self.build()
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_parent_fsync_failure(self):
        sync = os.fsync
        parent = self.parent.stat()
        def fail(fd):
            if os.path.samestat(os.fstat(fd), parent):
                raise OSError("unable to sync parent")
            sync(fd)
        with patch.object(os, "fsync", side_effect=fail):
            self.assert_aborted()

    def test_replaced_staging_name(self):
        original = self.root / "original"
        def replace(stage):
            stage.rename(original)
            stage.mkdir(mode=0o700)
            (stage / "unrelated").touch()
        with self.after_writes(replace):
            with self.assertRaises(publish.PublishError):
                self.build()
        self.assertFalse(self.out.exists())
        (replacement,) = self.parent.iterdir()
        self.assertEqual(list(replacement.iterdir()), [replacement / "unrelated"])

    def test_unknown_count(self):
        self.counts["unexpected"] = 10
        self.assert_aborted()

    def test_invalid_counts(self):
        for bad in (True, -1):
            with self.subTest(bad=bad):
                self.counts["ledger_rows"] = bad
                self.assert_aborted()

    def test_unknown_source_metadata(self):
        self.sources["other"] = self.sources["policy"]
        self.assert_aborted()


    def test_xlsx_extra_artifacts(self):
        extras = {"executive-pack.xlsx": b"workbook", "board-report.pdf": b"board report"}
        result = publish.publish_directory(self.out, self.summary, self.sources, self.counts,
                                           extra_artifacts=extras)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"receipt.json", "summary.json", *extras})
        artifacts = json.loads((self.out / "receipt.json").read_bytes())["artifacts"]
        self.assertEqual(set(artifacts), {"summary.json", *extras})
        for name, key in (("executive-pack.xlsx", "xlsx_sha256"), ("board-report.pdf", "board_report_sha256")):
            raw = (self.out / name).read_bytes()
            self.assertEqual(raw, extras[name])
            self.assertEqual(artifacts[name], {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
            self.assertEqual(result[key], artifacts[name]["sha256"])
            self.assertEqual((self.out / name).stat().st_nlink, 1)

    def test_xlsx_artifact_names(self):
        for name in ("summary.json", "receipt.json", "../escaped", "./report", str(self.root / "escaping"),
                     "sub/file", "..", "sub\\file", "nul\x00file", ""):
            with self.subTest(name=name), self.assertRaises(publish.PublishError):
                publish.publish_directory(self.out, self.summary, self.sources, self.counts,
                                          extra_artifacts={name: b"invalid"})
            self.assertFalse(self.out.exists())
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_xlsx_ambiguous_digest(self):
        for extras in ({"summary.pdf": b""}, {"executive-pack.xlsx": b"", "xlsx.pdf": b""},
                       {"board-pack.pdf": b"", "board_pack.csv": b""}):
            with self.subTest(extras=extras), self.assertRaisesRegex(publish.PublishError, "ambiguous"):
                publish.publish_directory(self.out, self.summary, self.sources, self.counts, extra_artifacts=extras)
            self.assertFalse(self.out.exists())

    def test_xlsx_payload_type(self):
        with self.assertRaises(publish.PublishError):
            publish.publish_directory(self.out, self.summary, self.sources, self.counts,
                                      extra_artifacts={"executive-pack.xlsx": "text"})
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_xlsx_stage_reverification(self):
        with self.after_writes(lambda stage: (stage / "executive-pack.xlsx").write_bytes(b"changed!")):
            with self.assertRaisesRegex(publish.PublishError, "content differs"):
                publish.publish_directory(self.out, self.summary, self.sources, self.counts,
                                          extra_artifacts={"executive-pack.xlsx": b"workbook"})
        self.assertEqual(list(self.parent.iterdir()), [])


_TEST = "tests.test_publish.PublishTests.test_"
MUTATIONS = [
    ("publish", _TEST + "parent_symlink", "os.O_DIRECTORY | os.O_NOFOLLOW", "os.O_DIRECTORY"),
    ("publish", _TEST + "changed_hash", "len(data) != length or current_digest != digest", "len(data) != length"),
    ("publish", _TEST + "changed_length", "len(data) != length or current_digest != digest", "current_digest != digest"),
    ("publish", _TEST + "staging_inventory", "set(os.listdir(fresh)) != set(expected)", "False"),
    ("publish", _TEST + "staging_file_mode", "stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1",
     "info.st_nlink != 1"),
    ("publish", _TEST + "staging_file_links", "stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1",
     "stat.S_IMODE(info.st_mode) != 0o600"),
    ("publish", _TEST + "staging_directory_mode", "stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid()",
     "info.st_uid != os.geteuid()"),
    ("publish", _TEST + "staging_content", 'total != size or digest.hexdigest() != expected["sha256"]',
     "total != size"),
    ("publish", _TEST + "concurrent_empty_destination", "rename_noreplace = 1", "rename_noreplace = 0"),
    ("publish", _TEST + "fresh_directory_descriptor", 'fresh = os.open(".", _DIR_FLAGS, dir_fd=stage)',
     "fresh = os.dup(stage)"),
    ("publish", _TEST + "staging_file_exclusive", "os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW",
     "os.O_CREAT | os.O_NOFOLLOW"),
    ("publish", _TEST + "unknown_count", "set(sources) != set(_INPUTS) or set(counts) != _COUNTS",
     "set(sources) != set(_INPUTS)"),
]


FORWARD_MUTATIONS = [
    ("publish", _TEST + "staged_file_mode_change_same_tick",
     "if not _same_staging_snapshot(info, current):", "if not os.path.samestat(info, current):"),
    ("publish", _TEST + "staging_directory_mode_change_same_tick",
     "if not _same_staging_snapshot(info, os.fstat(final_fd)):", "if False:"),
    ("publish", _TEST + "staging_late_entry_same_tick",
     "set(os.listdir(final_fd)) != expected.keys()", "False"),
]
