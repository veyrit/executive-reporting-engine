"""Resolve the case study's evidence against the source distributed with the gate."""

import ast
from functools import cache
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOCS = (ROOT / "README.md", ROOT / "docs/CLAIMS.md")
REFERENCE = re.compile(r"`([^`\s]+)::([^`\s]+)`")
LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
STAGES = ("reconcile_json", "build_xlsx", "build_full_pack", "verify_full_pack")


def headings(markdown):
    titles = re.findall(r"^#{1,6} (.+)$", markdown, re.MULTILINE)
    return [re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles]


@cache
def module(path):
    return ast.parse(path.read_text("utf-8"))


class DocumentationTests(unittest.TestCase):
    def test_named_symbols_exist(self):
        for doc in DOCS:
            source = doc.read_text("utf-8")
            refs = REFERENCE.findall(source)
            self.assertEqual(source.count("::"), len(refs))
            for relative, name in refs:
                with self.subTest(source=relative, symbol=name):
                    path = (ROOT / relative).resolve()
                    self.assertTrue(path.is_relative_to(ROOT) and path.suffix == ".py")
                    node = module(path)
                    for part in name.split("."):
                        members = {n.name: n for n in node.body
                                   if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
                        self.assertIn(part, members)
                        node = members[part]
                    if relative.startswith("tests/"):
                        self.assertIsInstance(node, ast.FunctionDef)
                        self.assertTrue(node.name.startswith("test_"))

    def test_local_links_and_anchors(self):
        for doc in DOCS:
            for link in LINK.findall(doc.read_text("utf-8")):
                with self.subTest(document=doc.name, link=link):
                    name, marker, anchor = link.partition("#")
                    path = (doc.parent / name).resolve() if name else doc
                    self.assertTrue(path.is_relative_to(ROOT) and path.is_file())
                    if marker:
                        self.assertIn(anchor, headings(path.read_text("utf-8")))

    def test_each_claim_has_one_ledger_entry(self):
        readme, claims = (doc.read_text("utf-8") for doc in DOCS)
        sections = re.split(r"(?=^## )", claims, flags=re.MULTILINE)[1:]
        links = [link.removeprefix("docs/CLAIMS.md#") for link in LINK.findall(readme)
                 if link.startswith("docs/CLAIMS.md#")]
        names = [headings(section)[0] for section in sections]
        self.assertEqual(len(names), 7)
        self.assertEqual(len(names), len(set(names)))
        self.assertCountEqual(links, names)
        for section in sections:
            paths = [path for path, name in REFERENCE.findall(section)]
            self.assertTrue(any(path.startswith(("exec_report/", "scripts/")) for path in paths))
            self.assertTrue(any(path.startswith("tests/") for path in paths))

    def test_plain_language(self):
        for doc in DOCS:
            prose = doc.read_text("utf-8").casefold()
            for phrase in ("zero-defect", "bulletproof", "100% safe", "enterprise-grade"):
                self.assertNotIn(phrase, prose)

    def test_walkthrough_and_limits(self):
        source = DOCS[0].read_text("utf-8")
        for text in ("validate-policy", "reconcile", "build-xlsx", "build-pack", "verify-pack",
                     "scripts/demo.py", "scripts/verify_stress.py", "scripts/verify_candidate.py",
                     "SOURCE_CHANGED", "--policy", "transactional snapshot", "±900,719,925,474,099",
                     r"\uXXXX", "ZIP_STORED", "uncompressed PDF", "renameat2(RENAME_NOREPLACE)",
                     "x86_64", "aarch64", "trusted local parent"):
            self.assertIn(text, source)
        self.assertRegex(source, r"!\[[^\]]+\]\(docs/architecture\.svg\)")

    def test_benchmark_table(self):
        source = DOCS[0].read_text("utf-8")
        self.assertIn("Huawei · CPython 3.13.18 · 2026-12-10 · 3 trials", source)
        rows = re.findall(r"^\| `(\w+)` \| ([\d,]+) \| ([\d,]+) \| ([\d,]+) \|$", source, re.MULTILINE)
        self.assertEqual([row[0] for row in rows], list(STAGES))
        for _, duration, throughput, peak in rows:
            ms, rate, rss = (int(cell.replace(",", "")) for cell in (duration, throughput, peak))
            self.assertGreater(rss, 0)
            # A published time is rounded to the nearest ms and rate to the nearest row/s.
            self.assertLessEqual(abs(ms * rate - 50_000_000), (ms + rate + 1) // 2)
