"""Publish verified report artifacts and their receipt in one directory rename."""

import ctypes
from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
import platform
import secrets
import shutil
import stat

from .policy import canonical, read_regular


class PublishError(ValueError):
    """A pack could not be verified or published."""


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
_REPORT_STEMS = {"executive-pack.xlsx": "xlsx", "executive-pack.pdf": "pdf"}
_INPUTS = ("policy", "ledger", "budget")
_COUNTS = {"ledger_rows", "current_period_rows", "prior_period_rows", "budget_rows",
           "material_variance_alerts"}


@contextmanager
def _parent(path):
    path = Path(path)
    if path.name in ("", ".", ".."):
        raise PublishError("INVALID_OUTPUT: a destination name is required")
    fd = os.open(path.anchor or ".", _DIR_FLAGS)
    try:
        for part in path.parent.parts:
            if part == path.anchor:
                continue
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, path.name
    finally:
        os.close(fd)


def _fingerprint(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _write_file(directory, name, data):
    fd = os.open(name, _WRITE_FLAGS, 0o600, dir_fd=directory)
    try:
        os.fchmod(fd, 0o600)
        remaining = memoryview(data)
        while remaining:
            n = os.write(fd, remaining)
            if n == 0:
                raise PublishError("OUTPUT_IO_ERROR: incomplete staging write")
            remaining = remaining[n:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _check_inputs(sources):
    for name in _INPUTS:
        path, length, digest, limit = sources[name]
        try:
            data, current_digest = read_regular(path, limit)
        except (OSError, ValueError) as exc:
            raise PublishError(f"SOURCE_CHANGED: could not re-read {name}") from exc
        if len(data) != length or current_digest != digest:
            raise PublishError(f"SOURCE_CHANGED: {name} changed during reconciliation")


def _stat_fields(info):
    return (info.st_mode, info.st_uid, info.st_gid, info.st_nlink, info.st_size, info.st_mtime_ns)


def _same_staging_snapshot(before, after):
    return (os.path.samestat(before, after) and _stat_fields(before) == _stat_fields(after)
            and before.st_ctime_ns == after.st_ctime_ns)


def _verify_file(directory, name, expected):
    fd = os.open(name, _READ_FLAGS, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise PublishError("INVALID_STAGING_FILE: owned regular file required")
        if stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise PublishError("INVALID_STAGING_FILE: mode 0600 and one link required")
        size = expected["bytes"]
        if info.st_size != size:
            raise PublishError("INVALID_STAGING_FILE: byte count differs")
        digest = hashlib.sha256()
        total = 0
        while total <= size:
            block = os.read(fd, min(65_536, size + 1 - total))
            if not block:
                break
            digest.update(block)
            total += len(block)
        if total != size or digest.hexdigest() != expected["sha256"]:
            raise PublishError("INVALID_STAGING_FILE: content differs")
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if not _same_staging_snapshot(info, current):
            raise PublishError("INVALID_STAGING_FILE: file changed during verification")
    finally:
        os.close(fd)


def _verify_stage(stage, expected):
    fresh = os.open(".", _DIR_FLAGS, dir_fd=stage)
    try:
        info = os.fstat(fresh)
        if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
            raise PublishError("INVALID_STAGING_DIRECTORY: owned mode 0700 directory required")
        if set(os.listdir(fresh)) != set(expected):
            raise PublishError("INVALID_STAGING_INVENTORY: unexpected directory contents")
        for name, fingerprint in expected.items():
            _verify_file(fresh, name, fingerprint)
        final_fd = os.open(".", _DIR_FLAGS, dir_fd=fresh)
        try:
            if set(os.listdir(final_fd)) != expected.keys():
                raise PublishError("INVALID_STAGING_INVENTORY: directory contents changed during verification")
            if not _same_staging_snapshot(info, os.fstat(final_fd)):
                raise PublishError("INVALID_STAGING_DIRECTORY: directory changed during verification")
        finally:
            os.close(final_fd)
    finally:
        os.close(fresh)


def _rename_new(parent, stage_name, out_name):
    number = {"x86_64": 316, "aarch64": 276}.get(platform.machine())
    if platform.system() != "Linux" or number is None:
        raise PublishError("PUBLISH_UNAVAILABLE: renameat2 requires Linux x86_64 or aarch64")
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    syscall.restype = ctypes.c_long
    syscall.argtypes = (ctypes.c_long, ctypes.c_int, ctypes.c_char_p,
                        ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename_noreplace = 1
    if syscall(number, parent, os.fsencode(stage_name), parent, os.fsencode(out_name),
               rename_noreplace) != 0:
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise PublishError("OUTPUT_EXISTS: destination already exists")
        raise OSError(error, os.strerror(error))


def _still_named(parent, name, original):
    try:
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(original, current)


def _stage_and_publish(parent, out_name, entries, expected, sources):
    stage_name = ".stage-" + secrets.token_hex(12)
    os.mkdir(stage_name, 0o700, dir_fd=parent)
    created = os.stat(stage_name, dir_fd=parent, follow_symlinks=False)
    cleanup_name = stage_name
    try:
        stage = os.open(stage_name, _DIR_FLAGS, dir_fd=parent)
        try:
            if not os.path.samestat(created, os.fstat(stage)):
                raise PublishError("INVALID_STAGING_DIRECTORY: staging name was replaced")
            os.fchmod(stage, 0o700)
            for name, content in entries.items():
                _write_file(stage, name, content)
            _check_inputs(sources)
            _verify_stage(stage, expected)
            os.fsync(stage)
            if not _still_named(parent, stage_name, created):
                raise PublishError("INVALID_STAGING_DIRECTORY: staging name was replaced")
            _rename_new(parent, stage_name, out_name)
            cleanup_name = out_name
            os.fsync(parent)
            cleanup_name = None
        finally:
            os.close(stage)
    finally:
        if cleanup_name is not None and _still_named(parent, cleanup_name, created):
            shutil.rmtree(cleanup_name, dir_fd=parent)


def publish_directory(out, summary, sources, counts, *, extra_artifacts=None):
    """Bind exact input and output bytes to a receipt and publish without replacement."""
    if set(sources) != set(_INPUTS) or set(counts) != _COUNTS:
        raise PublishError("INVALID_RECEIPT: unexpected input or count fields")
    if any(type(count) is not int or count < 0 for count in counts.values()):
        raise PublishError("INVALID_RECEIPT: counts must be nonnegative integers")

    summary_bytes = (canonical(summary) + "\n").encode("ascii")
    entries = {"summary.json": summary_bytes}
    digest_keys = {"summary_sha256": "summary.json", "receipt_sha256": "receipt.json"}
    if extra_artifacts is not None:
        for name, data in extra_artifacts.items():
            if (not isinstance(name, str) or not name or name in (".", "..")
                    or Path(name).name != name or "\\" in name or "\x00" in name):
                raise PublishError("INVALID_ARTIFACT: single filename required")
            if name in ("summary.json", "receipt.json"):
                raise PublishError("INVALID_ARTIFACT: reserved filename")
            if not isinstance(data, bytes):
                raise PublishError("INVALID_ARTIFACT: bytes required")
            stem = _REPORT_STEMS.get(name, Path(name).stem.replace("-", "_"))
            key = f"{stem}_sha256"
            if key in digest_keys:
                raise PublishError("INVALID_ARTIFACT: ambiguous digest key")
            entries[name] = data
            digest_keys[key] = name
    artifacts = {name: _fingerprint(data) for name, data in entries.items()}
    receipt = {
        "format_version": 1,
        "counts": counts,
        "inputs": {name: {"bytes": sources[name][1], "sha256": sources[name][2]}
                   for name in _INPUTS},
        "artifacts": artifacts,
    }
    receipt_bytes = (canonical(receipt) + "\n").encode("ascii")
    entries["receipt.json"] = receipt_bytes
    expected = {**artifacts, "receipt.json": _fingerprint(receipt_bytes)}
    try:
        with _parent(out) as (parent, name):
            _stage_and_publish(parent, name, entries, expected, sources)
    except OSError as exc:
        raise PublishError("OUTPUT_IO_ERROR: could not stage or publish report") from exc
    return {key: expected[name]["sha256"] for key, name in digest_keys.items()}
