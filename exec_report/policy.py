"""Reporting policy admission and shared deterministic input primitives."""

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass

POLICY_MAX_BYTES = 256 * 1024
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
CURRENCY = re.compile(r"[A-Z]{3}")
PERIODS = {
    "monthly": re.compile(r"20[0-9]{2}-(?:0[1-9]|1[0-2])"),
    "quarterly": re.compile(r"20[0-9]{2}-Q[1-4]"),
}
CATEGORIES = ("gross_revenue", "contra_revenue", "cogs", "operating_expense")
LIMIT_MAXIMA = {
    "max_ledger_bytes": 33_554_432, "max_ledger_rows": 250_000,
    "max_budget_bytes": 8_388_608, "max_budget_rows": 50_000,
}
ROOT_KEYS = {
    "format_version", "report_id", "title", "currency", "period_mode", "current_period",
    "prior_period", "require_complete_budget", "variance_alert_bps", "variance_alert_cents",
    "limits", "segments", "regions", "accounts",
}


class PolicyError(ValueError):
    """Invalid policy or unsafe input file."""


@dataclass(frozen=True, slots=True)
class AccountSpec:
    account_code: str
    label: str
    category: str


@dataclass(frozen=True, slots=True)
class Limits:
    max_ledger_bytes: int
    max_ledger_rows: int
    max_budget_bytes: int
    max_budget_rows: int


@dataclass(frozen=True, slots=True)
class Policy:
    report_id: str
    title: str
    currency: str
    period_mode: str
    current_period: str
    prior_period: str
    require_complete_budget: bool
    variance_alert_bps: int
    variance_alert_cents: int
    limits: Limits
    segments: tuple[str, ...]
    regions: tuple[str, ...]
    accounts: dict[str, AccountSpec]
    policy_sha256: str
    raw_bytes: int
    raw_sha256: str


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def read_regular(path, limit):
    """Read a bounded snapshot through a nonblocking, non-following file descriptor."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise PolicyError("input must be a regular file")
            if info.st_size > limit:
                raise PolicyError("input exceeds byte limit")
            raw = bytearray()
            while len(raw) <= limit:
                chunk = os.read(fd, min(65536, limit + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            if len(raw) > limit:
                raise PolicyError("input exceeds byte limit")
        finally:
            os.close(fd)
    except OSError as exc:
        raise PolicyError("cannot read input file") from exc
    if raw.startswith(b"\xef\xbb\xbf") or b"\x00" in raw:
        raise PolicyError("invalid input framing")
    return bytes(raw), hashlib.sha256(raw).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PolicyError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_number(_):
    raise PolicyError("JSON numbers must be integers")


def _check_depth(node, depth):
    if type(node) not in (list, dict):
        return
    if depth > 16:
        raise PolicyError("JSON nesting exceeds 16 containers")
    for child in node.values() if type(node) is dict else node:
        _check_depth(child, depth + 1)


def strict_json(text):
    try:
        value = json.loads(text, object_pairs_hook=_object, parse_float=_invalid_number,
                           parse_constant=_invalid_number)
    except PolicyError:
        raise
    except (ValueError, RecursionError) as exc:
        raise PolicyError("invalid JSON document") from exc
    _check_depth(value, 1)
    return value


def token(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def display_characters(text):
    return all(ord(c) >= 0x20 and ord(c) != 0x7F and not 0xD800 <= ord(c) <= 0xDFFF
               and not 0xFDD0 <= ord(c) <= 0xFDEF and (ord(c) & 0xFFFF) not in (0xFFFE, 0xFFFF)
               for c in text)


def formula_prefix(text):
    return text.lstrip().startswith(("=", "+", "-", "@"))


def safe_label(text, max_len):
    return (type(text) is str and 1 <= len(text) <= max_len and text == text.strip()
            and not formula_prefix(text) and display_characters(text))


def _closed(obj, keys):
    if type(obj) is not dict or obj.keys() != keys:
        raise PolicyError("missing or unknown policy fields")


def _integer(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise PolicyError("policy integer outside allowed range")
    return value


def _slugs(values):
    if type(values) is not list or not 1 <= len(values) <= 16:
        raise PolicyError("invalid dimension list")
    if not all(token(v, SLUG) for v in values) or len(set(values)) != len(values):
        raise PolicyError("invalid or duplicate dimension")
    return tuple(values)


def _accounts(values):
    if type(values) is not list or not 1 <= len(values) <= 128:
        raise PolicyError("invalid account list")
    accounts = {}
    for item in values:
        _closed(item, {"account_code", "label", "category"})
        code = item["account_code"]
        if not token(code, SLUG) or code in accounts:
            raise PolicyError("invalid or duplicate account code")
        if not safe_label(item["label"], 64) or item["category"] not in CATEGORIES:
            raise PolicyError("invalid account label or category")
        accounts[code] = AccountSpec(**item)
    if not any(a.category == "gross_revenue" for a in accounts.values()):
        raise PolicyError("at least one gross revenue account required")
    return accounts


def load_policy(path):
    raw, raw_sha256 = read_regular(path, POLICY_MAX_BYTES)
    try:
        obj = strict_json(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise PolicyError("invalid policy UTF-8") from exc
    _closed(obj, ROOT_KEYS)
    _integer(obj["format_version"], 1)
    if not token(obj["report_id"], SLUG) or not token(obj["currency"], CURRENCY):
        raise PolicyError("invalid report ID or currency")
    if not safe_label(obj["title"], 96):
        raise PolicyError("invalid report title")
    mode, current, prior = obj["period_mode"], obj["current_period"], obj["prior_period"]
    if type(mode) is not str or mode not in PERIODS:
        raise PolicyError("invalid period mode")
    if not token(current, PERIODS[mode]) or not token(prior, PERIODS[mode]) or prior >= current:
        raise PolicyError("invalid reporting periods")
    if type(obj["require_complete_budget"]) is not bool:
        raise PolicyError("require_complete_budget must be boolean")
    bps = _integer(obj["variance_alert_bps"], 100_000)
    cents = _integer(obj["variance_alert_cents"], 10**15)
    limits = obj["limits"]
    _closed(limits, LIMIT_MAXIMA.keys())
    checked_limits = Limits(**{key: _integer(limits[key], high) for key, high in LIMIT_MAXIMA.items()})
    return Policy(
        obj["report_id"], obj["title"], obj["currency"], mode, current, prior,
        obj["require_complete_budget"], bps, cents, checked_limits, _slugs(obj["segments"]),
        _slugs(obj["regions"]), _accounts(obj["accounts"]), hashlib.sha256(canonical(obj).encode("ascii")).hexdigest(),
        len(raw), raw_sha256,
    )
