"""Measurements and stable receipts from isolated benchmark children."""
import json
import unittest

from scripts import benchmark as bench


class BenchmarkTests(unittest.TestCase):
    def test_two_trials(self):
        result = bench.benchmark(rows=32, trials=2)
        self.assertEqual(result.keys(), {"python_version", "platform_system", "platform_machine",
                                         "trials", "ledger_rows", "stages", "deterministic_sha256"})
        self.assertEqual((result["trials"], result["ledger_rows"]), (2, 32))
        self.assertRegex(result["deterministic_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(tuple(result["stages"]), bench.STAGES)
        for metrics in result["stages"].values():
            self.assertEqual(metrics.keys(), {"median_ms", "peak_rss_kib", "rows_per_second"})
            self.assertTrue(all(type(value) is int and value > 0 for value in metrics.values()))
        self.assertNotIn("/", json.dumps(result))

    def test_odd_median_and_peak(self):
        samples = [(2_000_000_000, 100), (9_000_000_000, 245), (1_000_000_000, 99)]
        self.assertEqual(bench._metrics(samples, 100), {"median_ms": 2000, "rows_per_second": 50,
                                                         "peak_rss_kib": 245})

    def test_even_median(self):
        self.assertEqual(bench._metrics([(1_000_000, 20), (3_000_000, 25)], 40)["rows_per_second"], 20000)

    def test_limits(self):
        for rows, trials in ((0, 3), (250001, 1), (32, 0)):
            with self.subTest(rows=rows, trials=trials), self.assertRaises(ValueError):
                bench.benchmark(rows, trials)

    def test_receipt_digest_binds_all_stages(self):
        a = {"reconcile_json": {"x": 1}, "build_full_pack": {"y": 2}}
        digest = bench._receipt_digest(a)
        self.assertEqual(bench._receipt_digest(dict(reversed(a.items()))), digest)
        self.assertNotEqual(bench._receipt_digest(a | {"reconcile_json": {"x": 2}}), digest)
