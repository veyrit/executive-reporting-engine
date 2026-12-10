"""Decode stored blocks independently and check every visible quarterly projection."""
import binascii
import csv
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from scripts import demo, evidence_png as png


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir="/tmp")))
        cls.before, cls.after = demo.run_demo(cls.root)

    def test_checksum_vectors(self):
        self.assertEqual(png.crc32(b"123456789"), 0xcbf43926)
        self.assertEqual(png.adler32(b"Wikipedia"), 0x11e60398)

    def test_stored_block_boundaries(self):
        for size in (0, 1, 65534, 65535, 65536, 131070, 131071):
            source = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
            stream = png.stored_stream(source)
            self.assertEqual(zlib.decompress(stream), source)
            self.assertEqual(stream[:2], b"\x78\x01")
            pos, decoded = 2, bytearray()
            while True:
                flag, length, complement = struct.unpack_from("<BHH", stream, pos)
                self.assertIn(flag, (0, 1))
                self.assertEqual(length ^ complement, 65535)
                decoded.extend(stream[pos + 5:pos + 5 + length])
                pos += 5 + length
                if flag:
                    break
            self.assertEqual(bytes(decoded), source)
            self.assertEqual(stream[pos:], struct.pack(">I", zlib.adler32(source)))

    def test_embedded_glyph_bounds(self):
        for letter, rows in png.FONT.items():
            with self.subTest(letter=letter):
                self.assertEqual(len(rows), 7)
                self.assertLess(max(rows), 32)
                if letter != " ":
                    self.assertTrue(any(rows))

    def test_canvas_geometry_and_hashes(self):
        for kind, projection in (("before", self.before), ("after", self.after)):
            with self.subTest(kind=kind):
                cards = png.layout(kind, projection)
                png.verify_layout(cards)
                texts = [span.text for panel in cards for span in panel.spans]
                values = (projection["input_sha256"].values() if kind == "before" else
                          [projection["verification"][key + "_sha256"] for key in ("pdf", "xlsx", "summary", "receipt")])
                self.assertTrue(all(digest in texts for digest in values))

    def test_text_border_padding(self):
        panel = png.Panel((20, 20, 120, 120), (png.Span(29, 29, "AAA"),))
        png.verify_layout([panel])
        for x, y in ((28, 29), (29, 28), (91, 29), (29, 98)):
            with self.subTest(x=x, y=y), self.assertRaisesRegex(ValueError, "padding"):
                png.verify_layout([replace(panel, spans=(png.Span(x, y, "AAA"),))])

    def test_text_collision(self):
        a = png.Span(38, 40, "Expense")
        b = png.Span(75, 48, "Margin")
        with self.assertRaisesRegex(ValueError, "overlapping evidence text"):
            png.verify_layout([png.Panel((20, 20, 240, 180), (a, b))])

    def test_invalid_text_and_panels(self):
        for span in (png.Span(38, 40, "€"), png.Span(38, 40, "X", scale=0), png.Span(38, 40, "")):
            with self.subTest(span=span), self.assertRaises(ValueError):
                png.verify_layout([png.Panel((20, 20, 240, 180), (span,))])
        with self.assertRaisesRegex(ValueError, "overlapping panels"):
            png.verify_layout([png.Panel((20, 20, 120, 120), ()), png.Panel((119, 90, 160, 160), ())])

    def test_raw_projection(self):
        with (self.root / "ledger.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        for period, count in self.before["period_rows"].items():
            self.assertEqual(sum(r["period"] == period for r in rows), count)
        self.assertEqual(sum(self.before["category_rows"].values()), len(rows))
        reversal, = self.before["reversals"]
        self.assertEqual(reversal["amount_cents"], -14500)
        self.assertEqual([r["amount"] for r in rows if r["entry_id"] == reversal["entry_id"]], ["-145.00"])
        for name, digest in self.before["input_sha256"].items():
            self.assertEqual(digest, hashlib.sha256((self.root / name).read_bytes()).hexdigest())

    def test_zero_budget_and_verified_projection(self):
        summary = json.loads((self.root / "pack/summary.json").read_bytes())
        zero, = self.before["zero_budget_targets"]
        pilot = next(a for a in summary["by_account"] if a["account_code"] == zero["account"])
        self.assertEqual((pilot["current_budget_cents"], pilot["current_actual_cents"]), (0, zero["actual_cents"]))
        self.assertTrue(pilot["vs_budget"]["material_alert"])
        self.assertIsNone(pilot["vs_budget"]["delta_bps"])
        self.assertEqual(self.after["headline"], summary["headline"])
        self.assertTrue(self.after["verification"]["policy_bound"])
        self.assertEqual(self.after["verification"]["artifacts_verified"], 3)

    def test_rgb_scanlines_and_chunk_crc(self):
        data = png.render("before", self.before)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pos, chunks = 8, []
        while pos < len(data):
            size, name = struct.unpack_from(">I4s", data, pos)
            payload = data[pos+8:pos+8+size]
            self.assertEqual(struct.unpack_from(">I", data, pos+8+size)[0], binascii.crc32(name + payload))
            chunks.append((name, payload))
            pos += size + 12
        self.assertEqual(pos, len(data))
        self.assertEqual([name for name, _ in chunks], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack(">IIBBBBB", chunks[0][1]), (1000, 750, 8, 2, 0, 0, 0))
        pixels = zlib.decompress(chunks[1][1])
        self.assertEqual(len(pixels), 3001 * 750)
        self.assertEqual(pixels[::3001], bytes(750))
        self.assertEqual(chunks[2][1], b"")
