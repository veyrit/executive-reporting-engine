"""Typed, bounded CSV ingestion for financial actuals and budget targets."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date

from .policy import PolicyError, display_characters, formula_prefix, read_regular

LEDGER_HEADER = ("entry_id", "period", "posted_date", "account_code", "segment", "region", "amount", "memo")
BUDGET_HEADER = ("period", "account_code", "segment", "region", "budget_amount")
ENTRY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MONEY = re.compile(r"-?(0|[1-9][0-9]{0,12})\.([0-9]{2})")

# No column permits an embedded newline. Check quote boundaries and column count
# on each physical record before handing it to the CSV reader for unescaping.
_FIELD = r'(?:[^",\r\n]*+|"(?:[^"\r\n]++|"")*+")'
FRAMING = {header: re.compile(_FIELD + rf"(?:,{_FIELD}){{{len(header)-1}}}(?:\r\n|\r|\n)?")
           for header in (LEDGER_HEADER, BUDGET_HEADER)}


class LedgerError(ValueError):
    def __init__(self, error_code, message):
        self.error_code = error_code
        super().__init__(f"{error_code}: {message}")


@dataclass(frozen=True, slots=True)
class LedgerRow:
    entry_id: str
    period: str
    posted_date: str
    account_code: str
    segment: str
    region: str
    amount_cents: int
    memo: str


@dataclass(frozen=True, slots=True)
class BudgetRow:
    period: str
    account_code: str
    segment: str
    region: str
    amount_cents: int


@dataclass(frozen=True, slots=True)
class CSVInput[T]:
    rows: tuple[T, ...]
    raw_bytes: int
    raw_sha256: str


def parse_cents(text):
    match = MONEY.fullmatch(text) if type(text) is str else None
    if match is None or text == "-0.00":
        raise LedgerError("INVALID_AMOUNT", "expected a canonical signed amount with two decimal places")
    cents = int(match[1]) * 100 + int(match[2])
    return -cents if text.startswith("-") else cents


def _records(text, header, row_limit):
    framing = FRAMING[header]
    with io.StringIO(text, newline="") as stream:
        def checked_lines():
            for line in stream:
                if framing.fullmatch(line) is None:
                    raise LedgerError("INVALID_CSV", "invalid column count or quote framing")
                yield line

        reader = csv.reader(checked_lines(), strict=True)
        try:
            if tuple(next(reader, ())) != header:
                raise LedgerError("INVALID_HEADER", "expected the declared CSV header")
            for count, fields in enumerate(reader, 1):
                if count > row_limit:
                    raise LedgerError("ROW_LIMIT", "CSV row limit exceeded")
                yield fields
        except csv.Error as exc:
            raise LedgerError("INVALID_CSV", "invalid CSV field") from exc


def _read(path, limit):
    try:
        raw, digest = read_regular(path, limit)
    except PolicyError as exc:
        raise LedgerError("INVALID_CSV_INPUT", str(exc)) from exc
    try:
        return raw.decode("utf-8"), len(raw), digest
    except UnicodeDecodeError as exc:
        raise LedgerError("INVALID_UTF8", "invalid CSV UTF-8") from exc


def _dimensions(policy, period, account, segment, region):
    if period not in (policy.prior_period, policy.current_period):
        raise LedgerError("OUT_OF_SCOPE_PERIOD", "period outside reporting window")
    if account not in policy.accounts:
        raise LedgerError("UNKNOWN_ACCOUNT", "unrecognized account code")
    if segment not in policy.segments:
        raise LedgerError("UNKNOWN_SEGMENT", "unrecognized segment")
    if region not in policy.regions:
        raise LedgerError("UNKNOWN_REGION", "unrecognized region")


def _posted_date(text, mode, period):
    if DATE.fullmatch(text) is None:
        raise LedgerError("INVALID_DATE", "posted date requires YYYY-MM-DD")
    try:
        posted = date.fromisoformat(text)
    except ValueError as exc:
        raise LedgerError("INVALID_DATE", "invalid calendar date") from exc
    expected = text[:7] if mode == "monthly" else f"{posted.year:04d}-Q{(posted.month - 1) // 3 + 1}"
    if expected != period:
        raise LedgerError("PERIOD_DATE_MISMATCH", "posted date outside row period")


def load_ledger(path, policy):
    text, size, digest = _read(path, policy.limits.max_ledger_bytes)
    rows = []
    ids = set()
    for fields in _records(text, LEDGER_HEADER, policy.limits.max_ledger_rows):
        entry_id, period, posted, account, segment, region, amount, memo = fields
        if ENTRY_ID.fullmatch(entry_id) is None:
            raise LedgerError("INVALID_ENTRY_ID", "invalid entry identifier")
        if entry_id in ids:
            raise LedgerError("DUPLICATE_ENTRY_ID", "entry identifier already present")
        ids.add(entry_id)
        _dimensions(policy, period, account, segment, region)
        _posted_date(posted, policy.period_mode, period)
        if formula_prefix(memo):
            raise LedgerError("FORMULA_INJECTION_RISK", "unsafe memo prefix")
        if len(memo) > 120 or not display_characters(memo):
            raise LedgerError("INVALID_MEMO", "invalid memo length or characters")
        rows.append(LedgerRow(entry_id, period, posted, account, segment, region, parse_cents(amount), memo))
    if not rows:
        raise LedgerError("EMPTY_LEDGER", "ledger requires at least one entry")
    return CSVInput(tuple(rows), size, digest)


def load_budget(path, policy):
    text, size, digest = _read(path, policy.limits.max_budget_bytes)
    rows = []
    keys = set()
    for fields in _records(text, BUDGET_HEADER, policy.limits.max_budget_rows):
        period, account, segment, region, amount = fields
        _dimensions(policy, period, account, segment, region)
        key = (period, account, segment, region)
        if key in keys:
            raise LedgerError("DUPLICATE_BUDGET_KEY", "budget target already present")
        keys.add(key)
        rows.append(BudgetRow(period, account, segment, region, parse_cents(amount)))
    return CSVInput(tuple(rows), size, digest)
