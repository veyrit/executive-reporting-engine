"""Measure four CLI processes independently, including startup and publication."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
STAGES = ("reconcile_json", "build_xlsx", "build_full_pack", "verify_full_pack")


def _measure(args, work):
    # wait4 gives this child's high-water mark. RUSAGE_CHILDREN would also
    # include earlier stages. A file lets the child exit before we read stdout.
    with tempfile.TemporaryFile(dir=work) as output:
        start = time.monotonic_ns()
        with subprocess.Popen([sys.executable, "-E", "-s", "-B", "-m", "exec_report", *args],
                              cwd=ROOT, stdout=output, stderr=subprocess.STDOUT) as child:
            _, status, usage = os.wait4(child.pid, 0)
            elapsed = time.monotonic_ns() - start
            child.returncode = os.waitstatus_to_exitcode(status)
        output.seek(0)
        data = output.read()
    if child.returncode:
        raise RuntimeError(f"{args[0]} exited {child.returncode}: {data.decode(errors='replace').strip()}")
    return json.loads(data), elapsed, usage.ru_maxrss


def _metrics(samples, rows):
    durations = sorted(duration for duration, _ in samples)
    mid = len(durations) // 2
    median_ns = (durations[mid] + durations[~mid]) // 2
    return {"median_ms": (median_ns + 500_000) // 1_000_000,
            "rows_per_second": (rows * 1_000_000_000 + median_ns // 2) // median_ns,
            "peak_rss_kib": max(rss for _, rss in samples)}


def _receipt_digest(receipts):
    data = json.dumps(receipts, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def benchmark(rows=50_000, trials=3):
    if not 1 <= rows <= 250_000 or trials < 1:
        raise ValueError("expected 1..250000 ledger rows and at least one trial")
    samples = {stage: [] for stage in STAGES}
    digest = None
    with tempfile.TemporaryDirectory(prefix="executive-benchmark-", dir="/tmp") as temp:
        work = Path(temp)
        # Generate inputs in an unmeasured process so a large journal in the
        # benchmark driver's heap cannot contribute to the next child's RSS.
        generator = ("import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                     "from scripts.stress_data import write_stress_inputs; "
                     "write_stress_inputs(Path(sys.argv[2]), int(sys.argv[3]))")
        subprocess.run([sys.executable, "-I", "-B", "-c", generator, ROOT, work, str(rows)], check=True)
        policy = work / "policy.json"
        args = ["--policy", policy, "--ledger", work / "ledger.csv", "--budget", work / "budget.csv"]
        for trial in range(trials):
            output = work / str(trial)
            output.mkdir(mode=0o700)
            full = output / "full"
            commands = (["reconcile", *args, "--out", output / "json"],
                        ["build-xlsx", *args, "--out", output / "xlsx"],
                        ["build-pack", *args, "--out", full],
                        ["verify-pack", "--pack-dir", full, "--policy", policy])
            receipts = {}
            for stage, command in zip(STAGES, commands, strict=True):
                receipt, elapsed, peak = _measure(command, work)
                receipts[stage] = receipt
                samples[stage].append((elapsed, peak))
            if (any(receipts[name]["ledger_rows"] != rows for name in STAGES[:3])
                    or receipts["verify_full_pack"]["policy_bound"] is not True
                    or receipts["verify_full_pack"]["artifacts_verified"] != 3):
                raise ValueError("benchmark fixture or verification drift")
            current = _receipt_digest(receipts)
            if digest is not None and digest != current:
                raise ValueError("benchmark trial outputs differ")
            digest = current
    return {"python_version": platform.python_version(), "platform_system": platform.system(),
            "platform_machine": platform.machine(), "trials": trials, "ledger_rows": rows,
            "stages": {stage: _metrics(values, rows) for stage, values in samples.items()},
            "deterministic_sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    try:
        receipt = benchmark(args.rows, args.trials)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(receipt, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
