"""Command-line interface for validating policy and publishing executive reports."""
import argparse
import sys

from .ledger import LedgerError, load_budget, load_ledger
from .pdf_pack import PdfError, render_pdf, verify_pdf_bytes
from .policy import POLICY_MAX_BYTES, PolicyError, canonical, load_policy
from .publish import PublishError, publish_directory
from .reconcile import ReconciliationError, reconcile
from .verify_pack import PackVerifyError, verify_pack_directory
from .xlsx_pack import XlsxError, render_xlsx, verify_xlsx_bytes


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"{self.prog}: invalid arguments (use --help)\n")


def parser():
    root = Parser(prog="exec-report", allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate-policy", allow_abbrev=False)
    validate.add_argument("--policy", required=True)
    verify = commands.add_parser("verify-pack", allow_abbrev=False)
    verify.add_argument("--pack-dir", required=True)
    verify.add_argument("--policy")
    for name in ("reconcile", "build-xlsx", "build-pack"):
        build = commands.add_parser(name, allow_abbrev=False)
        for option in ("--policy", "--ledger", "--budget", "--out"):
            build.add_argument(option, required=True)
    return root


def execute(args):
    if args.command == "verify-pack":
        return verify_pack_directory(args.pack_dir, args.policy)
    policy = load_policy(args.policy)
    if args.command == "validate-policy":
        return {
            "accounts": len(policy.accounts), "currency": policy.currency,
            "current_period": policy.current_period, "period_mode": policy.period_mode,
            "policy_sha256": policy.policy_sha256, "prior_period": policy.prior_period,
            "regions": len(policy.regions), "report_id": policy.report_id,
            "segments": len(policy.segments),
        }

    ledger = load_ledger(args.ledger, policy)
    budget = load_budget(args.budget, policy)
    summary = reconcile(policy, ledger.rows, budget.rows)
    current_rows = sum(row.period == policy.current_period for row in ledger.rows)
    counts = {
        "ledger_rows": len(ledger.rows), "current_period_rows": current_rows,
        "prior_period_rows": len(ledger.rows) - current_rows, "budget_rows": len(budget.rows),
        "material_variance_alerts": len(summary["material_variances"]),
    }
    sources = {
        "policy": (args.policy, policy.raw_bytes, policy.raw_sha256, POLICY_MAX_BYTES),
        "ledger": (args.ledger, ledger.raw_bytes, ledger.raw_sha256, policy.limits.max_ledger_bytes),
        "budget": (args.budget, budget.raw_bytes, budget.raw_sha256, policy.limits.max_budget_bytes),
    }
    actual = {row["code"]: row["current_actual_cents"] for row in summary["headline"]["lines"]}
    extra_artifacts = None
    if args.command in ("build-xlsx", "build-pack"):
        workbook = render_xlsx(summary)
        verify_xlsx_bytes(workbook, summary)
        extra_artifacts = {"executive-pack.xlsx": workbook}
        if args.command == "build-pack":
            pdf = render_pdf(summary)
            verify_pdf_bytes(pdf, summary)
            extra_artifacts["executive-pack.pdf"] = pdf
    published = publish_directory(args.out, summary, sources, counts, extra_artifacts=extra_artifacts)
    return {
        "current_net_revenue_cents": actual["net_revenue"],
        "current_operating_income_cents": actual["operating_income"],
        "ledger_rows": counts["ledger_rows"], "material_variance_alerts": counts["material_variance_alerts"],
        "policy_sha256": policy.policy_sha256, "report_id": policy.report_id, **published,
    }


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
    except (PolicyError, LedgerError, ReconciliationError, PublishError, XlsxError, PdfError, PackVerifyError) as exc:
        print(f"exec-report: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("exec-report: filesystem operation failed", file=sys.stderr)
        return 2
    print(canonical(result))
    return 0
