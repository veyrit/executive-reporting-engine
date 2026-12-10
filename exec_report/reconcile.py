"""Exact-cent P&L statements and independent cross-foot checks for the executive pack."""

from collections import defaultdict
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext


CATEGORIES = ("gross_revenue", "contra_revenue", "cogs", "operating_expense")
LINES = ("gross_revenue", "contra_revenue", "net_revenue", "cogs", "gross_profit",
         "operating_expense", "operating_income")
COSTS = ("contra_revenue", "cogs", "operating_expense")
COLUMNS = ("current_actual", "prior_actual", "current_budget")


class ReconciliationError(ValueError):
    """Budget coverage or a financial conservation check failed."""


def _basis_points(numerator, denominator):
    if denominator <= 0:
        return None
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        ratio = Decimal(numerator) * 10_000 / Decimal(denominator)
        return int(ratio.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _variance(actual, baseline, polarity):
    delta = actual - baseline
    if delta == 0:
        direction = "unchanged"
    else:
        favorable = delta > 0 if polarity == "positive" else delta < 0
        direction = "favorable" if favorable else "unfavorable"
    return {"delta_cents": delta, "delta_bps": _basis_points(delta, baseline), "direction": direction}


def _measures(amounts, polarity, policy):
    current, prior, budget = amounts
    vs_budget = _variance(current, budget, polarity)
    bps = vs_budget["delta_bps"]
    vs_budget["material_alert"] = (
        (bps is not None and abs(bps) >= policy.variance_alert_bps)
        or abs(vs_budget["delta_cents"]) >= policy.variance_alert_cents
    )
    return {
        "polarity": polarity, "current_actual_cents": current, "prior_actual_cents": prior,
        "current_budget_cents": budget, "vs_prior": _variance(current, prior, polarity),
        "vs_budget": vs_budget,
    }


def _waterfall(categories):
    net = categories["gross_revenue"] - categories["contra_revenue"]
    gross_profit = net - categories["cogs"]
    return {**categories, "net_revenue": net, "gross_profit": gross_profit,
            "operating_income": gross_profit - categories["operating_expense"]}


def _statement(categories, policy):
    columns = [_waterfall({code: categories[code][i] for code in CATEGORIES}) for i in range(3)]
    lines = []
    for code in LINES:
        polarity = "cost" if code in COSTS else "positive"
        lines.append({"code": code, **_measures([column[code] for column in columns], polarity, policy)})
    margins = {}
    for name, column in zip(COLUMNS, columns, strict=True):
        net = column["net_revenue"]
        margins[name] = {
            "gross_margin_bps": _basis_points(column["gross_profit"], net),
            "operating_margin_bps": _basis_points(column["operating_income"], net),
        }
    return {"lines": lines, "margins": margins}


def _checked_statement(statement):
    """Verify the published identities in each column, including both delta columns."""
    lines = statement["lines"]
    if tuple(line["code"] for line in lines) != LINES:
        raise ReconciliationError("CROSS_FOOT_MISMATCH: invalid P&L lines")
    values = {line["code"]: _cents_vector(line) for line in lines}
    for i in range(5):
        if (values["net_revenue"][i] != values["gross_revenue"][i] - values["contra_revenue"][i]
                or values["gross_profit"][i] != values["net_revenue"][i] - values["cogs"][i]
                or values["operating_income"][i] != values["gross_profit"][i] - values["operating_expense"][i]):
            raise ReconciliationError("CROSS_FOOT_MISMATCH: derived P&L identity")
    return values


def _cents_vector(row):
    return (row["current_actual_cents"], row["prior_actual_cents"], row["current_budget_cents"],
            row["vs_prior"]["delta_cents"], row["vs_budget"]["delta_cents"])


def _sum_vectors(vectors):
    totals = [0] * 5
    for vector in vectors:
        for i, value in enumerate(vector):
            totals[i] += value
    return tuple(totals)


def _verify_cross_foot(summary):
    headline = _checked_statement(summary["headline"])
    for dimension in ("by_segment", "by_region"):
        groups = [_checked_statement(statement) for statement in summary[dimension]]
        for code in LINES:
            if _sum_vectors(group[code] for group in groups) != headline[code]:
                raise ReconciliationError("CROSS_FOOT_MISMATCH: dimension totals")
    for category in CATEGORIES:
        accounts = (_cents_vector(row) for row in summary["by_account"] if row["category"] == category)
        if _sum_vectors(accounts) != headline[category]:
            raise ReconciliationError("CROSS_FOOT_MISMATCH: account totals")


def _new_categories():
    return {code: [0, 0, 0] for code in CATEGORIES}


def _aggregate_cells(policy, ledger_rows, budget_rows):
    """Retain explicit key presence separately from its net amount (which may be zero)."""
    cells = defaultdict(lambda: [0, 0, 0])
    current_keys = set()
    budget_keys = set()
    for row in ledger_rows:
        key = (row.account_code, row.segment, row.region)
        if row.period == policy.current_period:
            current_keys.add(key)
            cells[key][0] += row.amount_cents
        else:
            cells[key][1] += row.amount_cents
    for row in budget_rows:
        if row.period == policy.current_period:
            key = (row.account_code, row.segment, row.region)
            budget_keys.add(key)
            cells[key][2] += row.amount_cents
    if policy.require_complete_budget and not current_keys <= budget_keys:
        raise ReconciliationError("MISSING_BUDGET_TARGET: current ledger tuple lacks a budget")
    return cells


def _material_variances(summary):
    alerts = []

    def collect(scope, code, row):
        variance = row["vs_budget"]
        if variance["material_alert"]:
            alerts.append({"scope": scope, "code": code, **variance})

    for line in summary["headline"]["lines"]:
        collect("headline", line["code"], line)
    for dimension in ("segment", "region"):
        for statement in summary["by_" + dimension]:
            scope = f"{dimension}/{statement[dimension]}"
            for line in statement["lines"]:
                collect(scope, line["code"], line)
    for account in summary["by_account"]:
        collect("account", account["account_code"], account)
    return sorted(alerts, key=lambda row: (-abs(row["delta_cents"]), row["scope"], row["code"]))


def reconcile(policy, ledger_rows, budget_rows):
    cells = _aggregate_cells(policy, ledger_rows, budget_rows)
    headline = _new_categories()
    segments = {segment: _new_categories() for segment in policy.segments}
    regions = {region: _new_categories() for region in policy.regions}
    accounts = {code: [0, 0, 0] for code in policy.accounts}
    for (code, segment, region), amounts in cells.items():
        category = policy.accounts[code].category
        for totals in (headline[category], segments[segment][category], regions[region][category], accounts[code]):
            for i, amount in enumerate(amounts):
                totals[i] += amount
    by_account = []
    for code, account in policy.accounts.items():
        polarity = "positive" if account.category == "gross_revenue" else "cost"
        by_account.append({"account_code": code, "label": account.label, "category": account.category,
                           **_measures(accounts[code], polarity, policy)})
    summary = {
        "format_version": 1, "report_id": policy.report_id, "title": policy.title,
        "currency": policy.currency, "period_mode": policy.period_mode, "current_period": policy.current_period,
        "prior_period": policy.prior_period, "policy_sha256": policy.policy_sha256,
        "headline": _statement(headline, policy),
        "by_segment": [{"segment": name, **_statement(values, policy)} for name, values in segments.items()],
        "by_region": [{"region": name, **_statement(values, policy)} for name, values in regions.items()],
        "by_account": by_account,
    }
    _verify_cross_foot(summary)
    summary["material_variances"] = _material_variances(summary)
    return summary
