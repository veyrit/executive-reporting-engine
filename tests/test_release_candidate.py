"""Closed bundle verification, no-replace publication and evidence layout."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from scripts import demo, evidence_png, release_candidate as rc
from scripts.build_wheel import FILENAME
from tests.fixtures import frozen_file_times


def manifest_and_sums(files):
    records = {name: {"bytes": len(data), "sha256": sha256(data).hexdigest()} for name, data in files.items()}
    manifest = (json.dumps({"format_version": 1, "artifacts": records},
                           sort_keys=True, separators=(",", ":")) + "\n").encode()
    indexed = files | {"manifest.json": manifest}
    checksums = "".join(f"{sha256(indexed[name]).hexdigest()}  {name}\n" for name in sorted(indexed)).encode()
    return manifest, checksums


class ReleaseCandidateTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.root = self.work / "bundle"
        self.root.mkdir(mode=0o700)
        # Independent miniature payloads keep security tests focused on the tree
        # and leave the production manifest and image pins under separate tests.
        self.payload = {FILENAME: b"wheel", "docs/architecture.svg": b"<svg/>",
                        "before/evidence.json": b'{"rows":9}', "before/before.png": b"before picture",
                        "after/evidence.json": b'{"alerts":2}', "after/after.png": b"after picture"}
        self.manifest, sums = manifest_and_sums(self.payload)
        self.digest = sha256(self.manifest).hexdigest()
        for directory in ("before", "after", "docs"):
            (self.root / directory).mkdir(mode=0o700)
        for name, data in (self.payload | {"manifest.json": self.manifest, "SHA256SUMS": sums}).items():
            path = self.root / name
            path.write_bytes(data)
            path.chmod(0o600)
        self.enterContext(patch.object(rc, "MANIFEST_SHA256", self.digest))
        self.enterContext(patch.object(rc, "BEFORE_PNG_SHA256", sha256(self.payload["before/before.png"]).hexdigest()))
        self.enterContext(patch.object(rc, "AFTER_PNG_SHA256", sha256(self.payload["after/after.png"]).hexdigest()))

    def test_verify_matching_manifest(self):
        self.assertEqual(rc.verify(self.root), self.digest)
        self.assertEqual(rc.verify(self.root, self.digest), self.digest)

    def test_unexpected_manifest_pin(self):
        with self.assertRaisesRegex(ValueError, "requested manifest pin"):
            rc.verify(self.root, "0" * 64)

    def test_immutable_manifest_pin(self):
        with patch.object(rc, "MANIFEST_SHA256", "f" * 64), self.assertRaisesRegex(ValueError, "release manifest pin"):
            rc.verify(self.root, self.digest)

    def test_closed_inventory(self):
        for relative in ("debug.key", "docs/extra", "before/.hidden", "after/SHA256SUMS"):
            path = self.root / relative
            path.touch(mode=0o600)
            with self.subTest(relative=relative), self.assertRaisesRegex(ValueError, "inventory"):
                rc.verify(self.root)
            path.unlink()

    def test_missing_child(self):
        (self.root / "before/before.png").unlink()
        with self.assertRaisesRegex(ValueError, "inventory"):
            rc.verify(self.root)

    def test_root_directory_mode(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "0700"):
            rc.verify(self.root)

    def test_nested_directory_mode(self):
        (self.root / "after").chmod(0o750)
        with self.assertRaisesRegex(ValueError, "0700"):
            rc.verify(self.root)

    def test_directory_owner(self):
        with patch.object(os, "geteuid", return_value=os.geteuid() + 1), self.assertRaisesRegex(ValueError, "0700"):
            rc.verify(self.root)

    def test_payload_modes(self):
        for name in ("SHA256SUMS", "docs/architecture.svg", "after/evidence.json"):
            path = self.root / name
            path.chmod(0o640)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "mode"):
                rc.verify(self.root)
            path.chmod(0o600)

    def test_single_link(self):
        os.link(self.root / "after/after.png", self.work / "link")
        with self.assertRaisesRegex(ValueError, "links"):
            rc.verify(self.root)

    def test_fifo(self):
        path = self.root / FILENAME
        path.unlink()
        os.mkfifo(path, 0o600)
        with self.assertRaisesRegex(ValueError, "regular file"):
            rc.verify(self.root)

    def test_directory_symlinks(self):
        alias = self.work / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            rc.verify(alias)
        parent_alias = self.work / "parent"
        parent_alias.symlink_to(self.work, target_is_directory=True)
        with self.assertRaises(OSError):
            rc.verify(parent_alias / "bundle")
        (self.root / "docs").rename(self.work / "docs")
        (self.root / "docs").symlink_to(self.work / "docs", target_is_directory=True)
        with self.assertRaises((OSError, ValueError)) as rejected:
            rc.verify(self.root)
        self.assertIsInstance(rejected.exception, OSError)

    def test_file_symlink(self):
        path = self.root / "manifest.json"
        path.rename(self.work / "manifest")
        path.symlink_to(self.work / "manifest")
        with self.assertRaises(OSError):
            rc.verify(self.root)

    def test_file_size_before_read(self):
        path = self.root / FILENAME  # The first admitted file.
        with path.open("r+b") as stream:
            stream.truncate(rc.FILE_LIMITS[FILENAME] + 1)
        with patch.object(os, "read", wraps=os.read) as read, self.assertRaisesRegex(ValueError, "byte limit"):
            rc.verify(self.root)
        read.assert_not_called()

    def test_manifest_records(self):
        (self.root / FILENAME).write_bytes(b"Wheel")
        with self.assertRaisesRegex(ValueError, "manifest differs"):
            rc.verify(self.root)

    def test_manifest_byte_count(self):
        changed = json.loads(self.manifest)
        changed["artifacts"][FILENAME]["bytes"] += 1
        (self.root / "manifest.json").write_bytes(json.dumps(changed).encode())
        with self.assertRaisesRegex(ValueError, "manifest differs"):
            rc.verify(self.root)

    def test_before_png_pin(self):
        with patch.object(rc, "BEFORE_PNG_SHA256", "0" * 64), self.assertRaisesRegex(ValueError, "before PNG"):
            rc.verify(self.root)

    def test_after_png_pin(self):
        with patch.object(rc, "AFTER_PNG_SHA256", "0" * 64), self.assertRaisesRegex(ValueError, "after PNG"):
            rc.verify(self.root)

    def test_sums(self):
        (self.root / "SHA256SUMS").write_bytes(b"incomplete\n")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            rc.verify(self.root)

    def test_recheck_names(self):
        original = rc._sums

        def change(records, digest):
            (self.root / "before/evidence.json").write_bytes(b"observed later")
            return original(records, digest)

        with patch.object(rc, "_sums", side_effect=change), self.assertRaisesRegex(ValueError, "changed during verification"):
            rc.verify(self.root)

        # A name may also be replaced after its descriptor has been read twice.
        target = self.root / "before/evidence.json"
        target.write_bytes(self.payload["before/evidence.json"])
        replacement = self.work / "replacement"
        replacement.write_bytes(target.read_bytes())
        replacement.chmod(0o600)
        before_dir = target.parent.stat()
        real_stat = os.stat

        def replace_before_stat(name, *args, **kwargs):
            if name == "evidence.json" and os.path.samestat(before_dir, os.fstat(kwargs["dir_fd"])):
                os.replace(replacement, target)
            return real_stat(name, *args, **kwargs)

        with patch.object(os, "stat", side_effect=replace_before_stat):
            with self.assertRaisesRegex(ValueError, "changed during verification"):
                rc.verify(self.root)

    def test_recheck_inventory_after_read(self):
        original = rc._sums

        def add(records, digest):
            (self.root / "extra").touch()
            return original(records, digest)

        with patch.object(rc, "_sums", side_effect=add), self.assertRaisesRegex(ValueError, "changed during verification"):
            rc.verify(self.root)

    def test_mode_change_same_ctime_tick(self):
        read = os.read

        def change_mode(fd, count):
            data = read(fd, count)
            if data == self.payload[FILENAME]:
                os.fchmod(fd, 0o640)
            return data

        with frozen_file_times(), patch.object(os, "read", side_effect=change_mode):
            with self.assertRaisesRegex(ValueError, "changed during read"):
                rc.verify(self.root)

    def test_same_size_overwrite_same_ctime_tick(self):
        sums = rc._sums
        for name in ("before/evidence.json", "manifest.json", "SHA256SUMS"):
            path = self.root / name
            original = path.read_bytes()

            def overwrite(records, digest):
                path.write_bytes(b"!" + original[1:])
                return sums(records, digest)

            with self.subTest(name=name), frozen_file_times(), patch.object(rc, "_sums", side_effect=overwrite):
                with self.assertRaisesRegex(ValueError, "release file or directory changed during verification"):
                    rc.verify(self.root)
            path.write_bytes(original)

    def test_late_entry_same_ctime_tick(self):
        sums = rc._sums
        for directory in ("", "before", "after", "docs"):
            extra = self.root / directory / "extra"

            def add(records, digest):
                extra.touch()
                return sums(records, digest)

            with self.subTest(directory=directory), frozen_file_times(), patch.object(rc, "_sums", side_effect=add):
                with self.assertRaisesRegex(ValueError, "release directory changed during verification"):
                    rc.verify(self.root)
            extra.unlink()

    def test_fresh_descriptor(self):
        with patch.object(rc, "_payloads", return_value=dict(self.payload)), patch.object(os, "open", wraps=os.open) as opened:
            self.assertEqual(rc.build(self.work / "new"), self.digest)
        self.assertEqual(len([c for c in opened.call_args_list if c.args == (".", rc._DIR_FLAGS)
                              and "dir_fd" in c.kwargs]), 2 + len(rc.DIRECTORIES))

    def test_no_replace(self):
        out = self.work / "claimed"
        out.mkdir(mode=0o700)
        before = out.stat()
        with patch.object(rc, "_payloads", return_value=dict(self.payload)), self.assertRaisesRegex(ValueError, "OUTPUT_EXISTS"):
            rc.build(out)
        self.assertTrue(os.path.samestat(before, out.stat()))
        self.assertEqual(list(out.iterdir()), [])
        self.assertEqual(list(self.work.glob(".release-*")), [])

    def test_verify_before_rename(self):
        target = self.work / "aborted"
        with patch.object(rc, "_payloads", return_value=dict(self.payload)), patch.object(rc, "MANIFEST_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "manifest pin"):
                rc.build(target)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.work.glob(".release-*")), [])

    def test_publication_modes(self):
        target = self.work / "built"
        with patch.object(rc, "_payloads", return_value=dict(self.payload)):
            self.assertEqual(rc.build(target), self.digest)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
        for path in target.rglob("*"):
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(mode, 0o700 if path.is_dir() else 0o600)
            if path.is_file():
                self.assertEqual(path.stat().st_nlink, 1)
        self.assertEqual(rc.verify(target, self.digest), self.digest)


class EvidenceIntegrationTests(unittest.TestCase):
    def test_verified_demo_evidence_layout(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            before, after = demo.run_demo(Path(d))
        for name, data in (("before", before), ("after", after)):
            panels = evidence_png.layout(name, data)
            evidence_png.verify_layout(panels)
            self.assertTrue(panels)


_CASE = "tests.test_release_candidate.ReleaseCandidateTests.test_"
MUTATIONS = [("scripts/release_candidate", _CASE + method, old, new) for method, old, new in (
    ("closed_inventory", "set(os.listdir(fd)) == expected", "set(os.listdir(fd)) >= expected"),
    ("nested_directory_mode", "stat.S_IMODE(info.st_mode) == 0o700", "True"),
    ("directory_owner", "info.st_uid == os.geteuid() and ", ""),
    ("directory_symlinks", "fd = os.open(name, _DIR_FLAGS, dir_fd=root_fd)",
     "fd = os.open(name, os.O_DIRECTORY, dir_fd=root_fd)"),
    ("file_size_before_read", "_read_file(dirs[directory], name, limit)", "_read_file(dirs[directory], name, limit + 1)"),
    ("before_png_pin", 'records["before/before.png"]["sha256"] == BEFORE_PNG_SHA256', "True"),
    ("after_png_pin", 'records["after/after.png"]["sha256"] == AFTER_PNG_SHA256', "True"),
    ("manifest_records", "manifest == _manifest(records)", "True"),
    ("immutable_manifest_pin", "digest == MANIFEST_SHA256", "True"),
    ("unexpected_manifest_pin", "expected is None or digest == expected", "True"),
    ("sums", 'indexes["SHA256SUMS"] == _sums(records, digest)', "True"),
    ("recheck_names", "_same_snapshot(before, after)", "True"),
    ("fresh_descriptor", 'fresh = os.open(".", _DIR_FLAGS, dir_fd=fd)', "fresh = os.dup(fd)"),
    ("no_replace", "_rename_new(parent, temp, name)",
     "os.rename(temp, name, src_dir_fd=parent, dst_dir_fd=parent)"),
    ("verify_before_rename", "digest = _verify_fresh(stage)", "digest = MANIFEST_SHA256"),
)]

FORWARD_MUTATIONS = [("scripts/release_candidate", _CASE + method, old, new) for method, old, new in (
    ("same_size_overwrite_same_ctime_tick", "_fingerprint(after_data) == records[path]", "True"),
    ("same_size_overwrite_same_ctime_tick", "after_data == indexes[path]", "True"),
    ("late_entry_same_ctime_tick", "set(os.listdir(fresh)) == inventories[directory]", "True"),
    ("fresh_descriptor", 'fresh = os.open(".", _DIR_FLAGS, dir_fd=original)', "fresh = os.dup(original)"),
)]
