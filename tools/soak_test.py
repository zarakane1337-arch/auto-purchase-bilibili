#!/usr/bin/env python3
"""标准库长时轮询与故障注入验收工具（SPEC-023）。

默认运行三小时；``--duration-hours 0.001`` 可用于本地冒烟。所有请求都发给
进程内 fake 服务，不读取账号、Cookie 或真实订单数据。输出一个 JSON 报告和
逐事件 JSONL 原始日志，便于在 Windows 11 上用同一命令重放验收。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import threading
import time
import tracemalloc
from dataclasses import dataclass, field
from pathlib import Path

# ``python tools/soak_test.py`` puts only ``tools/`` on sys.path; add the
# repository root so the same documented command works outside unittest.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.httpc import MAX_SAFE_RETRIES, TransportFault

FAULTS = ("timeout", "network", "http_5xx_429", "time_sync", "malformed")
RECOVERABLE = frozenset({"timeout", "network", "http_5xx_429", "time_sync"})
SCHEMA = "auto-purchase.three-hour-soak/v1"


@dataclass
class ScenarioResult:
    name: str
    outcome: str = "running"
    polls: int = 0
    retries: int = 0
    errors: int = 0
    timeline: list[dict] = field(default_factory=list)
    samples: list[dict] = field(default_factory=list)
    cleanup_seconds: float | None = None
    exception: str | None = None


class FakePollingService:
    """确定性的本地服务替身；每个故障只注入一次，不产生外部网络流量。"""

    def __init__(self, fault: str | None = None):
        self.fault = fault
        self.injected = False
        self.connections = 0
        self.active_connections = 0

    def poll(self, elapsed: float) -> dict:
        self.active_connections += 1
        self.connections += 1
        try:
            if self.fault and not self.injected and elapsed >= 0:
                self.injected = True
                if self.fault == "timeout":
                    raise TransportFault("timeout", "fake timeout")
                if self.fault == "network":
                    raise TransportFault("network", "fake disconnect")
                if self.fault == "time_sync":
                    raise TransportFault("time_sync", "fake time sync failure")
                if self.fault == "http_5xx_429":
                    return {"status": 503, "body": {"errno": 503}}
                if self.fault == "malformed":
                    return {"status": 200, "body": "not-json"}
            return {"status": 200, "body": {"stock": 0}}
        finally:
            self.active_connections -= 1

    def close_all(self) -> None:
        self.active_connections = 0


class SoakRunner:
    def __init__(self, duration: float, interval: float, sample_interval: float,
                 fault: str | None = None):
        self.duration = max(0.0, duration)
        self.interval = max(0.001, interval)
        self.sample_interval = max(0.001, sample_interval)
        self.service = FakePollingService(fault)
        self.result = ScenarioResult(fault or "normal")
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self._started = 0.0
        self._last_sample = 0.0
        self._log: list[dict] = []

    def _emit(self, event: str, **fields) -> None:
        row = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "monotonic_s": round(time.monotonic() - self._started, 6),
               "event": event, **fields}
        self._log.append(row)

    def _sample(self, elapsed: float) -> None:
        if elapsed - self._last_sample < self.sample_interval and self.result.samples:
            return
        current, peak = tracemalloc.get_traced_memory()
        rss = None
        if os.name == "nt":
            script = "$p=Get-Process -Id %d -ErrorAction Stop; $p.WorkingSet64" % os.getpid()
            try:
                rss = int(subprocess.check_output(
                    ["powershell", "-NoProfile", "-Command", script],
                    text=True, stderr=subprocess.DEVNULL).strip())
            except (OSError, subprocess.CalledProcessError, ValueError):
                pass
        else:
            try:
                import resource
                rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
                if rss < 1024 * 1024:  # Linux reports KiB, macOS reports bytes.
                    rss *= 1024
            except (ImportError, OSError):
                pass
        row = {"elapsed_s": round(elapsed, 6),
               "threads": sum(1 for t in threading.enumerate() if t.is_alive()),
               "connections": self.service.active_connections,
               "processes": 1,
               "rss_bytes": rss,
               "python_allocated_bytes": current,
               "python_peak_bytes": peak}
        self.result.samples.append(row)
        self._last_sample = elapsed
        self._emit("sample", **row)

    def _request_with_budget(self, elapsed: float) -> bool:
        retries = 0
        while not self.stop.is_set():
            try:
                response = self.service.poll(elapsed)
                status, body = response["status"], response["body"]
                if status in (429, 500, 502, 503, 504):
                    raise TransportFault("http_5xx_429", "fake HTTP status %d" % status)
                if not isinstance(body, dict):
                    self.result.errors += 1
                    self.result.outcome = "safe_failed"
                    self._emit("fault", category="malformed", retries=retries,
                               action="safe_failed")
                    return False
                return True
            except TransportFault as exc:
                category = exc.category
                if category not in RECOVERABLE or retries >= MAX_SAFE_RETRIES:
                    self.result.errors += 1
                    self.result.outcome = "safe_failed"
                    self._emit("fault", category=category, retries=retries,
                               action="safe_failed")
                    return False
                retries += 1
                self.result.retries += 1
                self._emit("fault", category=category, retries=retries, action="retry")
                # Keep tests fast while retaining a bounded, observable backoff.
                self.stop.wait(min(0.01 * (2 ** min(retries - 1, 4)), self.interval))
        return False

    def _run(self) -> None:
        self._started = time.monotonic()
        deadline = self._started + self.duration
        self._emit("start", duration_s=self.duration, interval_s=self.interval,
                   sample_interval_s=self.sample_interval, fault=self.result.name)
        try:
            while not self.stop.is_set() and time.monotonic() < deadline:
                elapsed = time.monotonic() - self._started
                self._sample(elapsed)
                if not self._request_with_budget(elapsed):
                    break
                self.result.polls += 1
                self.stop.wait(self.interval)
            if self.result.outcome == "running":
                self.result.outcome = "completed" if not self.stop.is_set() else "stopped"
        except Exception as exc:  # pragma: no cover - defensive evidence path
            self.result.outcome = "exception"
            self.result.exception = "%s: %s" % (type(exc).__name__, exc)
            self._emit("exception", error=self.result.exception)
        finally:
            self._sample(time.monotonic() - self._started)
            self.service.close_all()
            self._emit("stop", outcome=self.result.outcome)

    def run(self) -> tuple[ScenarioResult, list[dict]]:
        tracemalloc.start()
        self.thread = threading.Thread(target=self._run, name="soak-poll", daemon=True)
        started = time.monotonic()
        self.thread.start()
        self.thread.join(self.duration + 30.0)
        if self.thread.is_alive():
            self.stop.set()
            self.thread.join(30.0)
            self.result.outcome = "exception"
            self.result.exception = "poll thread exceeded bounded shutdown"
        self.result.cleanup_seconds = time.monotonic() - (started + self.duration)
        self.result.timeline = [row for row in self._log if row.get("event") == "fault"]
        tracemalloc.stop()
        return self.result, self._log


def metadata(args) -> dict:
    return {"schema": SCHEMA, "record": "metadata", "python": sys.version.split()[0],
            "platform": platform.platform(), "cwd": str(Path.cwd()),
            "pid": os.getpid(), "duration_hours": args.duration_hours,
            "interval_s": args.interval, "sample_interval_s": args.sample_interval,
            "faults": list(FAULTS)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-hours", type=float, default=3.0)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--sample-interval", type=float, default=30.0)
    parser.add_argument("--fault-duration", type=float, default=1.0)
    parser.add_argument("--output", type=Path, default=Path("soak-report.json"))
    args = parser.parse_args(argv)
    started = time.monotonic()
    scenarios = [SoakRunner(args.duration_hours * 3600, args.interval, args.sample_interval)]
    scenarios += [SoakRunner(args.fault_duration, args.interval, args.sample_interval, f) for f in FAULTS]
    results, raw = [], []
    for runner in scenarios:
        result, log = runner.run()
        results.append(result.__dict__)
        raw.extend(log)
    report = {**metadata(args), "record": "report", "elapsed_s": round(time.monotonic() - started, 3),
              "scenarios": results,
              "pass": (results[0]["outcome"] == "completed" and
                       all(r["outcome"] in ("completed", "safe_failed") and
                           r["retries"] <= MAX_SAFE_RETRIES for r in results[1:]))}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    raw_path = args.output.with_suffix(".jsonl")
    raw_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in raw), encoding="utf-8")
    print(json.dumps({"report": str(args.output), "raw_log": str(raw_path), "pass": report["pass"]}, ensure_ascii=False))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
