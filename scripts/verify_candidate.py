"""Run the release gates using only explicitly copied inputs in private temporary storage."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]


def copy_inputs(source, target):
    files = [source / "pyproject.toml", source / "LICENSE"]
    for group in ("exec_report", "scripts", "tests"):
        files.extend(sorted((source / group).glob("*.py")))
    for path in files:
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)


def environment(work):
    return {"PATH": os.defpath, "HOME": str(work), "TMPDIR": str(work), "LC_ALL": "C", "TZ": "UTC",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PIP_NO_INDEX": "1",
            "GIT_PAGER": "cat", "GH_PAGER": "cat"}


def verify(work):
    started = time.monotonic()
    tree = work / "source"
    tree.mkdir(mode=0o700)
    copy_inputs(ROOT, tree)
    times = {}

    def gate(name, *args):
        before = time.monotonic()
        result = subprocess.run([sys.executable, "-I", "-B", *args], cwd=tree, env=environment(work),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        times[name] = round(time.monotonic() - before, 3)
        print(result.stdout, end="", flush=True)
        if result.returncode:
            raise SystemExit(f"candidate gate failed: {name}")
        return result.stdout

    unit = gate("unittest", "-m", "unittest", "discover", "-s", "tests", "-t", ".")
    tests = re.search(r"^Ran (\d+) tests in ", unit, re.MULTILINE)
    if tests is None or int(tests[1]) < 341 or unit.splitlines()[-1] != "OK":
        raise SystemExit("incomplete unit suite")
    output = gate("mutations", "scripts/verify_mutations.py")
    killed = re.search(r"^MUTATIONS PASS (\d+)/(\d+); clean controls passed before and after$", output, re.MULTILINE)
    if killed is None or killed[1] != killed[2] or int(killed[2]) < 148:
        raise SystemExit("incomplete mutation gate")
    wheel = gate("wheel", "scripts/verify_wheel.py")
    def digest(label):
        hits = re.findall(r"^" + label + r" PASS ([0-9a-f]{64})$", wheel, re.MULTILINE)
        if len(hits) != 1:
            raise SystemExit(f"missing {label} digest")
        return hits[0]
    pages = re.findall(r"^PDF PAGES ([0-9]+)$", wheel, re.MULTILINE)
    if len(pages) != 1 or int(pages[0]) < 2:
        raise SystemExit("missing multi-page PDF measurement")
    report = {"pdf_pages": int(pages[0]), "tests": int(tests[1]), "mutations": int(killed[2]), "wheel_sha256": digest("WHEEL"),
              "summary_sha256": digest("SUMMARY"), "xlsx_sha256": digest("XLSX"),
              "reconcile_receipt_sha256": digest("RECEIPT"), "xlsx_receipt_sha256": digest("PACK_RECEIPT"),
              "pdf_sha256": digest("PDF"), "full_receipt_sha256": digest("FULL_RECEIPT"),
              "stage_wall_seconds": times,
              "gate_wall_seconds": round(time.monotonic() - started, 3)}
    pending = work / "candidate.json.tmp"
    with pending.open("x", encoding="ascii") as stream:
        json.dump(report, stream, sort_keys=True, separators=(",", ":"), allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, work / "candidate.json")
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    print((work / "candidate.json").read_text("ascii"), end="")


def main():
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 13):
        raise SystemExit("CPython 3.13 required")
    with tempfile.TemporaryDirectory(prefix="executive-candidate-", dir="/tmp") as temp:
        verify(Path(temp))
    print("CANDIDATE GATES PASS")


if __name__ == "__main__":
    main()
