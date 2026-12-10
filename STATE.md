# Utility 7 status

## Completed

Step 1 was committed as `422a633376c5729bece2b9e61d94ac5cd02a93be` (tree `e621c97e4ce684b7ac15ddee81bcbf9bc123626b`). Its 202 unit tests and 67 targeted mutations cover policy and CSV admission, cross-footed integer-cent reconciliation and atomic publication of the two-file JSON pack.

Step 2 was committed as `333681f4b665d75bb63d2c3beeb3e21359db2657` (tree `5b4ef609e71236bc2ed6a179f77ac422607c8166`). It added the deterministic four-sheet executive workbook, independent XML read-back and `build-xlsx` publication. Its baseline contains 263 unit tests and 109 targeted mutations.

Step 3 was committed as `6a51e2968c70e8113caa67e1c385807b7fb25f1a` (tree `91764fe5a73d3815f361a24bdfd57820ecdd89da`).

The PDF 1.4 board report presents the executive scorecard, seven-line P&L, margins and budget-variance chart on its first page. Paginated detail carries the full dimensional statements, accounts and alert table. The PDF reader checks byte offsets, page references, stream lengths and visible drawing instructions, then reconciles the values recovered from page text. `build-pack` verifies the PDF and workbook against the same summary before atomically publishing all four files.

`verify-pack` requires an owned 0700 pack directory and four owned, single-link 0600 files. It verifies the receipt bindings, financial calculations, and full PDF/XLSX/JSON equality. The optional policy binds the original policy bytes, checks the declared metadata and dimensions, and independently determines the material alert flags.

The Step 3 baseline contains 341 unit tests and 168 targeted mutations. The source and installed wheel fixture produces 5 PDF pages. Its nine ledger rows and seven budget rows yield 155,500 cents of current net revenue, 65,497 cents of current operating income and 29 material alerts. The maximum-dimension test round-trips all 359 possible alerts with 16 segments, 16 regions and 128 accounts.

| Fixture artifact | SHA-256 |
|---|---|
| Stored wheel | `1ba586374632ea327feda26cacbcbc971815a5af5d103b8589ec0376ece1001b` |
| summary.json (all builds) | `532026a31d09e228064d0c14c817461cfcd8659571a98c91dd81f1d6c24cab26` |
| receipt.json (reconcile) | `9f74bcb81f63ba139c595d8bad4080a2e0a98327b83f66ab725ac18ba5623d38` |
| executive-pack.xlsx | `40dca2764182b74d0a5319b3fd4f8167c33897dd8f4e7b20a4643edc763d267a` |
| receipt.json (build-xlsx) | `6a1a95e855df763a417563ff15eb212f924065be471f6c7dbe23507889858a22` |
| executive-pack.pdf | `76bf5385ae5693326fbeca5170bf17f4caf4cac3788b35f14472650a629f2695` |
| receipt.json (build-pack) | `9ceb53a14f1a06d52619721675382f5b02e704afc13891125ccf214715d3502c` |

## Step 4 release-candidate baseline

Step 4 was committed and pushed as `7c976093c28383a7f756c5de7c5563826688f63c` (tree `1345345ffa7868dd1d9e32d4c867f24c95c1abee`).

The source slice contains 437 unit tests and 202 targeted mutations. The 341 earlier tests retain their assertions and discovery order. The first 168 mutation definitions retain their original order and replacements. All ten runtime modules match Step 3. Read-only geometry tests passed on the five-page fixture PDF and eight-page quarterly demo, including the KPI panels and vector bars.

The independent oracle uses signed category coefficients and exact rational rounding. Its 50,000-row journal uses seed 20261210. The gate checks the complete summary, the three published artifacts after independent CSV shuffles, the precise receipt changes and ten fail-closed cases. Another 220 seeded histories exercise monthly and quarterly windows, threshold boundaries, reversals and nonpositive denominators. Every history passes pack verification with and without its policy.

The generated SVG enforces eight pixels of clearance to borders, connectors and the canvas, plus four pixels between text spans. The release cards contain 1000 × 750 RGB pixels with manually encoded stored DEFLATE blocks. Layout tests check glyph bounds and padding. The release verifier checks the closed inventory, owned private directory and file modes, single-link files, checksums and the pinned manifest.

| Step 4 check | SHA-256 |
|---|---|
| Independent stress oracle | `160e6dd56e0ca207db10774c48c1d42089369579382986683ee46563c25ecf50` |
| Stress outputs, combined | `f3e73b9cfd4d0d9eeacfba6affefcf49babe763a30dcfeb6769d8a44eb303183` |
| Stress summary.json | `166a43a242f817b81031a111b489fb07ff9e74354472e29c403a9f445d825814` |
| Stress executive-pack.xlsx | `d94f5d785964171ad953b194dc0eec52eede561a27635994d5b098cc530ab4cd` |
| Stress executive-pack.pdf | `ad0960442b014e5b14102f7e4c4296fbc07327347f215ad31099477e6a582330` |
| Architecture SVG | `f1946ae6ddab40659aec4b5954c6510f3b865e74a8cdf191b121008ae1c68d0b` |
| Before evidence JSON | `ede0ec8b8295c22f6dc1c524aadd64a10b575efee97db5fd6c815f189c6189f1` |
| Before evidence PNG | `b3e2fb57857ffcf692a99b2599204e0daa99fedd40e411805e6448aedf2b953e` |
| After evidence JSON | `4abcf3f7e315de42574fc08bdece72cd4596f4ecbf8455ad29e3c149dde24fda` |
| After evidence PNG | `75b854f111d47802c60b51a570d639599eb6d7603456f5d076276bd0f7cbe310` |
| manifest.json | `eea8e7c417ffbff4e9aefd7346a19155e26b656efd68ec006d3956dbd3fbf2ce` |
| SHA256SUMS | `7df5d60e7c045dca270cbc67019b8d57fa98ed7f62eaa8dccabf8eded7250922` |
| Q4 input budget.csv | `05500f96afb14a9933a448fe2eda4f1c61ec147313089f254327f762bf968330` |
| Q4 input ledger.csv | `d69e3d9b2e79e5b97c41a7697d1a89dbb42c952606c45307a08fed47f576ccad` |
| Q4 input policy.json | `0db468af6d4401976eee063759ca1d4bfd326ecbafd878ee5d0f47e2b0795e06` |
| Q4 canonical policy | `38cc2b905761747b3e7337163ed7c6a4993740a176e2a397108bdbddefc218d0` |
| Q4 summary.json | `c1c59da97a0392d5aa5e6b093acbf4ac7418427427a43b852b5cadeaf8995916` |
| Q4 executive-pack.xlsx | `3cf9ddf69968105b7979dec38443b47856339b91072253caa834e699f6fc9251` |
| Q4 executive-pack.pdf | `84b4d9b849cf4b5c80324cb55293d1464d506a9c4091dd11090732c2120307fb` |
| Q4 receipt.json | `938773b1eec94ee4e1ec098cd0d3a808f7e5ded0467f3e732566844e21e741cb` |
| Benchmark outputs across three trials | `318ab7f9e64a504402858595e78a9996fb254ded011855487dcd475c09e36baf` |

The 50,000-row Huawei measurement used CPython 3.13.18 on 2026-12-10. Median times across three trials were 940 ms for reconciliation, 962 ms for the workbook, 1,003 ms for the full pack and 182 ms for policy-bound verification. The case study records throughput and peak child RSS. The machine receipt is in `.git/utility7-step4/huawei-benchmark.json` and the verified sample is in `.git/utility7-step4/release-candidate/`.

## Step 5 staged forward fix

Physical Lenovo testing of the pushed Step 4 baseline exposed three verification failures when filesystem observations shared a clock tick. The forward slice adds a second bounded read of every pack and release file. It compares the file bytes or their verified fingerprints and checks device, inode, mode, UID, GID, link count, size, mtime and ctime. The publisher also compares the full staging metadata. Each verifier reopens the directories and checks their final inventories.

The candidate has 446 unit tests and 213 targeted mutations. The 437 Step 4 test IDs and the first 202 mutation definitions retain their order. New regressions exercise mode changes, same-length overwrites and late directory entries with frozen timestamps. The ctime-only regression waits for a filesystem tick, changes permissions, and restores them before checking the new ctime.

| Current artifact | SHA-256 |
|---|---|
| Wheel | `d4b8dadd40f1ea49d776c4ba8f2f9bf8d206679b035c682d19f29032ca037c02` |
| Release manifest | `d1a41e8725ad1fc7c0c4b553a151c89ada1ee66631a41b9ca60eaeaef1d810f7` |
| Release SHA256SUMS | `382ef352ceecd199d096b6139e0a87c5272480c50405621dcd57409ef3f6dce9` |

The Step 3 fixture reports and receipts, stress digests, Q4 demo projections, architecture SVG and both PNGs retain the hashes recorded above. The rebuilt private release sample uses the current wheel and manifest. The benchmark table records the earlier Step 4 run.

## Known Edge Cases

- Negative reversals retain their sign. Cost increases are unfavorable even when the corresponding positive amount is larger than its baseline.
- Missing and explicit zero budgets differ when complete current budgets are required. Prior-period budgets are validated and counted. The current budget column uses only current-period targets.
- A zero or negative denominator yields a null basis-point measure. An absolute-cent alert can still fire.
- Executive tables include every declared dimension in policy order, including groups with no activity. Material variances use their own cents, scope and code ordering.
- Semantically equal CSVs with different row order or line endings can give the same summary and different source fingerprints.
- The publication path requires an existing operator-controlled parent and an unused destination name. Retain the three source snapshots to reproduce a receipt.

## Exact Next Atomic Step

Independent read-only agy review of the staged forward fix comes next. After acceptance and authorization, publish the forward commit, check the hosted `tests.yml` and `secret-scan.yml` runs, and repeat the clean-room gate on the physical Lenovo Debian 13 host.

## Six-step trajectory

1. Policy contract, exact-cent ledger and budget CSV ingestion, cross-footed P&L and polarity-aware variance reconciliation engine, atomic JSON pack and receipt publisher, CI and offline wheel.
2. Deterministic pure-stdlib four-sheet .xlsx executive workbook writer using ZIP_STORED, with independent XML read-back cross-foot verification.
3. Deterministic pure-stdlib multi-page vector PDF 1.4 board report, cross-artifact PDF/XLSX/JSON consistency gate, build-pack and closed-directory verify-pack CLI.
4. 50,000-row synthetic ledger stress oracle, seeded property suite, three-trial benchmark, generated docs/architecture.svg, case-study README.md, docs/CLAIMS.md and release candidate bundle.
5. Authorized GitHub push, green hosted tests.yml and secret-scan.yml, and physical Lenovo Debian 13 clean-room gate.
6. Isolated /tmp OBS walkthrough using ffmpeg -fps_mode passthrough, claims audit, v1.0.0 release, closeout/ ref and one-page Specialist Briefing.
