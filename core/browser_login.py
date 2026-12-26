"""一键登录：拉起本机 Chrome / Edge，让用户在里面正常登录 B 站，
然后通过 DevTools 协议把 Cookie 直接读出来，自动存进配置。

原理：
  1. 用独立的 --user-data-dir 启动浏览器（不碰用户日常配置），
     同时开 --remote-debugging-port=0，端口由浏览器写进 DevToolsActivePort 文件。
  2. 通过 HTTP /json/list 找到登录页那个 target 的 webSocketDebuggerUrl。
  3. 连上 WebSocket，反复调 Storage.getCookies 轮询，
     直到出现 SESSDATA + bili_jct（说明用户已经登录成功）。
  4. 拼成 Cookie 串交给 BiliClient 校验，通过就保存。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request

from .util import now_ms
from .ws import WebSocket, WSError

LOGIN_URL = "https://show.bilibili.com/"

CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
]

# 只保留这些 Cookie 名，够用且不至于把一大堆无关项塞进配置
KEEP = {
    "SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5",
    "sid", "buvid3", "buvid4", "b_nut", "buvid_fp", "_uuid",
    "CURRENT_FNVAL", "CURRENT_QUALITY", "home_feed_column",
}


def find_browser() -> str | None:
    for path in CANDIDATES:
        if path and os.path.isfile(path):
            return path
    for name in ("chrome.exe", "msedge.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


class BrowserLogin:
    """管理「打开浏览器 → 等登录 → 抓 Cookie」这一条链路。"""

    def __init__(self, client, bus, profile_dir: str):
        self.client = client
        self.bus = bus
        self.profile_dir = profile_dir
        # start() 会在持锁时调用 status()；用 RLock 避免同一线程二次加锁死锁。
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.state = "idle"      # idle | launching | waiting | logged_in | error
        self.message = ""
        self.browser = ""
        self.port = 0
        self.user: dict = {}

    # ---------- 对外 ----------

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "message": self.message,
                "browser": os.path.basename(self.browser) if self.browser else "",
                "port": self.port,
                "user": self.user,
                "running": bool(self._thread and self._thread.is_alive()),
            }

    def start(self) -> dict:
        with self._lock:
            running = bool(self._thread and self._thread.is_alive())
            # 正在跑且没被取消：重复启动直接返回当前状态，不再开第二条登录线程。
            if running and not self._stop.is_set():
                return self.status()
            browser = find_browser()
            if not browser:
                raise RuntimeError("本机没找到 Chrome 或 Edge，请手动粘贴 Cookie")
            self.browser = browser
            self.state = "launching"
            self.message = "正在启动浏览器…"
            self.user = {}
            self.port = 0
            # 每轮独立 stop：取消后旧线程即使还没退完，也不会被新 start 的 clear
            # 复活，更不能回写新任务的状态。
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(self._stop,),
                name="browser-login", daemon=True,
            )
            self._thread.start()
        self._log("info", "已启动浏览器，请在弹出的窗口里登录 B 站（扫码或账号密码都行）")
        return self.status()

    def cancel(self) -> dict:
        with self._lock:
            # 提交完成后的取消不得伪装成撤销已成功的登录。
            if self.state == "logged_in":
                return self.status()
            stop = self._stop
            stop.set()
            self.state = "idle"
            self.message = "已取消"
        self._kill_browser(stop)
        thread = self._thread
        if thread and hasattr(thread, "join") and thread is not threading.current_thread():
            thread.join(3.0)
        if thread and hasattr(thread, "is_alive") and thread.is_alive():
            with self._lock:
                self.message = "已取消，浏览器线程仍在收尾"
        return self.status()

    # ---------- 内部 ----------

    def _log(self, level: str, msg: str) -> None:
        if self.bus:
            self.bus.publish({"type": "log", "level": level, "msg": msg, "ts": now_ms()})

    def _set_state(self, stop, state: str, message: str, *, user=None, port=None) -> bool:
        """只允许当前这轮写状态；已取消时除 idle 外一律不覆盖。"""
        with self._lock:
            if self._stop is not stop:
                return False
            if stop.is_set() and state != "idle":
                return False
            self.state = state
            self.message = message
            if user is not None:
                self.user = user
            if port is not None:
                self.port = port
            return True

    def _set_proc(self, stop, proc) -> bool:
        with self._lock:
            if self._stop is not stop or stop.is_set():
                return False
            self._proc = proc
            return True

    @staticmethod
    def _terminate(proc) -> None:
        if not proc:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                )
            else:
                proc.terminate()
        except Exception:
            pass

    def _kill_browser(self, stop=None) -> None:
        with self._lock:
            # 旧线程收尾时不能误杀新一轮启动的浏览器。
            if stop is not None and self._stop is not stop:
                return
            proc = self._proc
            self._proc = None
        self._terminate(proc)

    def _read_port(self, deadline: float, stop=None) -> int:
        stop = stop or self._stop
        port_file = os.path.join(self.profile_dir, "DevToolsActivePort")
        while time.time() < deadline:
            if stop.is_set():
                raise RuntimeError("已取消")
            try:
                with open(port_file, "r", encoding="utf-8") as fh:
                    first = fh.readline().strip()
                if first.isdigit():
                    return int(first)
            except OSError:
                pass
            stop.wait(0.2)
        raise RuntimeError("浏览器没有开放调试端口（可能被安全软件拦住了）")

    def _pick_target(self, port: int, deadline: float, stop=None) -> str:
        stop = stop or self._stop
        url = "http://127.0.0.1:%d/json/list" % port
        while time.time() < deadline:
            if stop.is_set():
                raise RuntimeError("已取消")
            try:
                with urllib.request.urlopen(url, timeout=3) as resp:
                    items = json.loads(resp.read().decode("utf-8", "replace"))
            except Exception:
                stop.wait(0.3)
                continue
            pages = [it for it in items if it.get("type") == "page" and it.get("webSocketDebuggerUrl")]
            for it in pages:
                if "bilibili.com" in (it.get("url") or ""):
                    return it["webSocketDebuggerUrl"]
            if pages:
                return pages[0]["webSocketDebuggerUrl"]
            stop.wait(0.3)
        raise RuntimeError("找不到可用的浏览器页面")

    def _collect(self, ws: WebSocket) -> dict:
        result = ws.call("Storage.getCookies")
        out = {}
        for ck in result.get("cookies") or []:
            domain = str(ck.get("domain") or "").lstrip(".").lower()
            if domain != "bilibili.com" and not domain.endswith(".bilibili.com"):
                continue
            name = ck.get("name")
            if name in KEEP and ck.get("value"):
                out[name] = ck["value"]
        return out

    def _run(self, stop=None) -> None:
        stop = stop or self._stop
        try:
            self._launch(stop)
        except Exception as exc:
            # 取消会以「已取消」异常结束本轮；此时必须保持 idle，不能写回 error。
            if not stop.is_set() and self._set_state(stop, "error", str(exc)):
                self._log("error", "打开浏览器失败：%s" % exc)
            self._kill_browser(stop)

    def _launch(self, stop=None) -> None:
        stop = stop or self._stop
        os.makedirs(self.profile_dir, exist_ok=True)
        port_file = os.path.join(self.profile_dir, "DevToolsActivePort")
        try:
            os.remove(port_file)
        except OSError:
            pass

        args = [
            self.browser,
            "--user-data-dir=%s" % self.profile_dir,
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-popup-blocking",
            "--new-window",
            LOGIN_URL,
        ]
        if stop.is_set():
            return
        proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        if not self._set_proc(stop, proc):
            # 本轮已被取消且新一轮已接管：只清理自己拉起的进程。
            self._terminate(proc)
            return

        port = self._read_port(time.time() + 30, stop)
        if not self._set_state(stop, "waiting", "浏览器已打开，等你登录…", port=port):
            self._kill_browser(stop)
            return
        self._log("info", "浏览器调试端口 %d 就绪，等待登录" % port)

        ws_url = self._pick_target(port, time.time() + 20, stop)
        ws = WebSocket(ws_url, timeout=10)
        try:
            try:
                ws.call("Network.enable", timeout=10)
            except WSError:
                pass

            deadline = time.time() + 600  # 最多等 10 分钟
            last = {}
            while time.time() < deadline:
                if stop.is_set():
                    raise RuntimeError("已取消")
                with self._lock:
                    proc = self._proc if self._stop is stop else None
                if proc and proc.poll() is not None:
                    self._set_state(stop, "error", "浏览器窗口被关闭了")
                    return
                try:
                    cookies = self._collect(ws)
                except WSError:
                    stop.wait(0.5)
                    continue
                last = cookies or last
                if cookies.get("SESSDATA") and cookies.get("bili_jct"):
                    self._finish(cookies, stop)
                    return
                stop.wait(1.0)

            self._set_state(stop, "error", "等待登录超时，请重新点击")
        finally:
            try:
                ws.close()
            except Exception:
                pass
            self._kill_browser(stop)

    def _finish(self, cookies: dict, stop=None) -> None:
        stop = stop or self._stop
        if stop.is_set():
            return
        with self._lock:
            if self._stop is not stop or stop.is_set():
                return
            self.message = "已抓到 Cookie，正在校验账号…"
        try:
            # 网络验证在锁外进行，取消无需等网络返回。验证期间不改 Store。
            user = self.client.validate_login(cookies) or {}
        except Exception as exc:
            if self._set_state(stop, "error", "抓到 Cookie 但校验失败：%s" % exc):
                self._log("error", "浏览器登录失败：%s" % exc)
            return
        try:
            with self._lock:
                # 取消或重新启动后，旧线程不允许提交凭证或账号。
                if self._stop is not stop or stop.is_set():
                    return
                self.client.commit_login(cookies, user)
                self._set_state(stop, "logged_in",
                                "登录成功：%s" % (user.get("uname") or ""),
                                user=user)
        except Exception as exc:
            if self._set_state(stop, "error", "抓到 Cookie 但保存失败：%s" % exc):
                self._log("error", "浏览器登录失败：%s" % exc)
            return
        self._log("info", "已通过浏览器自动登录：%s（UID %s）"
                  % (user.get("uname") or "-", user.get("mid") or "-"))
