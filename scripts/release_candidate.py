"""Build and verify the pinned source-release evidence in a private directory."""

import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from exec_report.policy import canonical
from exec_report.publish import _DIR_FLAGS, _fingerprint, _parent, _rename_new, _still_named, _write_file
from exec_report.verify_pack import _read_file, _same_snapshot
from scripts import architecture, build_wheel, demo, evidence_png

MANIFEST_SHA256 = "d1a41e8725ad1fc7c0c4b553a151c89ada1ee66631a41b9ca60eaeaef1d810f7"
BEFORE_PNG_SHA256 = "b3e2fb57857ffcf692a99b2599204e0daa99fedd40e411805e6448aedf2b953e"
AFTER_PNG_SHA256 = "75b854f111d47802c60b51a570d639599eb6d7603456f5d076276bd0f7cbe310"
DIRECTORIES = ("docs", "before", "after")
PAYLOAD_LIMITS = {
    build_wheel.FILENAME: 1_048_576,
    "docs/architecture.svg": 131_072,
    "before/evidence.json": 65_536, "before/before.png": 3_145_728,
    "after/evidence.json": 65_536, "after/after.png": 3_145_728,
}
FILE_LIMITS = {**PAYLOAD_LIMITS, "manifest.json": 16_384, "SHA256SUMS": 4096}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _json_bytes(value):
    return (canonical(value) + "\n").encode("ascii")


def _manifest(records):
    return _json_bytes({"format_version": 1, "artifacts": records})


def _sums(records, manifest_digest):
    hashes = {name: record["sha256"] for name, record in records.items()}
    hashes["manifest.json"] = manifest_digest
    return "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes)).encode("ascii")


def _payloads():
    with tempfile.TemporaryDirectory(prefix="board-release-", dir="/tmp") as private:
        work = Path(private)
        wheel = work / build_wheel.build_wheel(work)
        before, after = demo.run_demo(work)
        diagram = architecture.render()
        architecture.verify(diagram)
        _require(diagram == (ROOT / "docs/architecture.svg").read_bytes(), "architecture drawing differs from source")
        return {build_wheel.FILENAME: wheel.read_bytes(), "docs/architecture.svg": diagram,
                "before/evidence.json": _json_bytes(before), "before/before.png": evidence_png.render("before", before),
                "after/evidence.json": _json_bytes(after), "after/after.png": evidence_png.render("after", after)}


def _directory_info(fd):
    info = os.fstat(fd)
    _require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700, "owned mode 0700 directory required")
    return info


def _inventory(fd, expected):
    _require(set(os.listdir(fd)) == expected, "release directory inventory differs")


def verify_tree(root_fd, expected=None):
    """Read only allowlisted names and bind each observed inode to its final name."""
    with ExitStack() as opened:
        root_info = _directory_info(root_fd)
        inventories = {"": {build_wheel.FILENAME, "manifest.json", "SHA256SUMS", *DIRECTORIES}}
        _inventory(root_fd, inventories[""])
        dirs = {"": root_fd}
        snapshots = {}
        for name in DIRECTORIES:
            fd = os.open(name, _DIR_FLAGS, dir_fd=root_fd)
            opened.callback(os.close, fd)
            snapshots[root_fd, name] = _directory_info(fd)
            inventories[name] = {path.split("/")[1] for path in PAYLOAD_LIMITS if path.startswith(name + "/")}
            _inventory(fd, inventories[name])
            dirs[name] = fd

        records, indexes = {}, {}
        for path, limit in FILE_LIMITS.items():
            directory, _, name = path.rpartition("/")
            data, before = _read_file(dirs[directory], name, limit)
            snapshots[dirs[directory], name] = before
            if path in PAYLOAD_LIMITS:
                records[path] = _fingerprint(data)
            else:
                indexes[path] = data

        _require(records["before/before.png"]["sha256"] == BEFORE_PNG_SHA256, "before PNG pin mismatch")
        _require(records["after/after.png"]["sha256"] == AFTER_PNG_SHA256, "after PNG pin mismatch")
        manifest = indexes["manifest.json"]
        _require(manifest == _manifest(records), "manifest differs from observed files")
        digest = hashlib.sha256(manifest).hexdigest()
        _require(digest == MANIFEST_SHA256, "release manifest pin mismatch")
        _require(expected is None or digest == expected, "requested manifest pin mismatch")
        _require(indexes["SHA256SUMS"] == _sums(records, digest), "SHA256SUMS differs")

        fresh_dirs = {}
        for directory, original in dirs.items():
            fresh = os.open(".", _DIR_FLAGS, dir_fd=original)
            opened.callback(os.close, fresh)
            fresh_dirs[directory] = fresh

        # Same-tick writes can leave both timestamps and the file size unchanged.
        file_changed = "release file or directory changed during verification"
        directory_changed = "release directory changed during verification"
        for path, limit in FILE_LIMITS.items():
            directory, _, name = path.rpartition("/")
            try:
                after_data, after_stat = _read_file(fresh_dirs[directory], name, limit)
            except FileNotFoundError as exc:
                raise ValueError(directory_changed) from exc
            except (OSError, ValueError) as exc:
                raise ValueError(file_changed) from exc
            file_before = snapshots[dirs[directory], name]
            if path in records:
                same_bytes = _fingerprint(after_data) == records[path]
            else:
                same_bytes = after_data == indexes[path]
            _require(_same_snapshot(file_before, after_stat) and same_bytes, file_changed)

        for directory, fresh in fresh_dirs.items():
            _require(set(os.listdir(fresh)) == inventories[directory], directory_changed)
        for (parent_fd, name), before in snapshots.items():
            try:
                after = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError as exc:
                raise ValueError(directory_changed) from exc
            _require(_same_snapshot(before, after), file_changed)
        _require(_same_snapshot(root_info, os.fstat(fresh_dirs[""])), directory_changed)
    return digest


def _verify_fresh(fd, expected=None):
    fresh = os.open(".", _DIR_FLAGS, dir_fd=fd)
    try:
        return verify_tree(fresh, expected)
    finally:
        os.close(fresh)


def verify(path, manifest_sha256=None):
    path = Path(path).absolute()
    with _parent(path) as (parent, name):
        fd = os.open(name, _DIR_FLAGS, dir_fd=parent)
    try:
        before = os.fstat(fd)
        digest = _verify_fresh(fd, manifest_sha256)
        with _parent(path) as (parent, name):
            _require(_same_snapshot(before, os.stat(name, dir_fd=parent, follow_symlinks=False)),
                     "release directory name changed")
        return digest
    finally:
        os.close(fd)


def _write_stage(stage, files):
    with ExitStack() as opened:
        dirs = {"": stage}
        for name in DIRECTORIES:
            os.mkdir(name, 0o700, dir_fd=stage)
            fd = os.open(name, _DIR_FLAGS, dir_fd=stage)
            opened.callback(os.close, fd)
            os.fchmod(fd, 0o700)
            dirs[name] = fd
        for path, data in files.items():
            directory, _, name = path.rpartition("/")
            _write_file(dirs[directory], name, data)
        for name in DIRECTORIES:
            os.fsync(dirs[name])
        os.fsync(stage)


def build(out):
    files = _payloads()
    _require(files.keys() == PAYLOAD_LIMITS.keys(), "invalid release payload inventory")
    records = {name: _fingerprint(data) for name, data in files.items()}
    files["manifest.json"] = _manifest(records)
    files["SHA256SUMS"] = _sums(records, hashlib.sha256(files["manifest.json"]).hexdigest())

    with _parent(out) as (parent, name):
        temp = ".release-" + secrets.token_hex(12)
        os.mkdir(temp, 0o700, dir_fd=parent)
        created = os.stat(temp, dir_fd=parent, follow_symlinks=False)
        cleanup = temp
        try:
            stage = os.open(temp, _DIR_FLAGS, dir_fd=parent)
            try:
                _require(os.path.samestat(created, os.fstat(stage)), "release stage replaced")
                os.fchmod(stage, 0o700)
                _write_stage(stage, files)
                digest = _verify_fresh(stage)
                _require(_still_named(parent, temp, created), "release stage name changed")
                _rename_new(parent, temp, name)
                cleanup = name
                os.fsync(parent)
                cleanup = None
                return digest
            finally:
                os.close(stage)
        finally:
            if cleanup is not None and _still_named(parent, cleanup, created):
                shutil.rmtree(cleanup, dir_fd=parent)


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path)
    action.add_argument("--verify", type=Path)
    parser.add_argument("--manifest-sha256")
    args = parser.parse_args(argv)
    if args.out is not None and args.manifest_sha256 is not None:
        parser.error("--manifest-sha256 requires --verify")
    try:
        if args.out is not None:
            print(f"RELEASE BUILT manifest_sha256={build(args.out)}")
        else:
            print(f"RELEASE VERIFIED manifest_sha256={verify(args.verify, args.manifest_sha256)}")
    except (OSError, ValueError) as exc:
        print(f"release candidate: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
