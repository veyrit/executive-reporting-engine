"""Checks of exact-cent reporting, cross-foot errors and materiality thresholds."""

from decimal import Inexact, localcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from exec_report import reconcile as engine


CURRENT = "2026-12"
PRIOR = "2026-11"


def policy(**updates):
    accounts = {
        code: SimpleNamespace(label=label, category=category)
        for code, label, category in (
            ("product", "Product sales", "gross_revenue"), ("service", "Service sales", "gross_revenue"),
            ("rebate", "Customer rebates", "contra_revenue"), ("stock", "Stock consumed", "cogs"),
            ("office", "Office costs", "operating_expense"), ("future", "Future sales", "gross_revenue"),
        )
    }
    values = dict(
        current_period=CURRENT, prior_period=PRIOR, segments=("wholesale", "retail", "unused"),
        regions=("south", "north", "unused"), accounts=accounts, title="Trading summary",
        report_id="trading", currency="GBP", period_mode="monthly", policy_sha256="0" * 64,
        require_complete_budget=True, variance_alert_bps=500, variance_alert_cents=1000,
    )
    return SimpleNamespace(**(values | updates))


def row(period, code, segment, region, cents):
    return SimpleNamespace(period=period, account_code=code, segment=segment, region=region,
                           amount_cents=cents)


def inputs():
    ledger, budget = [], []
    for code, segment, region, current, prior, target in (
        ("product", "wholesale", "north", 12500, 8000, 7500),
        ("service", "retail", "south", 4000, 3500, 4500),
        ("rebate", "wholesale", "south", 1200, 1000, 1500),
        ("stock", "retail", "north", 3600, 3500, 3500),
        ("office", "wholesale", "north", 1400, 1000, 1700),
    ):
        ledger.extend([row(CURRENT, code, segment, region, current), row(PRIOR, code, segment, region, prior)])
        budget.append(row(CURRENT, code, segment, region, target))
    ledger.append(row(CURRENT, "product", "wholesale", "north", -2500))
    return ledger, budget


def report():
    return engine.reconcile(policy(), *inputs())


def lines(statement):
    return {line["code"]: line for line in statement["lines"]}


class ReconcileTests(unittest.TestCase):
    def test_exact_waterfall(self):
        self.assertEqual(engine._waterfall(dict(gross_revenue=100, contra_revenue=7, cogs=22,
                                                operating_expense=13)), {
            "gross_revenue": 100, "contra_revenue": 7, "net_revenue": 93,
            "cogs": 22, "gross_profit": 71, "operating_expense": 13, "operating_income": 58,
        })

    def test_signed_cost_reversal(self):
        values = engine._waterfall(dict(gross_revenue=0, contra_revenue=-53, cogs=-7, operating_expense=-4))
        self.assertEqual([values[k] for k in ("net_revenue", "gross_profit", "operating_income")], [53, 60, 64])

    def test_headline_statement(self):
        data = report()["headline"]["lines"]
        self.assertEqual([line["code"] for line in data],
                         ["gross_revenue", "contra_revenue", "net_revenue", "cogs", "gross_profit",
                          "operating_expense", "operating_income"])
        for column, expected in (
            ("current_actual_cents", [14000, 1200, 12800, 3600, 9200, 1400, 7800]),
            ("prior_actual_cents", [11500, 1000, 10500, 3500, 7000, 1000, 6000]),
            ("current_budget_cents", [12000, 1500, 10500, 3500, 7000, 1700, 5300]),
        ):
            self.assertEqual([line[column] for line in data], expected, column)

    def test_multi_account_rollup(self):
        data = report()
        revenue = [a for a in data["by_account"] if a["category"] == "gross_revenue"]
        self.assertEqual([a["current_actual_cents"] for a in revenue], [10000, 4000, 0])
        self.assertEqual(sum(a["vs_budget"]["delta_cents"] for a in revenue), 2000)

    def test_statement_order(self):
        data = report()
        self.assertEqual([s["segment"] for s in data["by_segment"]], list(policy().segments))
        self.assertEqual([s["region"] for s in data["by_region"]], list(policy().regions))
        self.assertEqual([a["account_code"] for a in data["by_account"]], list(policy().accounts))

    def test_unused_dimensions(self):
        data = report()
        for dimension in ("by_segment", "by_region"):
            for line in data[dimension][-1]["lines"]:
                self.assertEqual(line["current_actual_cents"], 0)
                self.assertEqual(line["vs_prior"]["direction"], "unchanged")
                self.assertIsNone(line["vs_budget"]["delta_bps"])

    def test_segment_rollups(self):
        wholesale, retail, _ = report()["by_segment"]
        self.assertEqual(lines(wholesale)["operating_income"]["current_actual_cents"], 7400)
        self.assertEqual(lines(retail)["operating_income"]["current_actual_cents"], 400)

    def test_region_rollups(self):
        south, north, _ = report()["by_region"]
        self.assertEqual(lines(south)["operating_income"]["current_actual_cents"], 2800)
        self.assertEqual(lines(north)["operating_income"]["current_actual_cents"], 5000)

    def test_margins_per_column(self):
        self.assertEqual(report()["headline"]["margins"], {
            "current_actual": {"gross_margin_bps": 7188, "operating_margin_bps": 6094},
            "prior_actual": {"gross_margin_bps": 6667, "operating_margin_bps": 5714},
            "current_budget": {"gross_margin_bps": 6667, "operating_margin_bps": 5048},
        })

    def test_nonpositive_net_margin(self):
        ledger = [row(CURRENT, "rebate", "wholesale", "south", 18)]
        data = engine.reconcile(policy(require_complete_budget=False), ledger, [])
        for margins in data["headline"]["margins"].values():
            self.assertEqual(margins, {"gross_margin_bps": None, "operating_margin_bps": None})

    def test_basis_points_half_even(self):
        for numerator, expected in ((1, 312), (3, 938), (-1, -312), (-3, -938)):
            self.assertEqual(engine._basis_points(numerator, 32), expected)

    def test_basis_points_exact_precision(self):
        # Neighboring rational values differ far below binary floating-point resolution.
        denominator = 10**20
        middle = 12005 * 10**15
        self.assertEqual([engine._basis_points(n, denominator) for n in (middle-1, middle, middle+1)],
                         [1200, 1200, 1201])

    def test_basis_points_independent_of_caller_context(self):
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.traps[Inexact] = True
            self.assertEqual(engine._basis_points(11, 30), 3667)

    def test_nonpositive_baselines(self):
        for baseline in (-1, 0):
            self.assertIsNone(engine._variance(1, baseline, "positive")["delta_bps"])

    def test_unchanged(self):
        for polarity in ("cost", "positive"):
            self.assertEqual(engine._variance(50, 50, polarity),
                             {"delta_cents": 0, "delta_bps": 0, "direction": "unchanged"})

    def test_positive_favorability(self):
        self.assertEqual(engine._variance(110, 100, "positive"),
                         {"delta_cents": 10, "delta_bps": 1000, "direction": "favorable"})
        self.assertEqual(engine._variance(80, 100, "positive")["direction"], "unfavorable")

    def test_cost_favorability(self):
        self.assertEqual(engine._variance(110, 100, "cost")["direction"], "unfavorable")
        self.assertEqual(engine._variance(80, 100, "cost")["direction"], "favorable")

    def test_line_polarities(self):
        results = [(line["code"], line["polarity"]) for line in report()["headline"]["lines"]]
        self.assertEqual([code for code, pol in results if pol == "cost"],
                         ["contra_revenue", "cogs", "operating_expense"])
        self.assertEqual([code for code, pol in results if pol == "positive"],
                         ["gross_revenue", "net_revenue", "gross_profit", "operating_income"])

    def test_account_polarities(self):
        results = report()["by_account"]
        self.assertEqual([a["polarity"] for a in results],
                         ["positive", "positive", "cost", "cost", "cost", "positive"])
        self.assertEqual([a["vs_budget"]["direction"] for a in results],
                         ["favorable", "unfavorable", "favorable", "unfavorable", "favorable", "unchanged"])

    def test_prior_and_budget_distinct(self):
        measures = engine._measures([90, 100, 75], "positive", policy())
        self.assertEqual(measures["vs_prior"], {"delta_cents": -10, "delta_bps": -1000, "direction": "unfavorable"})
        self.assertEqual(measures["vs_budget"]["delta_cents"], 15)

    def test_basis_point_alert_boundary(self):
        spec = policy(variance_alert_bps=500, variance_alert_cents=10000)
        self.assertTrue(engine._measures([9500, 0, 10000], "cost", spec)["vs_budget"]["material_alert"])
        self.assertFalse(engine._measures([9501, 0, 10000], "cost", spec)["vs_budget"]["material_alert"])

    def test_absolute_alert_boundary(self):
        spec = policy(variance_alert_cents=100)
        self.assertEqual(engine._measures([-100, 0, 0], "positive", spec)["vs_budget"],
                         {"delta_cents": -100, "delta_bps": None, "direction": "unfavorable", "material_alert": True})
        self.assertFalse(engine._measures([-99, 0, 0], "positive", spec)["vs_budget"]["material_alert"])

    def test_negative_budget_alert(self):
        variance = engine._measures([-5, 0, -1005], "cost", policy())["vs_budget"]
        self.assertEqual(variance, {"delta_cents": 1000, "delta_bps": None,
                                    "direction": "unfavorable", "material_alert": True})

    def test_coverage_requires_exact_tuple(self):
        current = row(CURRENT, "product", "wholesale", "north", 0)
        for budget in ([row(PRIOR, "product", "wholesale", "north", 10)],
                       [row(CURRENT, "product", "retail", "north", 10)],
                       [row(CURRENT, "service", "wholesale", "north", 10)],
                       [row(CURRENT, "product", "wholesale", "south", 10)]):
            with self.assertRaisesRegex(engine.ReconciliationError, "MISSING_BUDGET_TARGET"):
                engine.reconcile(policy(), [current], budget)

    def test_zero_explicit_target(self):
        item = row(CURRENT, "product", "wholesale", "north", 0)
        self.assertEqual(lines(engine.reconcile(policy(), [item], [item])["headline"])
                         ["gross_revenue"]["current_budget_cents"], 0)

    def test_optional_budget_zero_default(self):
        current = row(CURRENT, "product", "wholesale", "north", 1200)
        revenue = lines(engine.reconcile(policy(require_complete_budget=False), [current], [])["headline"])
        self.assertEqual(revenue["gross_revenue"]["vs_budget"]["delta_cents"], 1200)

    def test_prior_budget_excluded(self):
        prior = row(PRIOR, "service", "retail", "south", 3700)
        data = engine.reconcile(policy(), [prior], [prior])
        rev = lines(data["headline"])["gross_revenue"]
        self.assertEqual((rev["prior_actual_cents"], rev["current_budget_cents"]), (3700, 0))

    def test_budget_only_tuple_included(self):
        current = row(CURRENT, "office", "retail", "south", 900)
        prior = row(PRIOR, "stock", "wholesale", "north", 99)
        data = engine.reconcile(policy(), [prior], [current])
        self.assertEqual(lines(data["headline"])["operating_income"]["current_budget_cents"], -900)

    def test_material_order(self):
        alerts = report()["material_variances"]
        keys = [(-abs(a["delta_cents"]), a["scope"], a["code"]) for a in alerts]
        self.assertTrue(keys)
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))

    def test_material_inventory(self):
        data = report()
        expected = set()
        for scope, group in [("headline", data["headline"])] + [
            (kind + "/" + g[kind], g) for kind in ("segment", "region") for g in data["by_" + kind]
        ]:
            for line in group["lines"]:
                if line["vs_budget"]["material_alert"]:
                    expected.add((scope, line["code"]))
        for account in data["by_account"]:
            if account["vs_budget"]["material_alert"]:
                expected.add(("account", account["account_code"]))
        self.assertEqual({(a["scope"], a["code"]) for a in data["material_variances"]}, expected)

    def test_input_row_order(self):
        ledger, budget = inputs()
        self.assertEqual(engine.reconcile(policy(), ledger[::-1], budget[::-1]), report())

    def test_cross_foot_segment(self):
        data = report()
        data["by_segment"].pop(0)
        with self.assertRaisesRegex(engine.ReconciliationError, "dimension totals"):
            engine._verify_cross_foot(data)

    def test_cross_foot_region(self):
        data = report()
        data["by_region"].pop(0)
        with self.assertRaisesRegex(engine.ReconciliationError, "dimension totals"):
            engine._verify_cross_foot(data)

    def test_cross_foot_accounts_all_columns(self):
        for field, nested in [("current_actual_cents", None), ("prior_actual_cents", None),
                              ("current_budget_cents", None), ("vs_prior", "delta_cents"), ("vs_budget", "delta_cents")]:
            data = report()
            account = data["by_account"][0]
            if nested:
                account[field][nested] += 1
            else:
                account[field] += 1
            with self.assertRaisesRegex(engine.ReconciliationError, "account totals"):
                engine._verify_cross_foot(data)

    def test_derived_identities_all_scopes(self):
        for scope in ("headline", "by_segment", "by_region"):
            for affected in (("net_revenue", "gross_profit", "operating_income"),
                             ("gross_profit", "operating_income"), ("operating_income",)):
                data = report()
                statement = data[scope] if scope == "headline" else data[scope][0]
                rows = lines(statement)
                for code in affected:
                    rows[code]["prior_actual_cents"] += 1
                with self.assertRaisesRegex(engine.ReconciliationError, "derived P&L identity"):
                    engine._verify_cross_foot(data)

    def test_delta_identity_checked(self):
        data = report()
        lines(data["by_region"][0])["operating_income"]["vs_budget"]["delta_cents"] -= 1
        with self.assertRaisesRegex(engine.ReconciliationError, "derived P&L identity"):
            engine._verify_cross_foot(data)

    def test_closed_pl_lines(self):
        data = report()
        data["headline"]["lines"].pop()
        with self.assertRaisesRegex(engine.ReconciliationError, "invalid P&L lines"):
            engine._verify_cross_foot(data)

    def test_reconciliation_requires_gate(self):
        with patch.object(engine, "_verify_cross_foot", side_effect=engine.ReconciliationError("injected")):
            with self.assertRaisesRegex(engine.ReconciliationError, "injected"):
                report()


def mutation(test, old, new):
    return ("reconcile", "tests.test_reconcile.ReconcileTests.test_" + test, old, new)


MUTATIONS = [
    mutation("exact_waterfall", 'categories["gross_revenue"] - categories["contra_revenue"]',
             'categories["gross_revenue"] + categories["contra_revenue"]'),
    mutation("exact_waterfall", 'net - categories["cogs"]', 'net + categories["cogs"]'),
    mutation("exact_waterfall", 'gross_profit - categories["operating_expense"]',
             'gross_profit + categories["operating_expense"]'),
    mutation("basis_points_half_even", 'ratio.quantize(Decimal(1), rounding=ROUND_HALF_EVEN)',
             'ratio.quantize(Decimal(1), rounding="ROUND_HALF_UP")'),
    mutation("basis_points_exact_precision", 'Context(prec=50, rounding=ROUND_HALF_EVEN)',
             'Context(prec=16, rounding=ROUND_HALF_EVEN)'),
    mutation("nonpositive_baselines", "if denominator <= 0:", "if denominator == 0:"),
    mutation("positive_favorability", "delta = actual - baseline", "delta = baseline - actual"),
    mutation("positive_favorability", 'delta > 0 if polarity == "positive"', 'delta < 0 if polarity == "positive"'),
    mutation("cost_favorability", 'else delta < 0', 'else delta > 0'),
    mutation("unchanged", 'direction = "unchanged"', 'direction = "favorable"'),
    mutation("basis_point_alert_boundary", 'abs(bps) >= policy.variance_alert_bps', 'abs(bps) > policy.variance_alert_bps'),
    mutation("absolute_alert_boundary", 'abs(vs_budget["delta_cents"]) >= policy.variance_alert_cents',
             'abs(vs_budget["delta_cents"]) > policy.variance_alert_cents'),
    mutation("basis_point_alert_boundary", 'or abs(vs_budget["delta_cents"])', 'and abs(vs_budget["delta_cents"])'),
    mutation("prior_and_budget_distinct", '"vs_prior": _variance(current, prior, polarity)',
             '"vs_prior": _variance(prior, current, polarity)'),
    mutation("line_polarities", '"cost" if code in COSTS else "positive"', '"positive" if code in COSTS else "cost"'),
    mutation("account_polarities", '"positive" if account.category == "gross_revenue" else "cost"',
             '"cost" if account.category == "gross_revenue" else "positive"'),
    mutation("margins_per_column", '_basis_points(column["gross_profit"], net)',
             '_basis_points(column["operating_income"], net)'),
    mutation("coverage_requires_exact_tuple", 'policy.require_complete_budget and not current_keys <= budget_keys',
             'False and not current_keys <= budget_keys'),
    mutation("cross_foot_segment", 'for dimension in ("by_segment", "by_region"):', 'for dimension in ("by_region",):'),
    mutation("cross_foot_region", 'for dimension in ("by_segment", "by_region"):', 'for dimension in ("by_segment",):'),
    mutation("cross_foot_accounts_all_columns", 'if _sum_vectors(accounts) != headline[category]:', 'if False:'),
    mutation("delta_identity_checked", 'for i in range(5):', 'for i in range(3):'),
    mutation("material_order", '-abs(row["delta_cents"])', 'abs(row["delta_cents"])'),
    mutation("material_inventory", 'if variance["material_alert"]:', 'if True:'),
    mutation("reconciliation_requires_gate", '    _verify_cross_foot(summary)\n', '    pass\n'),
]
