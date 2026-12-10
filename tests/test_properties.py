"""Seeded journal histories tested through reconciliation and both pack verification modes."""
from concurrent.futures import ProcessPoolExecutor
import os
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
import unittest

from exec_report.cli import execute
from exec_report.ledger import load_budget, load_ledger
from exec_report.policy import load_policy, strict_json
from exec_report.reconcile import reconcile
from exec_report.verify_pack import verify_pack_directory
from scripts import stress_data as model


def histories():
    rng = random.Random(model.SEED)
    for case in range(220):
        policy = model.stress_policy()
        monthly = case % 2 == 0
        current, prior = ("2026-10", "2026-09") if monthly else ("2026-Q4", "2026-Q3")
        policy.update(period_mode="monthly" if monthly else "quarterly", current_period=current, prior_period=prior,
                      report_id=f"case-{case}", variance_alert_bps=rng.randint(2, 600),
                      variance_alert_cents=rng.randint(75_000, 100_000))
        segments = policy["segments"] = rng.sample(policy["segments"], rng.randint(1, 3))
        regions = policy["regions"] = rng.sample(policy["regions"], rng.randint(1, 2))
        accounts = policy["accounts"] = [policy["accounts"][0], *rng.sample(policy["accounts"][1:6], rng.randrange(5))]
        boundary = {"account_code": "boundary", "label": "Threshold adjustment", "category": "operating_expense"}
        accounts.append(boundary)

        ledger, budget = [], []
        def post(period, key, cents):
            posted_date = "2026-10-03" if period == current else "2026-09-11"
            ledger.append(model.Entry(f"p{len(ledger)}", period, posted_date, *key, cents, "Journal posting"))

        for account in accounts[:-1]:
            key = account["account_code"], rng.choice(segments), rng.choice(regions)
            now = rng.randint(-150_000, 150_000)
            if account["account_code"] == "sales" and case % 6 == 0:
                now = 0
            was = rng.choice((0, -rng.randint(1, 20_000), rng.randint(1, 100_000)))
            plan = rng.choice((0, -rng.randint(1, 20_000), rng.randint(1, 100_000)))
            adjustment = rng.randint(1, 300)
            post(current, key, now + adjustment)
            post(current, key, -adjustment)
            post(prior, key, was)
            budget.extend((model.Target(current, *key, plan), model.Target(prior, *key, rng.randint(1, 1000))))

        # Separate the inclusive bps and cents threshold cases. Positive baseline
        # of 10,000 cents makes a one-cent change exactly one basis point.
        basis = case % 4 < 2
        base = 10_000 if basis else 0
        threshold = policy["variance_alert_bps"] if basis else policy["variance_alert_cents"]
        diff = threshold + case % 3 - 1
        dims = boundary["account_code"], segments[0], regions[0]
        post(current, dims, base + diff)
        post(prior, dims, base)
        budget.append(model.Target(current, *dims, base))
        rng.shuffle(ledger)
        rng.shuffle(budget)
        yield case, model.History(policy, ledger, budget), diff >= threshold


def check_history(item):
    case, history, triggered = item
    expected = model.reference_summary(history)
    assert expected["by_account"][-1]["vs_budget"]["material_alert"] is triggered, case
    with tempfile.TemporaryDirectory(prefix="executive-property-", dir="/tmp") as directory:
        root = Path(directory)
        policy, ledger, budget = model.write_history(root, history)
        out = root / "pack"
        built = execute(SimpleNamespace(command="build-pack", policy=policy, ledger=ledger, budget=budget, out=out))
        actual = strict_json((out / "summary.json").read_text("ascii"))
        if actual != expected:
            raise AssertionError(f"case {case}: oracle disagrees with build-pack")
        spec = load_policy(policy)
        entries, targets = load_ledger(ledger, spec).rows, load_budget(budget, spec).rows
        if reconcile(spec, reversed(entries), reversed(targets)) != expected:
            raise AssertionError(f"case {case}: permuting source rows changed the summary")
        unbound = verify_pack_directory(out)
        bound = verify_pack_directory(out, policy)
        if (unbound != dict(bound, policy_bound=False) or bound["policy_bound"] is not True
                or bound["artifacts_verified"] != 3 or bound["receipt_sha256"] != built["receipt_sha256"]):
            raise AssertionError(f"case {case}: pack verification receipt disagrees")
    return case


class PropertyTests(unittest.TestCase):
    def test_seeded_pack_histories(self):
        # Disjoint temporary directories make the histories independent. Chunking
        # keeps pool overhead low while each worker exercises the real filesystem.
        with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as workers:
            checked = list(workers.map(check_history, histories(), chunksize=8))
        self.assertEqual(checked, list(range(220)))

    def test_corpus_includes_nonpositive_net_revenue(self):
        net = {line: set() for line in ("current_actual_cents", "prior_actual_cents", "current_budget_cents")}
        for _, history, _ in histories():
            row = model.reference_summary(history)["headline"]["lines"][2]
            for key in net:
                value = row[key]
                net[key].add((value > 0) - (value < 0))
        for signs in net.values():
            self.assertEqual(signs, {-1, 0, 1})
