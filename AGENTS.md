# Executive reporting engine

The runtime uses CPython 3.13 and its standard library. Invoke `python3.13 -B -m exec_report` from a trusted source checkout or use the wheel's `exec-report` command. The build commands take explicit policy, ledger, budget and output paths.

```sh
exec-report validate-policy --policy policy.json
exec-report reconcile --policy policy.json --ledger ledger.csv --budget budget.csv --out json-pack
exec-report build-xlsx --policy policy.json --ledger ledger.csv --budget budget.csv --out workbook-pack
exec-report build-pack --policy policy.json --ledger ledger.csv --budget budget.csv --out board-pack
exec-report verify-pack --pack-dir board-pack --policy policy.json
```

## Input contract

`policy.py` reads at most 256 KiB for a policy. It validates a closed JSON schema, rejects duplicate keys, checks strict scalar types and limits nesting to 16 containers. The policy chooses one currency, monthly or quarterly reporting periods, byte and row limits, and the display order of segments, regions and accounts. Its identity is the SHA-256 of compact sorted ASCII JSON. The receipt also binds the exact input bytes, so a whitespace change to a policy can change the receipt while preserving its policy identity.

`ledger.py` validates CSV quote framing, column order and row width before admitting typed rows. Both inputs use bounded `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` descriptor reads and require regular files. Policy and CSV checkout files may be 0644 or 0664. UTF-8 decoding is strict. A BOM, NUL, duplicate identity, unrecognized dimension or period outside the window aborts the run. Actuals require a valid calendar date within the declared period. Budget keys are unique by period, account, segment and region.

Use canonical signed amounts with exactly two decimal places and no surrounding whitespace. A negative amount represents a financial reversal. Negative zero, exponents, plus signs, currency symbols and thousands separators are invalid. Titles, labels and memos are checked for control characters, noncharacters and spreadsheet formula prefixes, including prefixes concealed by leading whitespace. Transaction IDs and dimensions have separate allowlisted token grammars.

## Financial arithmetic

`reconcile.py` aggregates signed integer cents by account, segment and region. Subtract contra revenue from gross revenue, subtract COGS to obtain gross profit, then subtract operating expense to obtain operating income. The same waterfall applies to current actuals, prior actuals and current budget. Positive costs represent deductions. A current budget row can contribute even when the tuple has no actuals. When complete budgets are required, a current actual tuple needs an explicit budget even if its entries sum to zero.

Changes in revenue or profit are favorable when positive. Changes in contra revenue, COGS or operating expense are favorable when negative. Both variance columns use actual minus baseline. Basis points use Decimal at precision 50 and ROUND_HALF_EVEN at the whole basis point. All financial amounts and published ratios use integers, with JSON null for percentages whose denominator is zero or negative. No financial calculation uses float. The absolute cents threshold can trigger an alert even when no percentage exists. Either threshold is inclusive.

The cross-foot check runs before returning the summary. For each of the seven headline lines it checks sums over every segment and separately every region for the three amount columns and both cent delta columns. Category totals reconcile to the accounts. It checks all three derived waterfall identities within each statement. Margins and percentage changes are computed from each slice's own totals. The material variance list retains distinct scopes and sorts by descending absolute cents, then scope and code.

## Executive workbook

`build-xlsx` emits `executive-pack.xlsx`, `summary.json` and `receipt.json`. The Executive Summary sheet gives report metadata, the seven P&L lines, margins and the sorted list of material variances. Segment Variance and Region Variance include every policy group and its margins. Account Detail retains policy account order. All measures are literal cell values. Cents use two decimal places and percentages store four-place ratios. A nonpositive denominator gives the inline text `N/A`. The workbook accepts amounts through ±900,719,925,474,099 cents and ratios with at most seven whole digits.

`verify_xlsx_bytes` checks the closed nine-part OpenXML package, internal workbook relationships, bounded XML, cell coordinates, types and text before reconstructing the summary from worksheet values. It checks statement identities, account and dimension totals, variance calculations, margins and agreement between alert flags and the material-variance table. The policy supplies the materiality thresholds. Passing the reconciliation summary also checks those policy decisions, metadata and ordering against the inputs. The CLI requires that comparison to succeed before opening a staging directory.

## Board report and pack verification

`build-pack` adds `executive-pack.pdf` to the workbook, summary and receipt. The landscape PDF opens with four KPIs, the headline statement, margins and a vector budget-variance chart. Later pages carry every segment, region, account and material alert. Base-14 fonts display printable ASCII directly. A Unicode character outside printable ASCII appears as a visible `\uXXXX` or `\UXXXXXXXX` escape, and a literal backslash is doubled. This convention preserves labels across viewers and lets the reader recover their original spelling.

The PDF reader follows the byte offsets in the cross-reference table and validates the page tree, resources, uncompressed stream lengths and visible drawing commands. It reconstructs the report from page text, checks the chart and scorecards, and verifies the financial identities against the values on those pages. Both document readers must reproduce the reconciled summary before publication.

`verify-pack --pack-dir DIR` opens the pack with directory-relative descriptors and checks its exact four filenames, ownership, modes and link counts. It bounds each read, validates the receipt and JSON summary, hashes the three artifacts, and compares the independent PDF and workbook reconstructions with the JSON. Supplying `--policy` also binds the observed policy bytes and canonical identity, compares metadata and dimension definitions, and recomputes materiality using the policy thresholds. The verification receipt includes the page count, artifact digests and whether the policy was supplied. Ledger and budget fingerprints identify the source snapshots recorded at publication.

## Publication and operator boundary

`publish.py` walks the output parent with directory descriptors and `O_NOFOLLOW`. It stages the canonical ASCII JSON summary and receipt with a final newline, alongside the requested workbook and PDF. The receipt binds each artifact by name, byte count and SHA-256. Staging uses mode 0700 directories and exclusive, single-link, mode 0600 files. It re-reads each source under its original byte cap and compares length and SHA-256. A fresh directory descriptor is used to verify the exact inventory, file properties and contents. After file and directory fsyncs, Linux `renameat2(RENAME_NOREPLACE)` publishes the directory and the publisher fsyncs its parent. Choose a fresh output name on a local Linux x86_64 or aarch64 filesystem supporting these operations.

The operator controls the policy, currency and category assignments, source parents, and the output filesystem. Keep source contents and names stable through publication. The three separate reads and rechecks do not constitute a transactional snapshot of an external system. Keep the destination parent protected from other writers, including processes running under the same UID. Protect receipts alongside their source records. The receipt binds the observed bytes and counts and contains no transaction detail or memo text.

## Reproducibility

Run `python3.13 -I -B scripts/verify_candidate.py`. Its private 0700 workspace under `/tmp` contains the test inputs, mutation copies, two wheel builds, a pip-free venv and the atomic candidate report. The gate prints its measurements before removing the workspace. The mutation runner requires assertion failures and zero errors, with clean suite controls on both sides.

Use canonical sorted ASCII JSON, deterministic array order and SHA-256 over the resulting bytes. Normalize wheel entries to ZIP_STORED, the 1980-01-01 epoch and regular-file mode 0644, with RECORD last. Verify source and installed CLI output bytes on the same fixture. Gate both a 0022 working tree and a staged-index export under 0002 for Debian-style 0664 files and 0775 directories. Exclude clocks, directory enumeration order and system-dependent compression bytes from reproducibility pins. The workbook uses ZIP_STORED with fixed member order, timestamps and permissions. The PDF uses integer geometry, fixed font resources and an offset table derived from the emitted bytes. Candidate runs compare source and installed CLI outputs for all five commands. Pins cover the wheel, PDF, workbook, JSON summary and each of the three publication receipts. See STATE.md for the candidate counts and pins.

## Step 4 release candidate

Step 3 was committed as `6a51e2968c70e8113caa67e1c385807b7fb25f1a`. Step 4 exercises that runtime against an independent trial balance, 220 seeded monthly and quarterly histories, and a separate 50,000-row journal. Run the seven gates in order with `python3.13 -I -B scripts/verify_candidate.py`. The gate measures elapsed time for each stage and writes the digests to its temporary `candidate.json`.

Use `scripts/architecture.py --check` to verify the tracked drawing against the generator and check the padding around every label. The quarterly demo builds and verifies a pack from the example policy. The release builder uses its before and after projections for the evidence cards. PNG pixels use uncompressed DEFLATE blocks with fixed block boundaries and independently calculated checksums. Tests check the visible positions on both evidence cards and the pages of both sample PDFs.

Measure the four CLI stages using `python3.13 -I -B scripts/benchmark.py --rows 50000 --trials 3`. Compare artifact and receipt hashes across trials. Keep host-specific durations and resource measurements outside reproducibility pins. Store the Huawei measurement and verified release sample under the private `.git/utility7-step4/` directory.

Use `python3.13 -I -B scripts/release_candidate.py --out DIR` with a fresh destination and `python3.13 -I -B scripts/release_candidate.py --verify DIR --manifest-sha256 HASH` for separate verification. The bundle includes the wheel, diagram, evidence JSON and PNGs, manifest and checksums. The source index carries only the generators, tests, example policy and documentation. Step 5 requires authorization for the GitHub push, successful hosted tests and secret scanning, and a physical Lenovo Debian 13 clean-room run.
