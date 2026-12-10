# Utility 7 status

## Completed

Step 1 was committed as `422a633376c5729bece2b9e61d94ac5cd02a93be` (tree `e621c97e4ce684b7ac15ddee81bcbf9bc123626b`). Its 202 unit tests and 67 targeted mutations cover policy and CSV admission, cross-footed integer-cent reconciliation and atomic publication of the two-file JSON pack.

## Step 2 Staged Candidate

The four-sheet `executive-pack.xlsx` carries the headline, segment, region and account views in a deterministic ZIP_STORED archive. The reader reconstructs the summary from the workbook. It checks the package inventory and internal relationships, the cell representation and financial identities, including both variance calculations, margins and the ordered alert table. `build-xlsx` compares the reconstruction with the reconciliation result before staging all three files. The two-file `reconcile` pack retains its original fixture digests.

The candidate has 263 unit tests and 109 targeted mutations. Source and installed-wheel CLI exercises use four accounts, two segments and two regions. Nine ledger rows and seven budget rows yield current net revenue of 155,500 cents, current operating income of 65,497 cents and 29 material alerts.

| Fixture artifact | SHA-256 |
|---|---|
| Stored wheel | `c4528c19489fb28bcbd694461d07c6e39b7fede79ba5a3518026eb0951f5388c` |
| summary.json (both commands) | `532026a31d09e228064d0c14c817461cfcd8659571a98c91dd81f1d6c24cab26` |
| receipt.json (reconcile) | `9f74bcb81f63ba139c595d8bad4080a2e0a98327b83f66ab725ac18ba5623d38` |
| executive-pack.xlsx | `40dca2764182b74d0a5319b3fd4f8167c33897dd8f4e7b20a4643edc763d267a` |
| receipt.json (build-xlsx) | `6a1a95e855df763a417563ff15eb212f924065be471f6c7dbe23507889858a22` |

The staged Step 2 candidate awaits independent read-only agy Auditor review.

## Known Edge Cases

- Negative reversals retain their sign. Cost increases are unfavorable even when the corresponding positive amount is larger than its baseline.
- Missing and explicit zero budgets differ when complete current budgets are required. Prior-period budgets are validated and counted. The current budget column uses only current-period targets.
- A zero or negative denominator yields a null basis-point measure. An absolute-cent alert can still fire.
- Executive tables include every declared dimension in policy order, including groups with no activity. Material variances use their own cents, scope and code ordering.
- Semantically equal CSVs with different row order or line endings can give the same summary and different source fingerprints.
- The publication path requires an existing operator-controlled parent and an unused destination name. Retain the three source snapshots to reproduce a receipt.

## Exact Next Atomic Step

After Step 2 review and acceptance, implement Step 3 — deterministic pure-stdlib multi-page vector PDF 1.4 board report, cross-artifact PDF/XLSX/JSON consistency gate, `build-pack` and closed-directory `verify-pack` CLI.

## Six-step trajectory

1. Policy contract, exact-cent ledger and budget CSV ingestion, cross-footed P&L and polarity-aware variance reconciliation engine, atomic JSON pack and receipt publisher, CI and offline wheel.
2. Deterministic pure-stdlib four-sheet .xlsx executive workbook writer using ZIP_STORED, with independent XML read-back cross-foot verification.
3. Deterministic pure-stdlib multi-page vector PDF 1.4 board report, cross-artifact PDF/XLSX/JSON consistency gate, build-pack and closed-directory verify-pack CLI.
4. 50,000-row synthetic ledger stress oracle, seeded property suite, three-trial benchmark, generated docs/architecture.svg, case-study README.md, docs/CLAIMS.md and release candidate bundle.
5. Authorized GitHub push, green hosted tests.yml and secret-scan.yml, and physical Lenovo Debian 13 clean-room gate.
6. Isolated /tmp OBS walkthrough using ffmpeg -fps_mode passthrough, claims audit, v1.0.0 release, closeout/ ref and one-page Specialist Briefing.
