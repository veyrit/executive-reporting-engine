"""Build the quarterly example and extract evidence from its inputs and verified pack."""
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from exec_report.cli import execute, parser

# Each tuple is one reporting unit, with Q3 actual, Q4 actual and Q4 target in cents.
UNITS = (
    ("platform", "enterprise", "americas", 28500000, 32100000, 31100000),
    ("services", "growth", "emea",  7800000,  8255000,  8660000),
    ("support", "partner", "apac",  3650000,  4320000,  4100000),
    ("refunds", "enterprise", "americas", 435000, 489000, 420000),
    ("hosting", "growth", "emea",  5780000,  6245000,  6540000),
    ("delivery", "partner", "apac", 4210000, 4830000, 4370000),
    ("payroll", "enterprise", "americas", 7850000, 8270000, 8300000),
    ("facilities", "growth", "emea", 1155000, 1180000, 1180000),
    ("travel", "partner", "apac", 420000, 484000, 480000),
    ("pilot", "growth", "emea", None, 234500, 0),
)


def amount(cents):
    return ("-" if cents < 0 else "") + f"{abs(cents) // 100}.{abs(cents) % 100:02d}"


def run_demo(work):
    work = Path(work)
    policy = work / "policy.json"
    shutil.copyfile(ROOT / "examples/board_q4.policy.json", policy)
    spec = json.loads(policy.read_bytes())
    prior, current = spec["prior_period"], spec["current_period"]
    categories = {a["account_code"]: a["category"] for a in spec["accounts"]}
    period_rows = {prior: 0, current: 0}
    category_rows = dict.fromkeys(categories.values(), 0)
    zero_baseline, reversals = [], []
    ledger, budget = work / "ledger.csv", work / "budget.csv"
    with ledger.open("x", encoding="utf-8", newline="") as ls, budget.open("x", encoding="utf-8", newline="") as bs:
        journal, targets = csv.writer(ls, lineterminator="\n"), csv.writer(bs, lineterminator="\n")
        journal.writerow("entry_id period posted_date account_code segment region amount memo".split())
        targets.writerow("period account_code segment region budget_amount".split())

        def post(period, date, dims, cents, memo):
            period_rows[period] += 1
            category_rows[categories[dims[0]]] += 1
            entry = f"{period}-{period_rows[period]:03d}"
            journal.writerow([entry, period, date, *dims, amount(cents), memo])
            if cents < 0:
                reversals.append({"entry_id": entry, "account": dims[0], "amount_cents": cents})

        for account, segment, region, old, actual, target in UNITS:
            dims = (account, segment, region)
            if old is not None:
                post(prior, "2026-09-30", dims, old, "Quarter close")
            post(current, "2026-12-30", dims, actual, "Quarter close")
            targets.writerow([current, *dims, amount(target)])
            if target == 0:
                zero_baseline.append({"account": account, "target_cents": target, "actual_cents": actual})
        post(current, "2026-12-31", ("refunds", "enterprise", "americas"), -14500, "Duplicate credit reversed")

    pack = work / "pack"
    execute(parser().parse_args(["build-pack", "--policy", str(policy), "--ledger", str(ledger),
                                 "--budget", str(budget), "--out", str(pack)]))
    verified = execute(parser().parse_args(["verify-pack", "--pack-dir", str(pack), "--policy", str(policy)]))
    before = {"period_rows": period_rows, "budget_rows": len(UNITS), "currency": spec["currency"],
              "category_rows": category_rows, "reversals": reversals, "zero_budget_targets": zero_baseline,
              "input_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                               for path in (policy, ledger, budget)}}
    summary = json.loads((pack / "summary.json").read_bytes())
    after = {"period": current, "currency": summary["currency"], "headline": summary["headline"],
             "verification": verified}
    return before, after


def main():
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="q4-board-demo-") as temp:
        before, after = run_demo(temp)
        print(json.dumps({"before": before, "after": after}, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
