# Utility 7 status

## Completed

None yet.

## Step 1 Staged Candidate

The reporting policy, ledger and budget contracts feed a cross-footed, exact-cent P&L engine. A successful reconcile publishes summary.json and receipt.json together. The receipt binds the three input files and the summary to their exact bytes and records ledger, period, budget and alert counts.

The candidate contains 202 unit tests and 67 targeted mutations. The source/installed fixture covers four accounts, two segments and two regions. Its nine ledger rows and seven budget rows give current net revenue of 155,500 cents, current operating income of 65,497 cents and 29 material variances across the account and statement scopes.

| Fixture artifact | SHA-256 |
|---|---|
| Stored wheel | `0e1c662f0afe8560e1e7d6a9d9d31ba8388834cd91431df6c5804db7adc22d86` |
| summary.json | `532026a31d09e228064d0c14c817461cfcd8659571a98c91dd81f1d6c24cab26` |
| receipt.json | `9f74bcb81f63ba139c595d8bad4080a2e0a98327b83f66ab725ac18ba5623d38` |

Independent read-only agy Auditor review precedes the first commit.

## Known Edge Cases

- Negative reversals retain their sign. Cost increases are unfavorable even when the corresponding positive amount is larger than its baseline.
- Missing and explicit zero budgets differ when complete current budgets are required. Prior-period budgets are validated and counted. The current budget column uses only current-period targets.
- A zero or negative denominator yields a null basis-point measure. An absolute-cent alert can still fire.
- Executive tables include every declared dimension in policy order, including groups with no activity. Material variances use their own cents, scope and code ordering.
- Semantically equal CSVs with different row order or line endings can give the same summary and different source fingerprints.
- The publication path requires an existing operator-controlled parent and an unused destination name. Retain the three source snapshots to reproduce a receipt.

## Exact Next Atomic Step

Step 2 — Deterministic pure-stdlib multi-sheet .xlsx executive workbook writer and read-back cross-foot verifier

## Six-step trajectory

1. Policy contract, exact-cent ledger and budget CSV ingestion, cross-footed P&L and polarity-aware variance reconciliation engine, atomic JSON pack and receipt publisher, CI and offline wheel.
2. Deterministic pure-stdlib four-sheet .xlsx executive workbook writer using ZIP_STORED, with independent XML read-back cross-foot verification.
3. Deterministic pure-stdlib multi-page vector PDF 1.4 board report, cross-artifact PDF/XLSX/JSON consistency gate, build-pack and closed-directory verify-pack CLI.
4. 50,000-row synthetic ledger stress oracle, seeded property suite, three-trial benchmark, generated docs/architecture.svg, case-study README.md, docs/CLAIMS.md and release candidate bundle.
5. Authorized GitHub push, green hosted tests.yml and secret-scan.yml, and physical Lenovo Debian 13 clean-room gate.
6. Isolated /tmp OBS walkthrough using ffmpeg -fps_mode passthrough, claims audit, v1.0.0 release, closeout/ ref and one-page Specialist Briefing.
