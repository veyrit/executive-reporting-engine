# Utility 7 status

## Completed

Step 1 was committed as `422a633376c5729bece2b9e61d94ac5cd02a93be` (tree `e621c97e4ce684b7ac15ddee81bcbf9bc123626b`). Its 202 unit tests and 67 targeted mutations cover policy and CSV admission, cross-footed integer-cent reconciliation and atomic publication of the two-file JSON pack.

Step 2 was committed as `333681f4b665d75bb63d2c3beeb3e21359db2657` (tree `5b4ef609e71236bc2ed6a179f77ac422607c8166`). It added the deterministic four-sheet executive workbook, independent XML read-back and `build-xlsx` publication. Its baseline contains 263 unit tests and 109 targeted mutations.

## Step 3 Staged Candidate

The PDF 1.4 board report presents the executive scorecard, seven-line P&L, margins and budget-variance chart on its first page. Paginated detail carries the full dimensional statements, accounts and alert table. The PDF reader checks byte offsets, page references, stream lengths and visible drawing instructions, then reconciles the values recovered from page text. `build-pack` verifies the PDF and workbook against the same summary before atomically publishing all four files.

`verify-pack` requires an owned 0700 pack directory and four owned, single-link 0600 files. It verifies the receipt bindings, financial calculations, and full PDF/XLSX/JSON equality. The optional policy binds the original policy bytes, checks the declared metadata and dimensions, and independently determines the material alert flags.

The candidate contains 341 unit tests and 168 targeted mutations. The source and installed wheel fixture produces 5 PDF pages. Its nine ledger rows and seven budget rows yield 155,500 cents of current net revenue, 65,497 cents of current operating income and 29 material alerts. The maximum-dimension test round-trips all 359 possible alerts with 16 segments, 16 regions and 128 accounts.

| Fixture artifact | SHA-256 |
|---|---|
| Stored wheel | `1ba586374632ea327feda26cacbcbc971815a5af5d103b8589ec0376ece1001b` |
| summary.json (all builds) | `532026a31d09e228064d0c14c817461cfcd8659571a98c91dd81f1d6c24cab26` |
| receipt.json (reconcile) | `9f74bcb81f63ba139c595d8bad4080a2e0a98327b83f66ab725ac18ba5623d38` |
| executive-pack.xlsx | `40dca2764182b74d0a5319b3fd4f8167c33897dd8f4e7b20a4643edc763d267a` |
| receipt.json (build-xlsx) | `6a1a95e855df763a417563ff15eb212f924065be471f6c7dbe23507889858a22` |
| executive-pack.pdf | `76bf5385ae5693326fbeca5170bf17f4caf4cac3788b35f14472650a629f2695` |
| receipt.json (build-pack) | `9ceb53a14f1a06d52619721675382f5b02e704afc13891125ccf214715d3502c` |

The staged Step 3 candidate awaits independent read-only agy Auditor review.

## Known Edge Cases

- Negative reversals retain their sign. Cost increases are unfavorable even when the corresponding positive amount is larger than its baseline.
- Missing and explicit zero budgets differ when complete current budgets are required. Prior-period budgets are validated and counted. The current budget column uses only current-period targets.
- A zero or negative denominator yields a null basis-point measure. An absolute-cent alert can still fire.
- Executive tables include every declared dimension in policy order, including groups with no activity. Material variances use their own cents, scope and code ordering.
- Semantically equal CSVs with different row order or line endings can give the same summary and different source fingerprints.
- The publication path requires an existing operator-controlled parent and an unused destination name. Retain the three source snapshots to reproduce a receipt.

## Exact Next Atomic Step

After Step 3 review and acceptance, implement Step 4 — the 50,000-row synthetic ledger stress oracle, seeded property suite, three-trial benchmark, generated `docs/architecture.svg`, case-study `README.md`, `docs/CLAIMS.md` and release candidate bundle.

## Six-step trajectory

1. Policy contract, exact-cent ledger and budget CSV ingestion, cross-footed P&L and polarity-aware variance reconciliation engine, atomic JSON pack and receipt publisher, CI and offline wheel.
2. Deterministic pure-stdlib four-sheet .xlsx executive workbook writer using ZIP_STORED, with independent XML read-back cross-foot verification.
3. Deterministic pure-stdlib multi-page vector PDF 1.4 board report, cross-artifact PDF/XLSX/JSON consistency gate, build-pack and closed-directory verify-pack CLI.
4. 50,000-row synthetic ledger stress oracle, seeded property suite, three-trial benchmark, generated docs/architecture.svg, case-study README.md, docs/CLAIMS.md and release candidate bundle.
5. Authorized GitHub push, green hosted tests.yml and secret-scan.yml, and physical Lenovo Debian 13 clean-room gate.
6. Isolated /tmp OBS walkthrough using ffmpeg -fps_mode passthrough, claims audit, v1.0.0 release, closeout/ ref and one-page Specialist Briefing.
