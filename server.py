#!/usr/bin/env python3
"""bilibili 会员购自动抢票 · 本地 Web 服务。

启动：python server.py [--port 8765] [--no-browser]
然后浏览器打开 http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import queue
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import core
from core.bili import (  # noqa: E402
    MAX_BUYERS,
    BiliClient,
    BiliError,
    extract_project_id,
    normalize_task_buyers,
)
from core.browser_login import BrowserLogin, find_browser  # noqa: E402
from core.engine import Engine, STATUS_TEXT  # noqa: E402
from core.store import Store  # noqa: E402
from core.util import EventBus, mask_id, now_ms  # noqa: E402

WEB_DIR = os.path.join(ROOT, "web")
DATA_DIR = os.path.join(ROOT, "data")
API_TOKEN_PATH = os.path.join(DATA_DIR, "api-token")
LOG_PATH = os.path.join(DATA_DIR, "app.log")
LOG_MAX_BYTES = 2 * 1024 * 1024
VERSION = core.__version__
SESSION_COOKIE = "ap_session"

# 启动时由 configure_security() 填充；模块导入本身不读写 data/。
API_TOKEN = ""
TOKEN_FILE = API_TOKEN_PATH
ALLOWED_HOSTS: set[str] = set()
ALLOWED_ORIGINS: set[str] = set()

BUS = EventBus()
STORE = Store(os.path.join(DATA_DIR, "state.json"))
CLIENT = BiliClient(STORE)
ENGINE = Engine(CLIENT, BUS)
BROWSER = BrowserLogin(CLIENT, BUS, os.path.join(DATA_DIR, "browser-profile"))
# 序列化任务启动与账号变更。浏览器登录异步进行，等待/校验状态也阻止任务启动。
ACCOUNT_LOCK = threading.RLock()

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class _RotatingLog:
    """按字节数轮转的日志文件写入器；线程安全，写失败静默降级。

    `data/app.log` 由 stdout/stderr 镜像共享一个实例，所以锁和累计字节数
    必须住在这一层，而不是每个 `_Tee` 各算各的。
    """

    def __init__(self, path: str, max_bytes: int):
        self.path = path
        self.max_bytes = max(0, int(max_bytes or 0))
        self._lock = threading.Lock()
        self._handle = None
        self._written = 0
        self._open()

    def _open(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        except OSError:
            pass
        try:
            self._written = os.path.getsize(self.path)
        except OSError:
            self._written = 0
        try:
            self._handle = open(self.path, "a", encoding="utf-8", buffering=1)
        except OSError:
            self._handle = None

    def _rotate_locked(self) -> None:
        try:
            if self._handle is not None:
                self._handle.close()
        except (OSError, ValueError):
            pass
        try:
            os.replace(self.path, self.path + ".1")
        except OSError:
            pass
        self._written = 0
        try:
            self._handle = open(self.path, "a", encoding="utf-8", buffering=1)
        except OSError:
            self._handle = None

    def write(self, data) -> None:
        if not isinstance(data, str):
            data = str(data)
        size = len(data.encode("utf-8", "replace"))
        with self._lock:
            if self._handle is None:
                return
            try:
                if self.max_bytes > 0 and self._written + size > self.max_bytes:
                    self._rotate_locked()
                if self._handle is not None:
                    self._handle.write(data)
                    self._handle.flush()
                    self._written += size
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        with self._lock:
            try:
                if self._handle is not None:
                    self._handle.close()
            except (OSError, ValueError):
                pass
            self._handle = None


class _Tee:
    """把控制台输出同时写进轮转日志：窗口最小化或被关掉后，日志仍然在。"""

    def __init__(self, stream, log=None):
        self._stream = stream
        self._log = log

    def write(self, data):
        if self._stream is not None:
            try:
                self._stream.write(data)
            except (OSError, ValueError):
                pass
        if self._log is not None:
            try:
                self._log.write(data)
            except (OSError, ValueError, AttributeError):
                pass
        return len(data)

    def flush(self):
        for target in (self._stream, self._log):
            flush = getattr(target, "flush", None)
            if flush is None:
                continue
            try:
                flush()
            except (OSError, ValueError):
                pass

    def isatty(self):
        stream = self._stream
        return bool(stream is not None and getattr(stream, "isatty", lambda: False)())


LOG_HANDLE = None
LOG_STREAMS = None

# 启动关键路径只负责监听端口和提供 health/index。浏览器探测属于非关键的
# 可选能力，放到监听成功后的后台线程，避免发行包首次启动被文件系统扫描拖住。
_STARTUP_DIAGNOSTICS_LOCK = threading.Lock()
STARTUP_DIAGNOSTICS = {
    "browser": {"state": "pending", "path": "", "error": ""},
}


def startup_diagnostics() -> dict:
    """返回脱敏的后台初始化状态，供日志/诊断使用，不包含 Cookie 或令牌。"""
    with _STARTUP_DIAGNOSTICS_LOCK:
        return json.loads(json.dumps(STARTUP_DIAGNOSTICS, ensure_ascii=False))


def _initialize_noncritical() -> None:
    """初始化不影响 WebUI 首屏的可选能力。

    失败只记录诊断状态；登录接口仍会在真正点击登录时再次探测浏览器，
    因而后台探测失败不会改变既有用户流程。
    """
    try:
        path = find_browser()
        with _STARTUP_DIAGNOSTICS_LOCK:
            STARTUP_DIAGNOSTICS["browser"] = {
                "state": "ready" if path else "unavailable",
                "path": os.path.basename(path) if path else "",
                "error": "" if path else "未找到 Chrome 或 Edge",
            }
    except Exception as exc:  # noqa: BLE001 - 可选初始化不得阻塞服务
        detail = "%s: %s" % (type(exc).__name__, exc)
        with _STARTUP_DIAGNOSTICS_LOCK:
            STARTUP_DIAGNOSTICS["browser"] = {"state": "error", "path": "", "error": detail}
        log_console("后台初始化失败（browser）：%s" % detail)


def start_noncritical_initialization() -> threading.Thread:
    """在服务已监听后启动一次后台初始化，并返回线程句柄。"""
    with _STARTUP_DIAGNOSTICS_LOCK:
        STARTUP_DIAGNOSTICS["browser"] = {"state": "pending", "path": "", "error": ""}
    worker = threading.Thread(target=_initialize_noncritical, name="startup-background", daemon=True)
    worker.start()
    return worker


def install_log_mirror(path: str | None = None, max_bytes: int | None = None) -> None:
    """启动时调用一次：stdout/stderr 双写到 app.log，运行中按大小轮转一个 .1。

    `path` / `max_bytes` 可注入，测试用小阈值即可覆盖轮转，不必写真实 data/。
    """
    global LOG_HANDLE, LOG_STREAMS
    if LOG_HANDLE is not None:
        return
    log = _RotatingLog(path or LOG_PATH, LOG_MAX_BYTES if max_bytes is None else max_bytes)
    if log._handle is None:
        return
    LOG_HANDLE = log
    LOG_STREAMS = (sys.stdout, sys.stderr)
    if sys.stdout is not None:
        sys.stdout = _Tee(sys.stdout, log)
    if sys.stderr is not None:
        sys.stderr = _Tee(sys.stderr, log)


def uninstall_log_mirror() -> None:
    """还原 stdout/stderr；供测试与嵌入式启动清理，不改变日志文件内容。"""
    global LOG_HANDLE, LOG_STREAMS
    if LOG_STREAMS is not None:
        sys.stdout, sys.stderr = LOG_STREAMS
    LOG_STREAMS = None
    log, LOG_HANDLE = LOG_HANDLE, None
    if log is not None:
        log.close()


def log_console(msg: str) -> None:
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# --------------------------------------------------------------------------
# 本地 API 鉴权
# --------------------------------------------------------------------------

def load_or_create_token(path: str | None = None) -> str:
    """读取 data/api-token；不存在或为空时生成新 token 并原子写入。"""
    target = path or API_TOKEN_PATH
    try:
        with open(target, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
        if token:
            return token
    except OSError:
        pass

    token = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = "%s.tmp.%d" % (target, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(token + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    try:
        os.chmod(tmp, 0o600)  # Windows 上只是尽力而为，真正的边界是用户目录 ACL
    except OSError:
        pass
    os.replace(tmp, target)
    return token


def configure_security(host: str, port: int, token_path: str | None = None,
                       token: str | None = None) -> str:
    """根据监听地址生成 Host/Origin 允许列表，并准备 api-token。"""
    global API_TOKEN, TOKEN_FILE, ALLOWED_HOSTS, ALLOWED_ORIGINS
    TOKEN_FILE = token_path or API_TOKEN_PATH
    API_TOKEN = token or load_or_create_token(TOKEN_FILE)
    port = int(port)

    hosts = {
        "127.0.0.1:%d" % port,
        "localhost:%d" % port,
        "[::1]:%d" % port,
    }
    explicit = str(host or "").strip().lower()
    if explicit and explicit not in ("0.0.0.0", "::", "*"):
        if ":" in explicit and not explicit.startswith("["):
            explicit = "[%s]" % explicit
        hosts.add("%s:%d" % (explicit, port))
    ALLOWED_HOSTS = hosts
    ALLOWED_ORIGINS = {
        "http://127.0.0.1:%d" % port,
        "http://localhost:%d" % port,
        "http://[::1]:%d" % port,
    }
    return API_TOKEN


def ensure_security() -> str:
    """嵌入式启动（未走 main）时兜底初始化，避免空 token/空 Host 列表。"""
    if not API_TOKEN or not ALLOWED_HOSTS:
        configure_security("127.0.0.1", 8765, token=API_TOKEN or None)
    return API_TOKEN


def security_banner() -> str:
    """启动日志只暴露 token 文件路径，绝不打印完整 token。"""
    return " API token 文件：%s" % TOKEN_FILE


def resolve_static_path(rel: str, web_dir: str | None = None) -> str | None:
    """把 URL 相对路径解析到 web/ 内；越界、编码穿越、目录都返回 None。"""
    root = os.path.realpath(web_dir or WEB_DIR)
    rel = unquote(rel or "")
    if rel in ("", "/", "index.html"):
        rel = "index.html"
    rel = rel.lstrip("/")
    if rel.startswith("web/"):
        rel = rel[4:]
    try:
        candidate = os.path.realpath(os.path.join(root, rel))
        if os.path.commonpath([os.path.normcase(root), os.path.normcase(candidate)]) \
                != os.path.normcase(root):
            return None
        if not os.path.isfile(candidate):
            return None
        return candidate
    except (OSError, ValueError):
        return None


def strip_raw(value):
    """深拷贝并递归删除 `raw` 字段，避免 API 边界把内部原对象带出去。"""
    if isinstance(value, dict):
        return {k: strip_raw(v) for k, v in value.items() if k != "raw"}
    if isinstance(value, list):
        return [strip_raw(v) for v in value]
    return value


# --------------------------------------------------------------------------
# 业务接口
# --------------------------------------------------------------------------

def api_health(h, m, q):
    # 匿名探活：不返回账号信息；要登录态请用带 Cookie 的 /api/session。
    h.json(200, {
        "ok": True,
        "version": core.__version__,
        "server_time": now_ms(),
    })


def api_session(h, m, q):
    h.json(200, {"ok": True, **CLIENT.session_snapshot()})


def require_no_active_task():
    if ENGINE.has_active_task():
        raise RuntimeError("任务仍在运行，请先停止并等待任务结束后再变更账号")


def require_no_browser_login():
    if BROWSER.status()["state"] in ("launching", "waiting"):
        raise RuntimeError("浏览器登录仍在进行，请先完成或取消登录")


def api_login_cookie(h, m, q):
    body = h.body_json()
    raw = str(body.get("cookie") or "").strip()
    if not raw:
        raise ValueError("Cookie 不能为空")
    with ACCOUNT_LOCK:
        require_no_active_task()
        require_no_browser_login()
        cookies = CLIENT.parse_cookie_string(raw)
        try:
            user = CLIENT.validate_login(cookies)
        except BiliError as exc:
            raise ValueError(str(exc.msg)) from exc
        CLIENT.commit_login(cookies, user)
    log_console("账号已登录：%s" % user.get("uname"))
    h.json(200, {"ok": True, "user": user})


def api_logout(h, m, q):
    with ACCOUNT_LOCK:
        require_no_active_task()
        require_no_browser_login()
        CLIENT.logout()
    h.json(200, {"ok": True})


def api_login_browser(h, m, q):
    with ACCOUNT_LOCK:
        require_no_active_task()
        status = BROWSER.start()
    h.json(200, {"ok": True, "status": status})


def api_login_browser_status(h, m, q):
    status = BROWSER.status()
    session = CLIENT.session_snapshot()
    h.json(200, {
        "ok": True,
        "status": status,
        "available": bool(find_browser()),
        "logged_in": session["logged_in"],
        "user": session["user"],
    })


def api_login_browser_cancel(h, m, q):
    with ACCOUNT_LOCK:
        status = BROWSER.cancel()
    h.json(200, {"ok": True, "status": status})


def api_parse(h, m, q):
    body = h.body_json()
    raw = str(body.get("url") or "").strip()
    pid = extract_project_id(raw)
    norm = CLIENT.project_normalized(pid)
    if not norm.get("skus"):
        raise ValueError("没有解析到票档，可能是链接不对或项目已下架")
    h.json(200, {"ok": True, "project": strip_raw(norm)})


def api_buyers(h, m, q):
    pid = int((q.get("project_id") or ["0"])[0])
    if not pid:
        raise ValueError("缺少 project_id")
    lst = CLIENT.buyer_list(pid)
    for b in lst:
        b.pop("raw", None)
        b["personal_id_masked"] = mask_id(b.get("personal_id"))
    h.json(200, {"ok": True, "list": lst})


def api_probe(h, m, q):
    """单次 prepare 探针：只验能不能拿到 token，不产生订单。"""
    pid = int((q.get("project_id") or ["0"])[0])
    sid = int((q.get("screen_id") or ["0"])[0])
    sku = int((q.get("sku_id") or ["0"])[0])
    if not (pid and sku):
        raise ValueError("缺少 project_id 或 sku_id")
    try:
        prep = CLIENT.prepare(pid, sid, sku, 1)
        h.json(200, {"ok": True, "token": bool(prep.get("token")), "raw_keys": list(prep)[:8]})
    except BiliError as exc:
        h.json(200, {"ok": False, "code": exc.code, "msg": exc.msg})


def api_diagnose(h, m, q):
    """项目状态体检：直接回答「到底是在售、售罄，还是被限流」。"""
    pid = int((q.get("project_id") or ["0"])[0])
    if not pid:
        raise ValueError("缺少 project_id")
    norm = CLIENT.project_normalized(pid)
    screens = [{
        "id": s.get("id"),
        "name": s.get("name"),
        "sale_start": s.get("sale_start"),
        "sale_end": s.get("sale_end"),
        "sale_flag": s.get("sale_flag"),
        "clickable": s.get("clickable"),
        "tickets": [{
            "id": t.get("id"), "name": t.get("name"), "price": t.get("price"),
            "stock": t.get("stock"), "limit": t.get("limit"),
        } for t in (s.get("tickets") or [])],
    } for s in (norm.get("screens") or [])]
    h.json(200, {
        "ok": True,
        "name": norm.get("name"),
        "sale_start": norm.get("sale_start"),
        "sale_end": norm.get("sale_end"),
        "need_contact": norm.get("need_contact"),
        "pick_seat": norm.get("pick_seat"),
        "screens": screens,
        "skus": [{"id": t.get("id"), "name": t.get("name"), "price": t.get("price"),
                  "stock": t.get("stock"), "limit": t.get("limit")} for t in (norm.get("skus") or [])],
        "server_now": int(CLIENT.ts.server_now() * 1000),
    })


def api_ntp(h, m, q):
    try:
        CLIENT.ts.sync(rounds=5)
    except Exception:
        pass
    h.json(200, {"ok": True, "sync": CLIENT.ts.snapshot()})


def api_roster(h, m, q):
    ids = STORE.get("roster") or []
    h.json(200, {"ok": True, "roster": ids if isinstance(ids, list) else []})


def api_roster_save(h, m, q):
    body = h.body_json()
    raw = body.get("roster")
    if not isinstance(raw, list):
        raise ValueError("roster 必须是观演人 ID 数组")
    ids = []
    for x in raw:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v and v not in ids:
            ids.append(v)
    ids = ids[:MAX_BUYERS]
    STORE.set("roster", ids)
    h.json(200, {"ok": True, "roster": ids})


def api_task_start(h, m, q):
    body = h.body_json()
    cfg = body.get("cfg") if isinstance(body.get("cfg"), dict) else body
    # 观演人归一化只有一处实现（core.bili.normalize_task_buyers）：dict 包 list、
    # 剔非 dict、回落老字段 buyer、去重保序、上限校验都在那边做。服务层只负责把
    # 归一化结果写回任务配置，缺观演人与超上限的 ValueError 也由它抛出。
    cfg["buyers"] = normalize_task_buyers(cfg.get("buyers"), cfg.get("buyer"))
    cfg.pop("buyer", None)
    # 不排队等待换号完成后再启动旧页面提交的任务；要求用户重新确认。
    if not ACCOUNT_LOCK.acquire(blocking=False):
        raise RuntimeError("账号操作正在进行，请完成后重新确认任务")
    try:
        require_no_browser_login()
        task = ENGINE.start(cfg)
        ENGINE.cleanup()
    finally:
        ACCOUNT_LOCK.release()
    log_console("任务启动 %s mode=%s 观演人=%d" % (
        task.id, task.cfg.get("mode"), len(task.cfg.get("buyers") or [])))
    h.json(200, {"ok": True, "task": task.public()})


def api_task_stop(h, m, q):
    body = h.body_json()
    tid = str(body.get("id") or "")
    ok = ENGINE.stop(tid)
    h.json(200, {"ok": ok})


def api_tasks(h, m, q):
    h.json(200, {"ok": True, "tasks": ENGINE.snapshot(), "status_text": STATUS_TEXT})


def api_events(h, m, q):
    h.sse()


# --------------------------------------------------------------------------
# HTTP 处理
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AutoPurchase/1.0"

    def log_message(self, fmt, *args):  # 静音默认日志
        pass

    # ---------- 输出 ----------
    def json(self, status: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def body_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _chunk(self, payload: bytes) -> None:
        self.wfile.write(b"%x\r\n" % len(payload) + payload + b"\r\n")
        self.wfile.flush()

    def sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.close_connection = False

        sub = BUS.subscribe()
        try:
            hello = {"type": "hello", "ts": now_ms(), "status_text": STATUS_TEXT}
            self._chunk(("data: " + json.dumps(hello, ensure_ascii=False) + "\n\n").encode("utf-8"))
            for ev in BUS.recent(120):
                self._chunk(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
            while True:
                try:
                    ev = sub.get(timeout=15)
                    self._chunk(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
                except queue.Empty:
                    self._chunk(b": ping\n\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            BUS.unsubscribe(sub)
            self.close_connection = True

    def static(self, rel: str) -> None:
        path = resolve_static_path(rel)
        if not path:
            self.json(404, {"ok": False, "error": "文件不存在"})
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = CONTENT_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if ctype.startswith("text/html"):
            # 首次打开页面时下发会话 Cookie；静态资源本身不需要鉴权。
            self.send_header(
                "Set-Cookie",
                "%s=%s; Path=/; HttpOnly; SameSite=Strict"
                % (SESSION_COOKIE, ensure_security()),
            )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ---------- 鉴权与跨站防护 ----------
    def _deny(self, status: int, error: str, reason: str = "") -> None:
        if reason:
            log_console("拒绝 %s %s：%s" % (self.command, urlparse(self.path).path, reason))
        # 415 时请求体可能还没读；直接关闭连接，避免残留 body 被当成下一个请求。
        self.close_connection = True
        self.json(status, {"ok": False, "error": error})

    def _host_allowed(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        return host in ALLOWED_HOSTS

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # curl/脚本没有 Origin，仍必须带 Cookie
        return origin.strip().lower() in ALLOWED_ORIGINS

    def _cookie_allowed(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return False
        morsel = jar.get(SESSION_COOKIE)
        if not morsel:
            return False
        return hmac.compare_digest(morsel.value, ensure_security())

    def _is_json_post(self) -> bool:
        try:
            return self.headers.get_content_type() == "application/json"
        except Exception:
            return False

    # ---------- 路由 ----------
    ROUTES = (
        ("GET", re.compile(r"/api/health"), api_health),
        ("GET", re.compile(r"/api/session"), api_session),
        ("POST", re.compile(r"/api/login/cookie"), api_login_cookie),
        ("POST", re.compile(r"/api/login/browser$"), api_login_browser),
        ("GET", re.compile(r"/api/login/browser/status"), api_login_browser_status),
        ("POST", re.compile(r"/api/login/browser/cancel"), api_login_browser_cancel),
        ("POST", re.compile(r"/api/logout"), api_logout),
        ("POST", re.compile(r"/api/parse"), api_parse),
        ("GET", re.compile(r"/api/buyers"), api_buyers),
        ("GET", re.compile(r"/api/roster"), api_roster),
        ("POST", re.compile(r"/api/roster"), api_roster_save),
        ("GET", re.compile(r"/api/ntp"), api_ntp),
        ("GET", re.compile(r"/api/diagnose"), api_diagnose),
        ("GET", re.compile(r"/api/probe"), api_probe),
        ("POST", re.compile(r"/api/task"), api_task_start),
        ("POST", re.compile(r"/api/task/stop"), api_task_stop),
        ("GET", re.compile(r"/api/tasks"), api_tasks),
        ("GET", re.compile(r"/api/events"), api_events),
    )

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _dispatch(self, method: str):
        ensure_security()
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if not self._host_allowed():
            return self._deny(403, "Host 不允许", "host")
        if not self._origin_allowed():
            return self._deny(403, "Origin 不允许", "origin")

        is_api = path == "/api" or path.startswith("/api/")
        if is_api:
            anonymous_health = method == "GET" and path == "/api/health"
            if not anonymous_health and not self._cookie_allowed():
                return self._deny(403, "未授权：缺少或无效的 ap_session Cookie", "cookie")
            if method == "POST" and not self._is_json_post():
                return self._deny(415, "POST 必须使用 application/json", "content-type")

        for m, pat, fn in self.ROUTES:
            if m != method:
                continue
            if pat.fullmatch(path):
                try:
                    fn(self, None, query)
                except BiliError as exc:
                    self.json(200, {"ok": False, "error": exc.msg, "code": exc.code})
                except ValueError as exc:
                    self.json(200, {"ok": False, "error": str(exc)})
                except RuntimeError as exc:
                    self.json(200, {"ok": False, "error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    self.json(500, {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
                return
        if method == "GET":
            self.static(path)
            return
        self.json(404, {"ok": False, "error": "接口不存在"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上 SO_REUSEADDR 允许两个进程绑同一端口（谁收到连接看运气），
    # 关掉它才能在第二次启动时正确报"端口已被占用"。
    allow_reuse_address = os.name != "nt"


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    install_log_mirror()
    configure_security(args.host, args.port)
    url = "http://%s:%d/" % (args.host, args.port)
    try:
        httpd = Server((args.host, args.port), Handler)
    except OSError as exc:
        # 端口被占用：大概率是已经开着一个了，直接把页面打开就行
        print("端口 %d 已被占用（%s）。" % (args.port, exc))
        print("如果本工具已经在运行，直接用这个地址：%s" % url)
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            input("按回车键关闭…")
        except (EOFError, KeyboardInterrupt):
            pass
        return

    print("=" * 56)
    print(" bilibili 会员购 · 自动抢票 WebUI")
    print(" 地址：%s" % url)
    print(" 数据：%s" % os.path.join(DATA_DIR, "state.json"))
    print(" 日志：%s" % LOG_PATH)
    print(security_banner())
    print(" 停止：Ctrl + C")
    print("-" * 56)
    print(" 本程序仅供学习参考使用，不得用于商业用途或实际抢票。")
    print(" 与 bilibili 官方无任何关联。后果由使用者自行承担。")
    print("=" * 56, flush=True)

    # 端口已经成功监听后再做可选初始化；health 和首页不等待该线程。
    start_noncritical_initialization()

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
