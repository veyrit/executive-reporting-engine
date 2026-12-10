"""Offline PEP 517 wheel backend for the executive-reporting-engine distribution."""
import base64
import csv
import hashlib
import io
from pathlib import Path
import tomllib
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
STEM = "executive_reporting_engine-1.0.0"
DIST_INFO = STEM + ".dist-info"
FILENAME = STEM + "-py3-none-any.whl"


def get_requires_for_build_wheel(config_settings=None):
    return []


def metadata():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    fields = [
        "Metadata-Version: 2.4", f"Name: {project['name']}", f"Version: {project['version']}",
        f"Summary: {project['description']}", f"Requires-Python: {project['requires-python']}",
        f"License-Expression: {project['license']}", "License-File: LICENSE",
    ]
    return {
        "METADATA": ("\n".join(fields) + "\n\n").encode("utf-8"),
        "WHEEL": (b"Wheel-Version: 1.0\nGenerator: executive-reporting-engine\n"
                  b"Root-Is-Purelib: true\nTag: py3-none-any\n"),
        "entry_points.txt": ("[console_scripts]\nexec-report = " + project["scripts"]["exec-report"] + "\n").encode(),
        "licenses/LICENSE": (ROOT / "LICENSE").read_bytes(),
    }


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    directory = Path(metadata_directory) / DIST_INFO
    directory.mkdir()
    for name, data in metadata().items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return DIST_INFO


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    entries = {}
    for source in sorted((ROOT / "exec_report").glob("*.py")):
        entries["exec_report/" + source.name] = source.read_bytes()
    info = metadata()
    for name, data in info.items():
        if metadata_directory is not None:
            prepared = (Path(metadata_directory) / name).read_bytes()
            if prepared != data:
                raise ValueError("prepared metadata differs from project metadata")
        entries[f"{DIST_INFO}/{name}"] = data

    record_path = f"{DIST_INFO}/RECORD"
    records = io.StringIO(newline="")
    writer = csv.writer(records, lineterminator="\n")
    ordered = sorted(entries)
    for name in ordered:
        data = entries[name]
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        writer.writerow((name, "sha256=" + digest, len(data)))
    writer.writerow((record_path, "", ""))
    entries[record_path] = records.getvalue().encode("ascii")
    with ZipFile(Path(wheel_directory) / FILENAME, "w", compression=ZIP_STORED) as archive:
        for name in [*ordered, record_path]:
            entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_STORED
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, entries[name])
    return FILENAME
