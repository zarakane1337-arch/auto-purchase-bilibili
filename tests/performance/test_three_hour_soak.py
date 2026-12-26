"""SPEC-023：长时轮询工具的短时确定性验收。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools import soak_test


class ThreeHourSoakTest(unittest.TestCase):
    def test_normal_runner_samples_and_cleans_up(self):
        result, raw = soak_test.SoakRunner(0.05, 0.005, 0.01).run()
        self.assertEqual(result.outcome, "completed")
        self.assertGreater(result.polls, 0)
        self.assertGreaterEqual(len(result.samples), 2)
        self.assertEqual(result.samples[-1]["connections"], 0)
        self.assertFalse(any(row.get("event") == "exception" for row in raw))

    def test_each_fault_is_recovered_or_safe_failed_with_budget(self):
        for fault in soak_test.FAULTS:
            with self.subTest(fault=fault):
                result, raw = soak_test.SoakRunner(0.03, 0.002, 0.01, fault).run()
                self.assertIn(result.outcome, ("completed", "safe_failed"))
                self.assertLessEqual(result.retries, soak_test.MAX_SAFE_RETRIES)
                events = [row for row in raw if row.get("event") == "fault"]
                self.assertTrue(events)
                self.assertEqual(result.samples[-1]["connections"], 0)

    def test_cli_writes_report_and_raw_timeline(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            self.assertEqual(soak_test.main([
                "--duration-hours", "0.00002", "--interval", "0.001",
                "--sample-interval", "0.002", "--fault-duration", "0.01",
                "--output", str(report),
            ]), 0)
            self.assertTrue(report.exists())
            self.assertTrue(report.with_suffix(".jsonl").exists())
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(payload["pass"])
            self.assertEqual(len(payload["scenarios"]), 6)


if __name__ == "__main__":
    unittest.main()
