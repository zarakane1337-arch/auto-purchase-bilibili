#!/usr/bin/env python3
"""标准库性能/资源基线工具。

输出为 JSON Lines，第一行是 schema/version，后续每行是一个样本或汇总。
工具不读取 Cookie、令牌或业务请求体；启动探针只访问匿名 /api/health 和 /。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCHEMA = "auto-purchase.performance-baseline/v1"
ROOT = Path(__file__).resolve().parents[1]


def emit(record: dict) -> None:
    print(json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)


def meta(command: str) -> dict:
    return {
        "schema": SCHEMA,
        "record": "metadata",
        "command": command,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cwd": str(Path.cwd()),
        "source_root": str(ROOT),
        "git_commit": git_commit(),
    }


def git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def fetch(url: str, timeout: float) -> tuple[int, int]:
    started = time.perf_counter_ns()
    with urllib.request.urlopen(url, timeout=timeout) as response:
        response.read(64 * 1024)
        return response.status, time.perf_counter_ns() - started


def startup(args: argparse.Namespace) -> int:
    command = args.command or [sys.executable, str(ROOT / "server.py"), "--port", "{port}", "--no-browser"]
    emit(meta("startup"))
    emit({"record": "definition", "start": "child_process_created", "end": "GET /api/health 200 and GET / 200", "repetitions": args.repeat, "probe_timeout_s": args.timeout})
    durations = []
    for sample in range(1, args.repeat + 1):
        port = args.port if args.command else free_port()
        cmd = [str(x).replace("{port}", str(port)) for x in command]
        started = time.perf_counter_ns()
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        base = f"http://127.0.0.1:{port}"
        health = page = None
        error = None
        elapsed = None
        deadline = time.monotonic() + args.timeout
        try:
            while time.monotonic() < deadline:
                try:
                    health, _ = fetch(base + "/api/health", min(0.5, args.timeout))
                    page, _ = fetch(base + "/", min(0.5, args.timeout))
                    if health == 200 and page == 200:
                        break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.01)
            elapsed = (time.perf_counter_ns() - started) / 1_000_000
            ok = health == 200 and page == 200
            if not ok:
                error = "probe_timeout"
            else:
                durations.append(elapsed)
        finally:
            terminate(proc, args.stop_timeout)
            if proc.stdout:
                proc.stdout.read()
            if proc.stderr:
                proc.stderr.read()
        emit({"record": "sample", "name": "startup", "sample": sample, "elapsed_ms": round(elapsed, 3), "health_status": health, "page_status": page, "ok": error is None, "exit_status": proc.returncode})
        if error:
            emit({"record": "error", "sample": sample, "error": error})
    if durations:
        emit({
            "record": "summary",
            "name": "startup",
            "count": len(durations),
            "min_ms": round(min(durations), 3),
            "median_ms": round(statistics.median(durations), 3),
            "max_ms": round(max(durations), 3),
            "target_ms": 1000,
            "target_pass": max(durations) <= 1000,
        })
    return 0


def free_port() -> int:
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def terminate(proc: subprocess.Popen, timeout: float) -> None:
    if proc.poll() is not None:
        return
    # server.py 的 HTTPServer 在 terminate 后会释放监听 socket；不依赖控制台事件，
    # 这样同一命令可在 PowerShell、CI 和无控制台的发行包中重放。
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)


def critical(args: argparse.Namespace) -> int:
    emit(meta("critical-path"))
    emit({"record": "definition", "start_event": args.start_event, "end_event": args.end_event, "input": str(args.trace), "baseline_input": str(args.baseline_trace) if args.baseline_trace else None, "units": "milliseconds", "same_trace_schema": "JSONL records with event and monotonic_ns"})

    def read_values(path: Path) -> list[float] | None:
        values = []
        with path.open(encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    event = row.get("event")
                    stamp = int(row["monotonic_ns"])
                except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    emit({"record": "error", "line": line_no, "error": f"invalid_trace:{exc}", "input": str(path)})
                    return None
                if event == args.start_event:
                    values.append([stamp, None])
                elif event == args.end_event and values and values[-1][1] is None:
                    values[-1][1] = stamp
        return [(end - start) / 1_000_000 for start, end in values if end is not None and end >= start]

    durations = read_values(args.trace)
    if durations is None:
        return 2
    for index, value in enumerate(durations, 1):
        emit({"record": "sample", "name": "critical-path", "sample": index, "elapsed_ms": round(value, 3), "ok": True})
    if not durations:
        emit({"record": "error", "error": "no_complete_event_pair"})
        return 2
    median = statistics.median(durations)
    summary = {"record": "summary", "name": "critical-path", "count": len(durations), "min_ms": round(min(durations), 3), "median_ms": round(median, 3), "max_ms": round(max(durations), 3)}
    if args.baseline_trace:
        baseline = read_values(args.baseline_trace)
        if baseline is None or not baseline:
            emit({"record": "error", "error": "no_complete_baseline_event_pair"})
            return 2
        base_median = statistics.median(baseline)
        summary.update({"baseline_count": len(baseline), "baseline_median_ms": round(base_median, 3), "delta_ms": round(base_median - median, 3), "improvement_percent": round((base_median - median) / base_median * 100, 2) if base_median else None, "target_min_ms": 10, "target_max_ms": 50, "target_pass": 10 <= base_median - median <= 50})
    emit(summary)
    return 0


def process_snapshot(pid: int) -> dict:
    result = {"pid": pid, "threads": None, "rss_bytes": None, "handles": None, "connections": None}
    if os.name == "nt":
        script = "$p=Get-Process -Id %d -ErrorAction Stop; [pscustomobject]@{threads=$p.Threads.Count;rss_bytes=$p.WorkingSet64;handles=$p.HandleCount}|ConvertTo-Json -Compress" % pid
        try:
            raw = subprocess.check_output(["powershell", "-NoProfile", "-Command", script], text=True, stderr=subprocess.DEVNULL)
            result.update(json.loads(raw))
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
            pass
        try:
            net = subprocess.check_output(["netstat", "-ano"], text=True, stderr=subprocess.DEVNULL)
            result["connections"] = sum(1 for line in net.splitlines() if re.search(rf"\s{pid}\s*$", line))
        except OSError:
            pass
    else:
        stat = Path(f"/proc/{pid}/status")
        try:
            text = stat.read_text()
            result["threads"] = int(re.search(r"^Threads:\s+(\d+)", text, re.M).group(1))
            result["rss_bytes"] = int(re.search(r"^VmRSS:\s+(\d+) kB", text, re.M).group(1)) * 1024
        except (OSError, AttributeError, ValueError):
            pass
    return result


def resources(args: argparse.Namespace) -> int:
    emit(meta("resources"))
    emit({"record": "definition", "pid": args.pid, "interval_s": args.interval, "duration_s": args.duration, "fields": ["threads", "connections", "rss_bytes", "handles"]})
    deadline = time.monotonic() + args.duration
    while True:
        snapshot = process_snapshot(args.pid)
        snapshot.update({"record": "sample", "name": "resources", "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        emit(snapshot)
        if time.monotonic() >= deadline:
            break
        time.sleep(args.interval)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcommand", required=True)
    p = sub.add_parser("startup", help="重复测量进程启动到健康接口+首页可用")
    p.add_argument("--repeat", type=int, default=10)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--timeout", type=float, default=5.0)
    p.add_argument("--stop-timeout", type=float, default=30.0)
    p.add_argument("--command", nargs="+", help="可选启动命令；{port}替换为随机端口")
    p.set_defaults(func=startup)
    p = sub.add_parser("critical-path", help="从 JSONL 事件轨迹计算同口径延迟")
    p.add_argument("trace", type=Path)
    p.add_argument("--baseline-trace", type=Path, help="可选：同口径优化前轨迹，用于计算 delta/target_pass")
    p.add_argument("--start-event", default="critical.start")
    p.add_argument("--end-event", default="critical.end")
    p.set_defaults(func=critical)
    p = sub.add_parser("resources", help="采样进程资源，适合 3 小时运行")
    p.add_argument("pid", type=int)
    p.add_argument("--interval", type=float, default=30.0)
    p.add_argument("--duration", type=float, default=3 * 60 * 60)
    p.set_defaults(func=resources)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
