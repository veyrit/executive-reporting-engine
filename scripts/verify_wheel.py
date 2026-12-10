"""Build twice, inspect the archive, and run the installed and source CLIs offline."""
import base64
import csv
import hashlib
import io
import json
import os
from email.parser import BytesParser
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv
from zipfile import ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from exec_report.pdf_pack import pdf_page_count
from exec_report.xlsx_pack import verify_xlsx_bytes
from tests.fixtures import write_fixture

FILENAME = "executive_reporting_engine-1.0.0-py3-none-any.whl"
INFO = "executive_reporting_engine-1.0.0.dist-info/"
MODULES = {"__init__", "__main__", "cli", "ledger", "pdf_pack", "policy", "publish", "reconcile",
           "verify_pack", "xlsx_pack"}
WHEEL_SHA256 = "d4b8dadd40f1ea49d776c4ba8f2f9bf8d206679b035c682d19f29032ca037c02"
SUMMARY_SHA256 = "532026a31d09e228064d0c14c817461cfcd8659571a98c91dd81f1d6c24cab26"
RECEIPT_SHA256 = "9f74bcb81f63ba139c595d8bad4080a2e0a98327b83f66ab725ac18ba5623d38"
XLSX_SHA256 = "40dca2764182b74d0a5319b3fd4f8167c33897dd8f4e7b20a4643edc763d267a"
XLSX_RECEIPT_SHA256 = "6a1a95e855df763a417563ff15eb212f924065be471f6c7dbe23507889858a22"
PDF_SHA256 = "76bf5385ae5693326fbeca5170bf17f4caf4cac3788b35f14472650a629f2695"
FULL_RECEIPT_SHA256 = "9ceb53a14f1a06d52619721675382f5b02e704afc13891125ccf214715d3502c"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(command, cwd, env):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"wheel verification command exited {result.returncode}: "
                           + result.stderr.decode("utf-8", "replace").strip())
    require(not result.stderr, "unexpected stderr")
    return result.stdout


def build(work, name, mask, timezone, env):
    copy = work / name
    copy.mkdir(mode=0o700)
    previous = os.umask(mask)
    try:
        for path in [ROOT / "LICENSE", ROOT / "pyproject.toml", ROOT / "scripts/build_wheel.py",
                     *sorted((ROOT / "exec_report").glob("*.py"))]:
            target = copy / path.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        program = """import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "scripts"))
import build_wheel as backend
assert backend.get_requires_for_build_wheel() == []
prepared = None
if sys.argv[1] == 'prepared':
    Path('metadata').mkdir()
    prepared = Path('metadata') / backend.prepare_metadata_for_build_wheel('metadata')
print(backend.build_wheel('.', metadata_directory=prepared))
"""
        out = run([sys.executable, "-I", "-B", "-c", program, name], copy, dict(env, TZ=timezone))
    finally:
        os.umask(previous)
    require(out.decode("ascii").strip() == FILENAME, "unexpected wheel filename")
    return copy / FILENAME


def inspect_wheel(wheel):
    expected = {f"exec_report/{module}.py" for module in MODULES}
    expected.update(INFO + name for name in ("METADATA", "WHEEL", "licenses/LICENSE", "entry_points.txt"))
    record = INFO + "RECORD"
    with ZipFile(wheel) as archive:
        require(archive.namelist() == [*sorted(expected), record], "wheel inventory or member order")
        for member in archive.infolist():
            require(member.compress_type == ZIP_STORED and member.date_time == (1980, 1, 1, 0, 0, 0)
                    and member.create_system == 3 and member.external_attr == 0o100644 << 16,
                    "wheel member metadata")
        records = list(csv.reader(io.StringIO(archive.read(record).decode("ascii")), strict=True))
        require(records[-1] == [record, "", ""] and [row[0] for row in records[:-1]] == sorted(expected),
                "wheel RECORD inventory")
        for name, value, size in records[:-1]:
            data = archive.read(name)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            require(value == "sha256=" + digest and size == str(len(data)), "wheel RECORD mismatch")
        project = BytesParser().parsebytes(archive.read(INFO + "METADATA"))
        fields = {"Metadata-Version": "2.4", "Name": "executive-reporting-engine", "Version": "1.0.0",
                  "Requires-Python": ">=3.13,<3.14", "License-Expression": "MIT", "License-File": "LICENSE"}
        require(all(project.get_all(key) == [val] for key, val in fields.items())
                and not project.get_all("Requires-Dist"), "distribution metadata")
        tags = BytesParser().parsebytes(archive.read(INFO + "WHEEL"))
        require(tags["Wheel-Version"] == "1.0" and tags["Root-Is-Purelib"] == "true"
                and tags.get_all("Tag") == ["py3-none-any"], "wheel tags")
        require(archive.read(INFO + "entry_points.txt") ==
                b"[console_scripts]\nexec-report = exec_report.cli:main\n", "CLI entry point")
        require(archive.read(INFO + "licenses/LICENSE") == (ROOT / "LICENSE").read_bytes(), "wheel license")
        for module in MODULES:
            name = f"exec_report/{module}.py"
            require(archive.read(name) == (ROOT / name).read_bytes(), "packaged source mismatch")


def install(work, wheel, env):
    directory = work / "venv"
    venv.EnvBuilder(with_pip=False).create(directory)
    python = directory / "bin/python"
    purelib = Path(os.fsdecode(run([python, "-I", "-B", "-c",
                                    "import sysconfig;print(sysconfig.get_path('purelib'))"], work, env)).strip())
    require(purelib.is_relative_to(directory), "venv install path")
    with ZipFile(wheel) as archive:
        archive.extractall(purelib)  # inspect_wheel validated every member against the allowlist.
    origin = run([python, "-I", "-B", "-c", "import exec_report,importlib.util;"
                  "assert importlib.util.find_spec('pip') is None;print(exec_report.__file__)"], work, env)
    require(Path(os.fsdecode(origin).strip()).samefile(purelib / "exec_report/__init__.py"), "installed origin")
    launcher = directory / "bin/exec-report"
    launcher.write_text(f"#!{python} -I\nfrom exec_report.cli import main\nraise SystemExit(main())\n")
    launcher.chmod(0o755)
    return [str(launcher)]


def exercise(work, command, env):
    policy, ledger, budget = write_fixture(work)
    validated = run([*command, "validate-policy", "--policy", policy], work, env)
    out = work / "pack"
    stdout = run([*command, "reconcile", "--policy", policy, "--ledger", ledger,
                  "--budget", budget, "--out", out], work, env)
    summary = (out / "summary.json").read_bytes()
    receipt = (out / "receipt.json").read_bytes()
    cli = json.loads(stdout)
    require(cli["current_net_revenue_cents"] == 155500 and cli["current_operating_income_cents"] == 65497
            and cli["ledger_rows"] == 9 and cli["summary_sha256"] == sha(summary)
            and cli["receipt_sha256"] == sha(receipt), "fixture reconciliation")
    require(json.loads(validated)["policy_sha256"] == cli["policy_sha256"], "policy receipt drift")
    require(sha(receipt) == RECEIPT_SHA256, "Step 1 receipt pin mismatch")
    pack = work / "pack-xlsx"
    pack_stdout = run([*command, "build-xlsx", "--policy", policy, "--ledger", ledger,
                       "--budget", budget, "--out", pack], work, env)
    require({p.name for p in pack.iterdir()} == {"summary.json", "receipt.json", "executive-pack.xlsx"},
            "workbook pack inventory")
    workbook = (pack / "executive-pack.xlsx").read_bytes()
    pack_receipt = (pack / "receipt.json").read_bytes()
    require((pack / "summary.json").read_bytes() == summary, "workbook summary drift")
    verify_xlsx_bytes(workbook, json.loads(summary))
    binding = {"sha256": sha(workbook), "bytes": len(workbook)}
    original_receipt = json.loads(receipt)
    original_receipt["artifacts"]["executive-pack.xlsx"] = binding
    require(json.loads(pack_receipt) == original_receipt, "workbook receipt binding")
    require(json.loads(pack_stdout) == (cli | {"xlsx_sha256": sha(workbook),
                                               "receipt_sha256": sha(pack_receipt)}), "workbook CLI receipt")
    require(sha(pack_receipt) == XLSX_RECEIPT_SHA256, "Step 2 receipt pin mismatch")
    full = work / "full-pack"
    full_stdout = run([*command, "build-pack", "--policy", policy, "--ledger", ledger,
                       "--budget", budget, "--out", full], work, env)
    verify_stdout = run([*command, "verify-pack", "--pack-dir", full, "--policy", policy], work, env)
    require({p.name for p in full.iterdir()} ==
            {"summary.json", "receipt.json", "executive-pack.xlsx", "executive-pack.pdf"}, "full pack inventory")
    require((full / "summary.json").read_bytes() == summary and
            (full / "executive-pack.xlsx").read_bytes() == workbook, "full pack summary or workbook drift")
    pdf = (full / "executive-pack.pdf").read_bytes()
    full_receipt = (full / "receipt.json").read_bytes()
    original_receipt["artifacts"]["executive-pack.pdf"] = {"bytes": len(pdf), "sha256": sha(pdf)}
    require(json.loads(full_receipt) == original_receipt, "full pack receipt binding")
    expected_build = json.loads(pack_stdout) | {"pdf_sha256": sha(pdf), "receipt_sha256": sha(full_receipt)}
    require(json.loads(full_stdout) == expected_build, "full pack CLI receipt")
    expected_verify = dict(expected_build, artifacts_verified=3, pdf_pages=pdf_page_count(pdf), policy_bound=True)
    del expected_verify["ledger_rows"]
    require(json.loads(verify_stdout) == expected_verify, "full pack verification receipt")
    return {"validation": validated, "reconciliation": stdout, "summary": summary, "receipt": receipt,
            "workbook": workbook, "xlsx_receipt": pack_receipt, "build_xlsx": pack_stdout,
            "pdf": pdf, "full_receipt": full_receipt, "build_pack": full_stdout, "verify_pack": verify_stdout}


def main():
    with tempfile.TemporaryDirectory(prefix="executive-wheel-", dir="/tmp") as temp:
        work = Path(temp)
        env = {"PATH": os.defpath, "LC_ALL": "C", "HOME": temp, "TMPDIR": temp, "PIP_NO_INDEX": "1",
               "GIT_PAGER": "cat", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
        first = build(work, "prepared", 0o022, "UTC", env)
        second = build(work, "direct", 0o002, "Pacific/Honolulu", env)
        raw = first.read_bytes()
        require(raw == second.read_bytes(), "wheel builds differ")
        inspect_wheel(first)
        installed = install(work, first, env)
        source = [sys.executable, "-I", "-B", "-c", "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
                  "runpy.run_module('exec_report',run_name='__main__')", str(work / "prepared")]
        results = []
        for name, command in (("source-cli", source), ("installed-cli", installed)):
            directory = work / name
            directory.mkdir(mode=0o700)
            results.append(exercise(directory, command, env))
        require(results[0] == results[1], "source and installed outputs differ")
        outputs = results[0]
        summary_digest = sha(outputs["summary"])
        wheel_digest = sha(raw)
        require(summary_digest == SUMMARY_SHA256, f"summary pin mismatch: {summary_digest}")
        require(wheel_digest == WHEEL_SHA256, f"wheel pin mismatch: {wheel_digest}")
        xlsx_digest = sha(outputs["workbook"])
        require(xlsx_digest == XLSX_SHA256, f"XLSX pin mismatch: {xlsx_digest}")
        pdf_digest = sha(outputs["pdf"])
        full_receipt_digest = sha(outputs["full_receipt"])
        require(pdf_digest == PDF_SHA256, f"PDF pin mismatch: {pdf_digest}")
        require(full_receipt_digest == FULL_RECEIPT_SHA256, f"full receipt pin mismatch: {full_receipt_digest}")
        print("PDF PASS", pdf_digest)
        print("FULL_RECEIPT PASS", full_receipt_digest)
        print("PDF PAGES", json.loads(outputs["verify_pack"])["pdf_pages"])
        print("XLSX PASS", xlsx_digest)
        print("RECEIPT PASS", sha(outputs["receipt"]))
        print("PACK_RECEIPT PASS", sha(outputs["xlsx_receipt"]))
        print("SUMMARY PASS", summary_digest)
        print("WHEEL PASS", wheel_digest)


if __name__ == "__main__":
    main()
