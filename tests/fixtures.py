"""Small two-period financial statements used by the CLI and wheel gates."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from unittest.mock import patch


def policy_obj():
    return {
        "format_version": 1, "report_id": "board", "title": "Quarterly operating review",
        "currency": "USD", "period_mode": "quarterly", "current_period": "2026-Q4",
        "prior_period": "2026-Q3", "require_complete_budget": True,
        "variance_alert_bps": 500, "variance_alert_cents": 15000,
        "limits": {"max_ledger_bytes": 32768, "max_ledger_rows": 100,
                   "max_budget_bytes": 32768, "max_budget_rows": 100},
        "segments": ["retail", "enterprise"], "regions": ["west", "east"],
        "accounts": [{"account_code": code, "label": label, "category": category}
                     for code, label, category in (
                         ("sales", "Product sales", "gross_revenue"),
                         ("returns", "Returns", "contra_revenue"),
                         ("materials", "Direct materials", "cogs"),
                         ("admin", "Administration", "operating_expense"),
                     )],
    }


def ledger_text():
    return """entry_id,period,posted_date,account_code,segment,region,amount,memo
q4-1,2026-Q4,2026-10-01,sales,retail,west,1200.10,Invoice batch
q4-2,2026-Q4,2026-11-01,sales,enterprise,east,400.00,
q4-3,2026-Q4,2026-10-09,returns,retail,west,50.10,"Credit, retail"
q4-4,2026-Q4,2026-12-07,returns,retail,west,-5.00,Correction
q4-5,2026-Q4,2026-10-01,materials,enterprise,west,600.00,
q4-6,2026-Q4,2026-12-31,admin,retail,east,300.03,
q3-1,2026-Q3,2026-07-01,sales,retail,west,1000.00,
q3-2,2026-Q3,2026-09-30,materials,enterprise,west,530.00,
q3-3,2026-Q3,2026-08-01,admin,retail,east,220.00,
"""


def budget_text():
    return """period,account_code,segment,region,budget_amount
2026-Q4,sales,retail,west,1000.00
2026-Q4,sales,enterprise,east,500.00
2026-Q4,returns,retail,west,40.00
2026-Q4,materials,enterprise,west,650.00
2026-Q4,admin,retail,east,290.00
2026-Q4,materials,retail,east,60.00
2026-Q3,sales,retail,west,900.00
"""


def write_fixture(directory):
    root = Path(directory)
    paths = (root / "policy.json", root / "ledger.csv", root / "budget.csv")
    for path, value in zip(paths, (json.dumps(policy_obj()), ledger_text(), budget_text()), strict=True):
        path.write_bytes(value.encode("utf-8"))
    return paths


@contextmanager
def frozen_file_times():
    """Expose a single clock tick while reading all other fields from the filesystem."""
    def frozen(stat_call):
        def observe(*args, **kwargs):
            info = stat_call(*args, **kwargs)
            # Keep every platform-specific field of CPython's stat_result, as
            # well as its sequence interface (atime, mtime, ctime at 7..9).
            values, fields = info.__reduce__()[1]
            fields.update(st_mtime=0, st_ctime=0, st_mtime_ns=0, st_ctime_ns=0)
            return os.stat_result((*values[:8], 0, 0), fields)
        return observe

    with patch.object(os, "stat", frozen(os.stat)), patch.object(os, "fstat", frozen(os.fstat)):
        yield
