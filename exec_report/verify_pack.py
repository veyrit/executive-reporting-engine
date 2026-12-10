"""Verify a closed board-pack directory against its receipt and visible reports."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat

from . import policy as rules
from . import reconcile as finance
from .pdf_pack import pdf_page_count, verify_pdf_bytes
from .publish import _COUNTS, _DIR_FLAGS, _INPUTS, _fingerprint, _parent, _stat_fields
from .xlsx_pack import BPS_LIMIT, CENT_LIMIT, METADATA, _check_financials, verify_xlsx_bytes


class PackVerifyError(ValueError):
    """A pack's filesystem, receipt, policy or financial contract failed."""


_LIMITS = {"receipt.json": 65_536, "summary.json": 4_194_304,
           "executive-pack.xlsx": 16_777_216, "executive-pack.pdf": 16_777_216}
EXPECTED_PACK_FILES = frozenset(_LIMITS)
_ARTIFACTS = EXPECTED_PACK_FILES - {"receipt.json"}
_SHA = re.compile("[0-9a-f]{64}")
_AMOUNTS = {period + "_cents" for period in finance.COLUMNS}
_MEASURES = _AMOUNTS | {"polarity", "vs_prior", "vs_budget"}
_VARIANCE = {"delta_cents", "delta_bps", "direction"}
_ACCOUNT = {"account_code", "label", "category"}


def _require(condition, message):
    if not condition:
        raise PackVerifyError(message)


def _closed(obj, fields, name):
    _require(type(obj) is dict and obj.keys() == fields, f"invalid {name} fields")


def _same_snapshot(before, after):
    return (os.path.samestat(before, after) and _stat_fields(before) == _stat_fields(after)
            and before.st_ctime_ns == after.st_ctime_ns)


def _read_file(directory, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = os.fstat(fd)
        _require(stat.S_ISREG(before.st_mode) and before.st_uid == os.geteuid(), "owned regular file required")
        _require(stat.S_IMODE(before.st_mode) == 0o600 and before.st_nlink == 1, "invalid file mode or links")
        _require(before.st_size <= limit, "pack file exceeds byte limit")
        data = bytearray()
        while len(data) <= before.st_size:
            block = os.read(fd, min(65_536, before.st_size + 1 - len(data)))
            if not block:
                break
            data.extend(block)
        _require(len(data) == before.st_size, "pack file length changed")
        _require(_same_snapshot(before, os.fstat(fd)), "pack file changed during read")
        return bytes(data), before
    finally:
        os.close(fd)


@contextmanager
def _pack_files(path):
    # absolute() preserves symlink components for the descriptor walk.
    path = Path(path).absolute()
    with _parent(path) as (parent, name):
        fd = os.open(name, _DIR_FLAGS, dir_fd=parent)
    try:
        directory = os.fstat(fd)
        _require(directory.st_uid == os.geteuid() and stat.S_IMODE(directory.st_mode) == 0o700,
                 "pack directory must be owned and mode 0700")
        _require(set(os.listdir(fd)) == EXPECTED_PACK_FILES, "invalid pack inventory")
        data, snapshots = {}, {}
        for name, limit in _LIMITS.items():
            data[name], snapshots[name] = _read_file(fd, name, limit)
        yield data
        # A same-inode rewrite can preserve both length and timestamps. Reopen the
        # names, compare their actual bytes, then check the final directory view.
        fresh_fd = os.open(".", _DIR_FLAGS, dir_fd=fd)
        try:
            for name, before in snapshots.items():
                after_data, after_stat = _read_file(fresh_fd, name, _LIMITS[name])
                _require(_same_snapshot(before, after_stat) and after_data == data[name],
                         "pack file changed during verification")
            for name, before in snapshots.items():
                after = os.stat(name, dir_fd=fresh_fd, follow_symlinks=False)
                _require(_same_snapshot(before, after), "pack file changed during verification")
            _require(set(os.listdir(fresh_fd)) == EXPECTED_PACK_FILES, "pack directory changed during verification")
            _require(_same_snapshot(directory, os.fstat(fresh_fd)), "pack directory changed during verification")
        except FileNotFoundError as exc:
            raise PackVerifyError("pack directory changed during verification") from exc
        finally:
            os.close(fresh_fd)
        with _parent(path) as (parent, name):
            after = os.stat(name, dir_fd=parent, follow_symlinks=False)
            _require(_same_snapshot(directory, after), "pack directory changed during verification")
    finally:
        os.close(fd)


def _json(data):
    _require(not data.startswith(b"\xef\xbb\xbf") and b"\x00" not in data, "invalid pack JSON framing")
    return rules.strict_json(data.decode("utf-8"))


def _receipt(receipt, data):
    _closed(receipt, {"format_version", "counts", "inputs", "artifacts"}, "receipt")
    _require(type(receipt["format_version"]) is int and receipt["format_version"] == 1, "receipt version")
    counts = receipt["counts"]
    _closed(counts, _COUNTS, "counts")
    _require(all(type(v) is int and v >= 0 for v in counts.values()), "invalid count")
    _require(counts["ledger_rows"] >= 1 and counts["current_period_rows"] + counts["prior_period_rows"]
             == counts["ledger_rows"], "inconsistent ledger counts")
    inputs, artifacts = receipt["inputs"], receipt["artifacts"]
    _closed(inputs, set(_INPUTS), "inputs")
    _closed(artifacts, _ARTIFACTS, "artifacts")
    for meta in (*inputs.values(), *artifacts.values()):
        _closed(meta, {"bytes", "sha256"}, "fingerprint")
        _require(type(meta["bytes"]) is int and meta["bytes"] > 0
                 and rules.token(meta["sha256"], _SHA), "invalid fingerprint")
    for name, meta in artifacts.items():
        _require(meta == _fingerprint(data[name]), f"artifact fingerprint mismatch: {name}")


def _money(value):
    return type(value) is int and abs(value) <= CENT_LIMIT


def _bps(value):
    return value is None or (type(value) is int and abs(value) <= BPS_LIMIT)


def _variance_fields(variance, with_alert):
    _require(_money(variance["delta_cents"]) and _bps(variance["delta_bps"]), "invalid variance measure")
    _require(variance["direction"] in ("favorable", "unfavorable", "unchanged"), "invalid direction")
    if with_alert:
        _require(type(variance["material_alert"]) is bool, "invalid alert flag")


def _measure_row(row, fields):
    _closed(row, fields | _MEASURES, "financial row")
    _require(all(_money(row[key]) for key in _AMOUNTS), "invalid cent measure")
    _closed(row["vs_prior"], _VARIANCE, "prior variance")
    _closed(row["vs_budget"], _VARIANCE | {"material_alert"}, "budget variance")
    _variance_fields(row["vs_prior"], False)
    _variance_fields(row["vs_budget"], True)


def _statement(statement, dimension=None):
    fields = {"lines", "margins"}
    if dimension:
        fields.add(dimension)
    _closed(statement, fields, "statement")
    lines, margins = statement["lines"], statement["margins"]
    _require(type(lines) is list and len(lines) == len(finance.LINES), "invalid P&L lines")
    for row, code in zip(lines, finance.LINES, strict=True):
        _measure_row(row, {"code"})
        polarity = "cost" if code in finance.COSTS else "positive"
        _require(row["code"] == code and row["polarity"] == polarity, "invalid P&L identity")
    _closed(margins, set(finance.COLUMNS), "margins")
    for ratios in margins.values():
        _closed(ratios, {"gross_margin_bps", "operating_margin_bps"}, "margin measures")
        _require(all(_bps(v) for v in ratios.values()), "invalid margin bps")


def _summary(summary, counts):
    _closed(summary, set(METADATA) | {"format_version", "headline", "by_segment", "by_region",
                                      "by_account", "material_variances"}, "summary")
    _require(type(summary["format_version"]) is int and summary["format_version"] == 1, "summary version")
    _require(rules.token(summary["report_id"], rules.SLUG) and rules.safe_label(summary["title"], 96)
             and rules.token(summary["currency"], rules.CURRENCY) and rules.token(summary["policy_sha256"], _SHA),
             "invalid report metadata")
    mode, current, prior = summary["period_mode"], summary["current_period"], summary["prior_period"]
    _require(type(mode) is str and mode in rules.PERIODS and rules.token(current, rules.PERIODS[mode])
             and rules.token(prior, rules.PERIODS[mode]) and prior < current, "invalid reporting periods")
    _statement(summary["headline"])
    for dimension in ("segment", "region"):
        groups = summary["by_" + dimension]
        _require(type(groups) is list and 1 <= len(groups) <= 16, "invalid dimension count")
        for group in groups:
            _statement(group, dimension)
        rules._slugs([group[dimension] for group in groups])
    accounts = summary["by_account"]
    _require(type(accounts) is list and 1 <= len(accounts) <= 128, "invalid account count")
    for account in accounts:
        _measure_row(account, _ACCOUNT)
        polarity = "positive" if account["category"] == "gross_revenue" else "cost"
        _require(account["polarity"] == polarity, "invalid account polarity")
    rules._accounts([{key: account[key] for key in _ACCOUNT} for account in accounts])
    alerts = summary["material_variances"]
    _require(type(alerts) is list and len(alerts) == counts["material_variance_alerts"], "invalid alert count")
    for alert in alerts:
        _closed(alert, _VARIANCE | {"scope", "code", "material_alert"}, "material variance")
        _variance_fields(alert, True)
    _check_financials(summary)


def _bind_policy(policy, receipt, summary):
    _require(receipt["inputs"]["policy"] == {"bytes": policy.raw_bytes, "sha256": policy.raw_sha256},
             "policy source fingerprint mismatch")
    _require(all(summary[key] == getattr(policy, key) for key in METADATA), "policy metadata mismatch")
    statements = [summary["headline"]]
    for dimension in ("segment", "region"):
        groups = summary["by_" + dimension]
        _require(tuple(group[dimension] for group in groups) == getattr(policy, dimension + "s"),
                 "policy dimension mismatch")
        statements.extend(groups)
    accounts = summary["by_account"]
    _require([(a["account_code"], a["label"], a["category"]) for a in accounts] ==
             [(a.account_code, a.label, a.category) for a in policy.accounts.values()], "policy account mismatch")
    rows = [row for st in statements for row in st["lines"]]
    for row in [*rows, *accounts]:
        variance = row["vs_budget"]
        bps = variance["delta_bps"]
        expected = abs(variance["delta_cents"]) >= policy.variance_alert_cents or (
            bps is not None and abs(bps) >= policy.variance_alert_bps)
        _require(variance["material_alert"] == expected, "policy material alert mismatch")


def verify_pack_directory(pack_dir, policy_path=None) -> dict:
    """Verify the observed files and optionally bind them to the original policy."""
    try:
        with _pack_files(pack_dir) as data:
            receipt = _json(data["receipt.json"])
            _receipt(receipt, data)
            summary = _json(data["summary.json"])
            counts = receipt["counts"]
            _summary(summary, counts)
            if policy_path is not None:
                _bind_policy(rules.load_policy(policy_path), receipt, summary)
            verify_xlsx_bytes(data["executive-pack.xlsx"], expected_summary=summary)
            pdf = data["executive-pack.pdf"]
            verify_pdf_bytes(pdf, expected_summary=summary)
            actuals = {row["code"]: row["current_actual_cents"] for row in summary["headline"]["lines"]}
            artifacts = receipt["artifacts"]
            return {
                "artifacts_verified": len(artifacts), "current_net_revenue_cents": actuals["net_revenue"],
                "current_operating_income_cents": actuals["operating_income"],
                "material_variance_alerts": counts["material_variance_alerts"], "pdf_pages": pdf_page_count(pdf),
                "pdf_sha256": artifacts["executive-pack.pdf"]["sha256"], "policy_bound": policy_path is not None,
                "policy_sha256": summary["policy_sha256"], "receipt_sha256": _fingerprint(data["receipt.json"])["sha256"],
                "report_id": summary["report_id"], "summary_sha256": artifacts["summary.json"]["sha256"],
                "xlsx_sha256": artifacts["executive-pack.xlsx"]["sha256"],
            }
    except PackVerifyError:
        raise
    except OSError as exc:
        raise PackVerifyError("cannot safely read pack directory") from exc
    except ValueError as exc:
        raise PackVerifyError(str(exc)) from exc
