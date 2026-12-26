import contextlib
import io
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tools import performance_baseline


class PerformanceBaselineTests(unittest.TestCase):
    def test_critical_path_emits_samples_and_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trace.jsonl"
            trace.write_text(
                '{"event":"critical.start","monotonic_ns":1000000000}\n'
                '{"event":"critical.end","monotonic_ns":1015000000}\n'
                '{"event":"critical.start","monotonic_ns":2000000000}\n'
                '{"event":"critical.end","monotonic_ns":2010000000}\n',
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = performance_baseline.main(["critical-path", str(trace)])
        self.assertEqual(code, 0)
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(records[0]["record"], "metadata")
        samples = [row for row in records if row.get("record") == "sample"]
        self.assertEqual([row["elapsed_ms"] for row in samples], [15.0, 10.0])
        summary = next(row for row in records if row.get("record") == "summary")
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["median_ms"], 12.5)

    def test_startup_records_exit_status_after_termination(self):
        proc = mock.Mock()
        proc.returncode = None
        proc.stdout = io.StringIO()
        proc.stderr = io.StringIO()

        def terminate_process(process, _timeout):
            process.returncode = 0

        output = io.StringIO()
        with mock.patch.object(performance_baseline, "git_commit", return_value="test"), mock.patch.object(
            performance_baseline.subprocess, "Popen", return_value=proc
        ), mock.patch.object(
            performance_baseline, "free_port", return_value=19001
        ), mock.patch.object(
            performance_baseline, "fetch", side_effect=[(200, 1), (200, 1)]
        ), mock.patch.object(performance_baseline, "terminate", side_effect=terminate_process), contextlib.redirect_stdout(output):
            code = performance_baseline.main(
                ["startup", "--repeat", "1", "--timeout", "1", "--command", "demo", "{port}"]
            )

        self.assertEqual(code, 0)
        sample = next(row for row in map(json.loads, output.getvalue().splitlines()) if row.get("record") == "sample")
        self.assertEqual(sample["exit_status"], 0)

    def test_startup_emits_one_second_target_summary(self):
        proc = mock.Mock()
        proc.returncode = None
        proc.stdout = io.StringIO()
        proc.stderr = io.StringIO()

        def terminate_process(process, _timeout):
            process.returncode = 0

        output = io.StringIO()
        with mock.patch.object(performance_baseline, "git_commit", return_value="test"), mock.patch.object(
            performance_baseline.subprocess, "Popen", return_value=proc
        ), mock.patch.object(
            performance_baseline, "free_port", return_value=19001
        ), mock.patch.object(
            performance_baseline, "fetch", side_effect=[(200, 1), (200, 1)]
        ), mock.patch.object(
            performance_baseline, "terminate", side_effect=terminate_process
        ), mock.patch.object(
            performance_baseline.time, "perf_counter_ns", side_effect=[0, 500_000_000]
        ), contextlib.redirect_stdout(output):
            code = performance_baseline.main(
                ["startup", "--repeat", "1", "--timeout", "1", "--command", "demo", "{port}"]
            )

        self.assertEqual(code, 0)
        summary = next(row for row in map(json.loads, output.getvalue().splitlines()) if row.get("record") == "summary")
        self.assertEqual(summary["target_ms"], 1000)
        self.assertTrue(summary["target_pass"])

    def test_critical_path_rejects_unpaired_event(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trace.jsonl"
            trace.write_text('{"event":"critical.start","monotonic_ns":1}\n', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                code = performance_baseline.main(["critical-path", str(trace)])
        self.assertEqual(code, 2)

    def test_critical_path_compares_same_schema_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            optimized = Path(directory) / "optimized.jsonl"
            baseline = Path(directory) / "baseline.jsonl"
            optimized.write_text(
                '{"event":"critical.start","monotonic_ns":0}\n'
                '{"event":"critical.end","monotonic_ns":20000000}\n', encoding="utf-8")
            baseline.write_text(
                '{"event":"critical.start","monotonic_ns":0}\n'
                '{"event":"critical.end","monotonic_ns":35000000}\n', encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = performance_baseline.main(["critical-path", str(optimized), "--baseline-trace", str(baseline)])
        self.assertEqual(code, 0)
        summary = next(row for row in map(json.loads, output.getvalue().splitlines()) if row.get("record") == "summary")
        self.assertEqual(summary["baseline_median_ms"], 35.0)
        self.assertEqual(summary["delta_ms"], 15.0)
        self.assertTrue(summary["target_pass"])

    def test_resource_snapshot_has_fixed_fields(self):
        snapshot = performance_baseline.process_snapshot(__import__("os").getpid())
        self.assertEqual(set(snapshot), {"pid", "threads", "rss_bytes", "handles", "connections"})


if __name__ == "__main__":
    unittest.main()
