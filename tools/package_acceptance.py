#!/usr/bin/env python3
"""端到端检查便携发行包（仅标准库）。

该工具不访问业务外部服务：任务场景使用缺少 project_id 的安全失败输入，
用于确认发行包的 API、鉴权、错误处理和停止入口可用。真实账号/干净机器仍需另行验收。
"""
from __future__ import annotations

import argparse, hashlib, json, os, platform, shutil, subprocess, tempfile, time, urllib.error, urllib.request, zipfile
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""): h.update(chunk)
    return h.hexdigest()

def request(base, path, method="GET", body=None, cookie=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None: req.add_header("Content-Type", "application/json")
    if cookie: req.add_header("Cookie", cookie)
    with urllib.request.urlopen(req, timeout=5) as r:
        raw = r.read()
        try: payload = json.loads(raw.decode())
        except (UnicodeDecodeError, json.JSONDecodeError): payload = raw
        return r.status, payload

def run(args):
    package = Path(args.package).resolve()
    if not package.is_file(): raise SystemExit(f"发行包不存在: {package}")
    result = {"schema": "auto-purchase.package-acceptance/v1", "package": str(package),
              "sha256": sha256(package), "version": None, "environment": {
                  "platform": platform.platform(), "python": platform.python_version(),
                  "cwd": str(Path.cwd())}, "checks": []}
    with zipfile.ZipFile(package) as z:
        names = z.namelist(); roots = {n.split("/", 1)[0] for n in names if n}
        prefix = next((r for r in roots if r.startswith("auto-purchase-")), None)
        required = ["server.py", "run.bat", "runtime/python.exe", "core/__init__.py", "web/index.html"]
        missing = [x for x in required if not prefix or f"{prefix}/{x}" not in names]
        result["version"] = prefix.removeprefix("auto-purchase-") if prefix else None
        result["checks"].append({"name":"archive_layout", "ok": not missing, "missing": missing})
        if missing: raise SystemExit(json.dumps(result, ensure_ascii=False))
        with tempfile.TemporaryDirectory(prefix="auto-purchase-acceptance-") as td:
            root = Path(td) / prefix; root.mkdir()
            z.extractall(td)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
            py = root / "runtime" / "python.exe"
            proc = subprocess.Popen([str(py), str(root / "server.py"), "--port", str(port), "--no-browser"], cwd=root,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            base = f"http://127.0.0.1:{port}"
            started = time.perf_counter(); last = None
            try:
                while time.perf_counter() - started < args.timeout:
                    try:
                        status, health = request(base, "/api/health")
                        if status == 200: break
                    except OSError as exc: last = str(exc); time.sleep(.02)
                else: raise RuntimeError(f"health 超时: {last}")
                result["checks"].append({"name":"startup_health", "ok": True, "elapsed_ms": round((time.perf_counter()-started)*1000, 3), "status": status})
                page_status, _ = request(base, "/")
                token = (root / "data" / "api-token").read_text().strip()
                result["checks"].append({"name":"static_and_session", "ok": page_status == 200, "page_status": page_status})
                safe_status, safe = request(base, "/api/task", "POST", {"mode":"acceptance-invalid"}, f"ap_session={token}")
                safe_ok = safe_status in (400, 422) and not safe.get("ok", False)
                stop_status, _ = request(base, "/api/task/stop", "POST", {"id":"acceptance-missing"}, f"ap_session={token}")
                result["checks"].append({"name":"safe_failure_and_stop", "ok": (safe_ok or (safe_status == 200 and isinstance(safe, dict) and not safe.get("ok", True))) and stop_status == 200, "safe_status": safe_status, "safe_response": safe, "stop_status": stop_status})
            finally:
                proc.terminate()
                try: proc.wait(timeout=30)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            result["checks"].append({"name":"process_exit", "ok": proc.returncode is not None, "exit_status": proc.returncode})
    result["ok"] = all(c["ok"] for c in result["checks"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1

def main():
    p=argparse.ArgumentParser(); p.add_argument("package"); p.add_argument("--port",type=int,default=18765); p.add_argument("--timeout",type=float,default=10); return run(p.parse_args())
if __name__ == "__main__": raise SystemExit(main())
