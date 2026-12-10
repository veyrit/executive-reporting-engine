# Executive reporting engine

A finance team closing a quarter needs to compare current actual, prior actual and current budget for each reporting line. A credit reversal changes revenue, the sign of a cost variance changes its interpretation, and an expense with a zero budget has no meaningful percentage change. This Python 3.13 CLI applies one reporting policy to all three views and publishes a JSON summary, an executive workbook, a board PDF and their receipt in one directory.

## A quarter in the books

The synthetic Q4 2026 example covers three segments, three regions and ten accounts. Its 20 journal entries include a $145.00 reversal of a customer credit. A $2,345.00 pilot expense has an explicit zero-dollar budget. It appears with an unfavorable dollar variance and an undefined percentage. The absolute-dollar threshold flags it for review.

The example closes at **$442,005.00 net revenue** and **$229,570.00 operating income**, with a **51.94% operating margin**. Its eight-page board report and four-sheet workbook carry the same amounts down to account level. The 46 material variances span accounts, segments, regions and headline lines. A variance can appear in several of those views.

![Reporting data flow from source admission through verification](docs/architecture.svg)

## Reproduce the pack

Run from a trusted checkout on Linux with CPython 3.13. The runtime uses only the standard library. The demo builds and verifies the example in a private temporary directory and prints its before and after evidence as JSON. The quarterly policy is available for inspection. [Example policy](examples/board_q4.policy.json)

```sh
python3.13 -I -B scripts/demo.py
```

The following walkthrough uses actual CLI processes. It creates synthetic inputs in a private directory, exercises each output contract, and removes the example when it exits. The installed wheel exposes the same commands through `exec-report`.

```sh
python3.13 -B - <<'PY'
from pathlib import Path
import subprocess
import sys
import tempfile
from scripts.demo import run_demo

def run(*args):
    subprocess.run([sys.executable, "-B", "-m", "exec_report", *args], check=True)

with tempfile.TemporaryDirectory(dir="/tmp") as temp:
    work = Path(temp)
    run_demo(work)
    policy = work / "policy.json"
    inputs = ["--policy", policy, "--ledger", work / "ledger.csv", "--budget", work / "budget.csv"]
    run("validate-policy", "--policy", policy)
    run("reconcile", *inputs, "--out", work / "json")
    run("build-xlsx", *inputs, "--out", work / "workbook")
    run("build-pack", *inputs, "--out", work / "board")
    run("verify-pack", "--pack-dir", work / "board", "--policy", policy)
PY
```

## Evidence for the result

- **Input admission.** The policy fixes the reporting window and dimensions. CSV admission checks column framing, transaction identities, date cutoffs, and formula prefixes concealed by whitespace. [Evidence](docs/CLAIMS.md#input-admission)
- **Financial reconciliation.** Signed integer cents flow through a seven-line P&L. The engine cross-foots account categories and both dimensional views, rounds basis points half-even, and evaluates each inclusive alert threshold. [Evidence](docs/CLAIMS.md#financial-reconciliation)
- **Visible reports.** Readers reconstruct the financial statements from worksheet cells and visible PDF text. The PDF check also ties the scorecards and chart geometry to those statements. [Evidence](docs/CLAIMS.md#visible-reports)
- **Publication and verification.** One directory rename publishes the pack. Verification checks the receipt, the closed four-file inventory, the artifact bytes and each report's agreement with JSON. Supplying the policy also replays its alert thresholds. [Evidence](docs/CLAIMS.md#publication-and-verification)
- **Scale and order.** An independent accounting model checks the full result for 50,000 postings. A second build shuffles the journal and budgets. The gate checks byte equality across all three reports and the precise changes to the source fingerprints. A seeded suite exercises 220 smaller histories under monthly and quarterly policies. Each pack is verified with and without its policy. [Evidence](docs/CLAIMS.md#scale-and-order)
- **Release evidence.** The bundle binds a wheel, the architecture diagram and before/after evidence to a manifest. Geometry tests cover the diagram, bitmap evidence and visible PDF content. [Evidence](docs/CLAIMS.md#release-evidence)

## Measured cost

**Huawei · CPython 3.13.18 · 2026-12-10 · 3 trials**

These Step 4 measurements precede the additional verification reads in the Step 5 forward fix. Each command ran in its own child process on Linux x86_64. Wall time includes interpreter startup, admitted file reads and, for builds, verified publication. Input generation is outside the timer. Throughput divides 50,000 rows by the unrounded median duration. For verification, throughput refers to the size of the originating journal. The verifier reads the published pack and policy. Peak RSS is the largest per-child high-water mark observed across the three trials. [Evidence](docs/CLAIMS.md#benchmark-method)

| Stage | Median wall time (ms) | Rows/s | Peak RSS (KiB) |
|---|---:|---:|---:|
| `reconcile_json` | 940 | 53,194 | 70,640 |
| `build_xlsx` | 962 | 51,969 | 70,320 |
| `build_full_pack` | 1,003 | 49,831 | 70,504 |
| `verify_full_pack` | 182 | 275,267 | 27,752 |

```sh
python3.13 -I -B scripts/benchmark.py --rows 50000 --trials 3
python3.13 -I -B scripts/verify_stress.py
python3.13 -I -B scripts/verify_candidate.py
```

The candidate gate runs the unit suite, targeted mutations, installed-wheel exercise, stress oracle, architecture check, release build and separate release verification. Timing measurements describe this host and workload. Artifact hashes provide the reproducibility checks.

## Trust boundaries and limitations

- **Inputs.** The operator supplies stable files in protected parents. Each source is read independently, then read again before publication. A changed length or hash triggers `SOURCE_CHANGED`. These reads cannot establish a transactional snapshot across external files.
- **Policy.** Unbound `verify-pack` checks agreement among the receipt and published reports. With `--policy`, it also binds the policy file bytes and canonical identity, matches dimensions and account order, and recomputes alert decisions. The ledger and budget fingerprints record the source snapshots observed during the build. Retain those snapshots and a trusted receipt digest for provenance.
- **Viewers.** The workbook enforces a ±900,719,925,474,099 cent limit for the IEEE-754 spreadsheet viewer domain. Its percentage cells carry ratios with four decimal places. The Base-14 PDF shows non-ASCII characters as reversible visible `\uXXXX` or `\UXXXXXXXX` escapes. An external editor re-save can invalidate the original ZIP_STORED workbook or uncompressed PDF byte digest even if the figures look the same.
- **Filesystem.** Publication requires Linux x86_64 or aarch64, a filesystem supporting `renameat2(RENAME_NOREPLACE)`, a fresh destination name and a trusted local parent directory under operator control. After checking the reports, the verifier reopens the directory, re-lists its entries and reads each file again. It compares the bytes and inode metadata across the two reads, including on filesystems where several writes can share a timestamp. These checks cover the observed reads. The operator must keep the directory protected during and after verification. The receipt itself is unsigned.
