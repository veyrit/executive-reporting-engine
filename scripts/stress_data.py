"""Seeded journal inputs and an independent signed-coefficient accounting model."""
from collections import Counter
import csv
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import random
from typing import NamedTuple


SEED = 20261210
ROWS = 50_000
CATEGORIES = ("gross_revenue", "contra_revenue", "cogs", "operating_expense")
# Each statement line is a dot product with category balances in the order above.
WEIGHTS = {
    "gross_revenue": (1, 0, 0, 0), "contra_revenue": (0, 1, 0, 0),
    "net_revenue": (1, -1, 0, 0), "cogs": (0, 0, 1, 0),
    "gross_profit": (1, -1, -1, 0), "operating_expense": (0, 0, 0, 1),
    "operating_income": (1, -1, -1, -1),
}
PERIOD_COLUMNS = ("current_actual", "prior_actual", "current_budget")


class Entry(NamedTuple):
    entry_id: str
    period: str
    posted_date: str
    account: str
    segment: str
    region: str
    cents: int
    memo: str


class Target(NamedTuple):
    period: str
    account: str
    segment: str
    region: str
    cents: int


@dataclass
class History:
    policy: dict
    ledger: list[Entry]
    budget: list[Target]


def canonical_bytes(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=True, allow_nan=False).encode("ascii")


def amount(cents):
    return ("-" if cents < 0 else "") + f"{abs(cents) // 100}.{abs(cents) % 100:02d}"


def stress_policy():
    accounts = [
        ("sales", "Product sales", "gross_revenue"), ("service", "Service fees", "gross_revenue"),
        ("credits", "Customer credits", "contra_revenue"), ("materials", "Direct materials", "cogs"),
        ("freight", "Inbound freight", "cogs"), ("rent", "Facility rent", "operating_expense"),
        ("pilot", "Pilot program", "operating_expense"), ("rounding", "Clearing fees", "operating_expense"),
        ("reserve", "Unused reserve", "operating_expense"),
    ]
    return {
        "format_version": 1, "report_id": "q4-operations", "title": "Quarterly operating review",
        "currency": "USD", "period_mode": "quarterly", "current_period": "2026-Q4", "prior_period": "2026-Q3",
        "require_complete_budget": True, "variance_alert_bps": 500, "variance_alert_cents": 250_000,
        "limits": {"max_ledger_bytes": 33_554_432, "max_ledger_rows": 250_000,
                   "max_budget_bytes": 8_388_608, "max_budget_rows": 50_000},
        "segments": ["retail", "wholesale", "service", "future"], "regions": ["west", "central", "east"],
        "accounts": [{"account_code": code, "label": label, "category": cat} for code, label, cat in accounts],
    }


def generate_history(rows=ROWS):
    if type(rows) is not int or not 1 <= rows <= 250_000:
        raise ValueError("ledger row count must be between 1 and 250000")
    rng = random.Random(SEED)
    policy = stress_policy()
    current, prior = policy["current_period"], policy["prior_period"]
    entries = [
        Entry("j000001", current, "2026-10-01", "pilot", "retail", "west", 250_000, "Unbudgeted pilot"),
        Entry("j000002", current, "2026-10-31", "rounding", "retail", "east", 33, "Clearing fee"),
        Entry("j000003", prior, "2026-09-30", "rounding", "retail", "east", 32, "Prior fee"),
        Entry("j000004", current, "2026-11-15", "credits", "retail", "west", -1250, "Credit reversal"),
    ][:rows]
    # Typical posting sizes vary by account. The generated journal has unique,
    # chronological-period-qualified vouchers including signed credit corrections.
    ordinary = [(a["account_code"], bound) for a, bound in
                zip(policy["accounts"][:6], (325_000, 147_000, 9200, 112_000, 28_000, 53_000), strict=True)]
    for i in range(len(entries) + 1, rows + 1):
        period = rng.choice((current, prior))
        month = rng.randrange(10, 13) if period == current else rng.randrange(7, 10)
        date = f"2026-{month:02d}-{rng.randint(1, 28):02d}"
        account, bound = rng.choice(ordinary)
        cents = rng.randint(20, bound)
        reversal = rng.randrange(31) == 0
        entries.append(Entry(f"j{i:06d}", period, date, account, rng.choice(policy["segments"][:-1]),
                             rng.choice(policy["regions"]), -cents if reversal else cents,
                             "Journal reversal" if reversal else "Operating batch"))
    balances = Counter()
    for e in entries:
        if e.period == current:
            balances[e.account, e.segment, e.region] += e.cents
    budget = []
    for (account, segment, region), cents in sorted(balances.items()):
        if account == "pilot":
            target = 0
        elif account == "rounding":
            target = 32
        else:
            target = abs(cents) * rng.randint(86, 116) // 100
        budget.append(Target(current, account, segment, region, target))
    budget.append(Target(prior, "sales", "wholesale", "west", 1_200_000))
    return History(policy, entries, budget)


def write_history(directory, history):
    directory = Path(directory)
    policy, ledger, budget = (directory / name for name in ("policy.json", "ledger.csv", "budget.csv"))
    policy.write_bytes(canonical_bytes(history.policy) + b"\n")
    with ledger.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("entry_id", "period", "posted_date", "account_code", "segment", "region", "amount", "memo"))
        writer.writerows((*e[:6], amount(e.cents), e.memo) for e in history.ledger)
    with budget.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("period", "account_code", "segment", "region", "budget_amount"))
        writer.writerows((*t[:4], amount(t.cents)) for t in history.budget)
    return policy, ledger, budget


def write_stress_inputs(directory, rows=ROWS):
    return write_history(directory, generate_history(rows))


def basis_points(numerator, denominator):
    """Fraction implements exact rational nearest-integer rounding, ties to even."""
    return round(Fraction(10_000 * numerator, denominator)) if denominator > 0 else None


def reference_summary(history):
    spec = history.policy
    current_period = spec["current_period"]
    # Build three trial balances from the journal and the budget book separately.
    # Independent projections below filter those balances by account or dimension.
    books = [Counter(), Counter(), Counter()]
    for e in history.ledger:
        book = books[0] if e.period == current_period else books[1]
        book[e.account, e.segment, e.region] += e.cents
    for t in history.budget:
        if t.period == current_period:
            books[2][t.account, t.segment, t.region] += t.cents

    category = {a["account_code"]: a["category"] for a in spec["accounts"]}
    alerts = []

    def financial_row(scope, code, balances, cost):
        actual, prior, budget = balances
        result = {f"{k}_cents": v for k, v in zip(PERIOD_COLUMNS, balances, strict=True)}
        result["polarity"] = "cost" if cost else "positive"
        for name, base in (("vs_prior", prior), ("vs_budget", budget)):
            diff = actual - base
            benefit = -diff if cost else diff
            ratio = basis_points(diff, base)
            comparison = {"delta_cents": diff, "delta_bps": ratio,
                          "direction": "favorable" if benefit > 0 else "unfavorable" if benefit < 0 else "unchanged"}
            result[name] = comparison
            if name == "vs_budget":
                triggered = abs(diff) >= spec["variance_alert_cents"] or (
                    ratio is not None and abs(ratio) >= spec["variance_alert_bps"])
                comparison["material_alert"] = triggered
                if triggered:
                    alerts.append(dict(comparison, scope=scope, code=code))
        return result

    def statement(scope, *, segment=None, region=None):
        totals = {line: [] for line in WEIGHTS}
        margins = {}
        for col, book in zip(PERIOD_COLUMNS, books, strict=True):
            categories = Counter()
            for (account, seg, reg), cents in book.items():
                if (segment is None or seg == segment) and (region is None or reg == region):
                    categories[category[account]] += cents
            for code, weights in WEIGHTS.items():
                totals[code].append(sum(categories[key] * w for key, w in zip(CATEGORIES, weights, strict=True)))
            net = totals["net_revenue"][-1]
            margins[col] = {"gross_margin_bps": basis_points(totals["gross_profit"][-1], net),
                            "operating_margin_bps": basis_points(totals["operating_income"][-1], net)}
        lines = [dict(code=code, **financial_row(scope, code, values, code in CATEGORIES[1:]))
                 for code, values in totals.items()]
        return {"lines": lines, "margins": margins}

    metadata = ("format_version", "report_id", "title", "currency", "period_mode", "prior_period", "current_period")
    result = {key: spec[key] for key in metadata}
    result["policy_sha256"] = hashlib.sha256(canonical_bytes(spec)).hexdigest()
    result["headline"] = statement("headline")
    result["by_segment"] = [dict(segment=s, **statement("segment/" + s, segment=s)) for s in spec["segments"]]
    result["by_region"] = [dict(region=r, **statement("region/" + r, region=r)) for r in spec["regions"]]
    result["by_account"] = []
    for account in spec["accounts"]:
        code = account["account_code"]
        balances = [sum(v for (a, _, _), v in book.items() if a == code) for book in books]
        result["by_account"].append(dict(account, **financial_row("account", code, balances,
                                                                  category[code] != "gross_revenue")))
    result["material_variances"] = sorted(alerts, key=lambda v: (-abs(v["delta_cents"]), v["scope"], v["code"]))
    return result
