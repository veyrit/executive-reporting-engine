"""Exercise the closed pack against independent trial balances and changed input order."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import stress_data as model


ORACLE_SHA256 = "160e6dd56e0ca207db10774c48c1d42089369579382986683ee46563c25ecf50"
OUTPUTS_SHA256 = "f3e73b9cfd4d0d9eeacfba6affefcf49babe763a30dcfeb6769d8a44eb303183"
ARTIFACTS = ("summary.json", "executive-pack.xlsx", "executive-pack.pdf")


class StressError(ValueError):
    """An observed CLI or financial result differs from the oracle."""


def require(ok, message):
    if not ok:
        raise StressError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run_cli(*args):
    bootstrap = "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('exec_report',run_name='__main__')"
    return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, ROOT, *args],
                          capture_output=True, check=False)


def checked(*args):
    result = run_cli(*args)
    require(result.returncode == 0 and not result.stderr, f"{args[0]} failed: {result.stderr!r}")
    return json.loads(result.stdout)


def check_rejection(result, diagnostic, out=None):
    require(result.returncode == 2, "expected exit 2")
    require(not result.stdout and len(result.stderr.splitlines()) == 1 and diagnostic in result.stderr,
            "unexpected rejection diagnostic")
    if out is not None:
        require(not out.exists() and not list(out.parent.glob(".stage-*")), "residual publication")


def build_args(paths, out):
    policy, ledger, budget = paths
    return ("build-pack", "--policy", policy, "--ledger", ledger, "--budget", budget, "--out", out)


def fingerprints(directory):
    return {name: digest((directory / name).read_bytes()) for name in ARTIFACTS}


def check_pack(pack, verified, expected):
    actual = json.loads((pack / "summary.json").read_bytes())
    require(actual == expected, "oracle disagreement")
    require(verified["artifacts_verified"] == 3 and verified["policy_bound"] is True, "incomplete verification")
    observed = fingerprints(pack)
    for name, key in zip(ARTIFACTS, ("summary_sha256", "xlsx_sha256", "pdf_sha256"), strict=True):
        require(verified[key] == observed[name], "verification digest disagreement")
    return observed


def shuffle_csv(path, rng):
    header, *rows = path.read_bytes().splitlines(keepends=True)
    rng.shuffle(rows)
    path.write_bytes(header + b"".join(rows))


def check_permutation(first, second, paths):
    for name in ARTIFACTS:
        require((first / name).read_bytes() == (second / name).read_bytes(), "row permutation changed an artifact")
    original = json.loads((first / "receipt.json").read_bytes())
    shuffled = json.loads((second / "receipt.json").read_bytes())
    for name, path in zip(("ledger", "budget"), paths[1:], strict=True):
        after = digest(path.read_bytes())
        require(original["inputs"][name]["sha256"] != after, "source order did not change")
        original["inputs"][name]["sha256"] = after
    require(original == shuffled, "permutation changed other receipt fields")


def _invalid_inputs(paths, out):
    # Each bad journal is a complete file containing one malformed posting.
    # Retain the full 50,000 rows while editing near the front for prompt rejection.
    _, ledger, budget = paths
    original = ledger.read_bytes()
    header, first, second, tail = original.split(b"\n", 3)
    fields = first.split(b",")
    cases = ((0, second.split(b",", 1)[0], b"DUPLICATE_ENTRY_ID"),
             (1, b"2024-Q1", b"OUT_OF_SCOPE_PERIOD"), (2, b"2026-07-11", b"PERIOD_DATE_MISMATCH"),
             (7, b"  =CELL", b"FORMULA_INJECTION_RISK"), (7, b'bad"quote', b"INVALID_CSV"),
             (6, b"-0.00", b"INVALID_AMOUNT"))
    for index, value, code in cases:
        edited = fields.copy()
        edited[index] = value
        ledger.write_bytes(b"\n".join([header, b",".join(edited), second, tail]))
        check_rejection(run_cli(*build_args(paths, out)), code, out)
    ledger.write_bytes(original)
    targets = budget.read_bytes()
    reduced = [line for line in targets.splitlines(keepends=True) if b",pilot," not in line]
    budget.write_bytes(b"".join(reduced))
    check_rejection(run_cli(*build_args(paths, out)), b"MISSING_BUDGET_TARGET", out)
    budget.write_bytes(targets)


def drift_amount(value):
    """Add one cent to the chosen positive canonical fixture amount."""
    whole, fraction = value.decode("ascii").split(".")
    require(whole.isdigit() and len(fraction) == 2, "expected positive target cell")
    return model.amount(100 * int(whole) + int(fraction) + 1).encode("ascii")


def workbook_drift(raw):
    result = BytesIO()
    with ZipFile(BytesIO(raw)) as source, ZipFile(result, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                pattern = rb'(<c r="D9" s="3"><v>)([0-9]+\.[0-9]{2})(</v></c>)'
                data, edits = re.subn(pattern, lambda m: m[1] + drift_amount(m[2]) + m[3], data)
                require(edits == 1, "missing headline amount cell")
            target.writestr(info, data)
    return result.getvalue()


def pdf_drift(raw):
    # The first KPI value is the next displayed Tj after its caption. Changing
    # the same number of bytes retains every original stream length and offset.
    pattern = rb'(\(Net Revenue\) Tj ET\n[^\n]*?\()([0-9]+\.[0-9]{2})(\) Tj ET)'
    edited, changes = re.subn(pattern, lambda m: m[1] + drift_amount(m[2]) + m[3], raw)
    require(changes == 1 and len(edited) == len(raw), "missing or resized KPI amount")
    return edited


def _invalid_pack(pack, policy):
    verify = ("verify-pack", "--pack-dir", pack, "--policy", policy)
    receipt_file = pack / "receipt.json"
    receipt_raw = receipt_file.read_bytes()
    for name, transform, code in (("executive-pack.xlsx", workbook_drift, b"CROSS_FOOT"),
                                  ("executive-pack.pdf", pdf_drift, b"PDF_KPI")):
        path = pack / name
        original = path.read_bytes()
        edited = transform(original)
        path.write_bytes(edited)
        receipt = json.loads(receipt_raw)
        receipt["artifacts"][name] = {"bytes": len(edited), "sha256": digest(edited)}
        receipt_file.write_bytes(model.canonical_bytes(receipt) + b"\n")
        check_rejection(run_cli(*verify), code)
        path.write_bytes(original)
        receipt_file.write_bytes(receipt_raw)
    extra = pack / "undeclared.csv"
    extra.write_bytes(b"unused\n")
    check_rejection(run_cli(*verify), b"inventory")
    extra.unlink()


def check_pins(oracle_pin, outputs_pin):
    require(oracle_pin == ORACLE_SHA256, "stress oracle pin mismatch: " + oracle_pin)
    require(outputs_pin == OUTPUTS_SHA256, "stress outputs pin mismatch: " + outputs_pin)


def exercise(work):
    history = model.generate_history()
    expected = model.reference_summary(history)
    paths = model.write_history(work, history)
    first, second = work / "original", work / "permuted"
    first_build = checked(*build_args(paths, first))
    require(first_build["ledger_rows"] == model.ROWS, "ledger count mismatch")
    verified = checked("verify-pack", "--pack-dir", first, "--policy", paths[0])
    observed = check_pack(first, verified, expected)
    _invalid_inputs(paths, work / "rejected")
    _invalid_pack(first, paths[0])

    rng = random.Random(model.SEED)
    for path in paths[1:]:
        shuffle_csv(path, rng)
    checked(*build_args(paths, second))
    checked("verify-pack", "--pack-dir", second, "--policy", paths[0])
    check_permutation(first, second, paths)
    return digest(model.canonical_bytes(expected)), observed


def main():
    with tempfile.TemporaryDirectory(prefix="executive-stress-", dir="/tmp") as temp:
        oracle_pin, observed = exercise(Path(temp))
    outputs_pin = digest(model.canonical_bytes(observed))
    check_pins(oracle_pin, outputs_pin)
    print("STRESS ARTIFACTS", model.canonical_bytes(observed).decode("ascii"))
    print(f"STRESS PASS rows={model.ROWS} seed={model.SEED} oracle_sha256={oracle_pin} outputs_sha256={outputs_pin}")


if __name__ == "__main__":
    main()
