"""A mutation passes only when its targeted test records an assertion failure."""
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.verify_candidate import copy_inputs, environment


def probe(name):
    suite = (unittest.defaultTestLoader.discover("tests", top_level_dir=".")
             if name == "all" else unittest.defaultTestLoader.loadTestsFromName(name))
    result = unittest.TestResult()
    suite.run(result)
    print(json.dumps({"ran": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
                      "skipped": len(result.skipped) + len(result.expectedFailures) + len(result.unexpectedSuccesses),
                      "details": [f"{test}: {trace.splitlines()[-1]}" for test, trace in result.errors + result.failures]}))


def run_test(tree, name):
    command = [sys.executable, "-I", "-B", tree / "scripts/verify_mutations.py", "--probe", name]
    result = subprocess.run(command, cwd=tree, env=environment(tree), capture_output=True,
                            text=True, check=True, timeout=120)
    return json.loads(result.stdout)


def control(tree):
    result = run_test(tree, "all")
    if result["ran"] < 446 or any(result[k] for k in ("failures", "errors", "skipped")):
        raise RuntimeError(f"clean control failed: {result}")
    return result["ran"]


def check_case(job):
    clean, module, test, before, after = job
    with tempfile.TemporaryDirectory(prefix="mutant-", dir=clean.parent) as temp:
        tree = Path(temp)
        copy_inputs(clean, tree)
        relative = module if module.startswith("scripts/") else "exec_report/" + module
        path = tree / (relative + ".py")
        source = path.read_text("utf-8")
        if before == after or source.count(before) != 1:
            return test, "mutation needs a unique source fragment"
        mutated = source.replace(before, after, 1)
        try:
            compile(mutated, str(path), "exec")
            path.write_text(mutated, "utf-8")
            result = run_test(tree, test)
        except (SyntaxError, subprocess.SubprocessError, ValueError) as exc:
            return test, str(exc)
        if result["ran"] != 1 or result["errors"] or result["skipped"] or not result["failures"]:
            return test, f"missing assertion kill: {result}"
        return test, None


def main():
    from tests import (test_cli, test_ledger, test_pdf_pack, test_policy, test_publish, test_reconcile,
                       test_verify_pack, test_xlsx_pack)
    cases = [case for suite in (test_policy, test_ledger, test_reconcile, test_publish)
             for case in suite.MUTATIONS]
    cases.extend(test_xlsx_pack.MUTATIONS)
    for suite in (test_pdf_pack, test_verify_pack, test_cli):
        cases.extend(suite.MUTATIONS)
    from tests import test_architecture, test_release_candidate, test_stress
    for suite in (test_stress, test_architecture, test_release_candidate):
        cases.extend(suite.MUTATIONS)
    for suite in (test_verify_pack, test_release_candidate, test_publish):
        cases.extend(suite.FORWARD_MUTATIONS)
    if len(cases) < 213 or len(set(cases)) != len(cases):
        raise SystemExit("incomplete or duplicate mutation definitions")
    with tempfile.TemporaryDirectory(prefix="executive-mutations-", dir="/tmp") as temp:
        clean = Path(temp) / "control"
        clean.mkdir(mode=0o700)
        copy_inputs(ROOT, clean)
        count = control(clean)
        with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as workers:
            results = list(workers.map(check_case, [(clean, *case) for case in cases]))
        for test, failure in results:
            print(f"FAILED {test}: {failure}" if failure else f"KILLED {test}")
        if control(clean) != count or any(failure for _, failure in results):
            raise SystemExit("mutation verification failed")
    print(f"MUTATIONS PASS {len(cases)}/{len(cases)}; clean controls passed before and after")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(sys.argv[2])
    else:
        main()
