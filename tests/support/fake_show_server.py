"""会员购本地桩服务端(标准库, 零第三方依赖)。

真实 BiliClient 指向本桩, 用请求记录把线格式钉死:
- ThreadingHTTPServer + port=0, 只监听 127.0.0.1, 用例结束 shutdown。
- 按路由返回预设 JSON, 记录方法 / 路径 / 查询串 / 请求头 / 请求体。
- 记录里带 Host 头, 用来断言请求确实只打到回环地址。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class RecordedRequest:
    """桩收到的一次请求(值对象)。"""

    __slots__ = ("method", "path", "query", "headers", "body")

    def __init__(self, method: str, path: str, query: dict, headers: dict, body: bytes):
        self.method = method
        self.path = path
        self.query = query
        self.headers = headers
        self.body = body

    @property
    def host(self) -> str:
        return self.headers.get("Host", "")

    def header(self, name: str):
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    def form(self) -> dict:
        pairs = parse_qs(self.body.decode("utf-8"), keep_blank_values=True)
        return {key: values[0] for key, values in pairs.items()}

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return "<RecordedRequest %s %s>" % (self.method, self.path)


class FakeShowServer:
    """回环上的会员购假服务端。

    用法::

        with FakeShowServer() as server:
            server.route("/api/ticket/order/createV2", {"errno": 0, "data": {}})
            client = BiliClient(store, scheme="http",
                                show_host=server.host, show_port=server.port)
    """

    def __init__(self):
        self._routes: dict = {}
        self._lock = threading.Lock()
        self.requests: list = []
        self.connections = 0  # 累计 TCP 连接数: keep-alive 用例靠它判断复用
        self.active_connections = 0
        self.max_active_connections = 0
        self.active_requests = 0
        self.max_active_requests = 0  # 并行预热用例靠它断言同时在途请求上限
        self.delay = 0.0  # >0 时每个响应前等一会儿，模拟慢站
        self.close_after_response = False  # 响应后静默关闭连接：模拟池中连接已失效
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self._httpd.daemon_threads = True
        self._httpd.handle_error = self._quiet_handle_error
        host, port = self._httpd.server_address[:2]
        self.host = host
        self.port = port
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="fake-show-server", daemon=True
        )
        self._started = False

    # ---------- 生命周期 ----------
    def start(self) -> "FakeShowServer":
        if not self._started:
            self._thread.start()
            self._started = True
        return self

    def stop(self) -> None:
        if not self._started:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
        self._started = False

    def __enter__(self) -> "FakeShowServer":
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.stop()

    # ---------- 路由与记录 ----------
    def route(self, path: str, payload, status: int = 200, headers: dict | None = None) -> "FakeShowServer":
        with self._lock:
            self._routes[path] = (status, payload, dict(headers or {}))
        return self

    def requests_for(self, path: str) -> list:
        with self._lock:
            return [r for r in self.requests if r.path == path]

    def _quiet_handle_error(self, request, client_address) -> None:
        """客户端超时/主动断开时的连接错误不是测试失败，静音即可。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, ConnectionError):
            return
        ThreadingHTTPServer.handle_error(self._httpd, request, client_address)

    def last_request(self, path: str):
        hits = self.requests_for(path)
        return hits[-1] if hits else None

    # ---------- HTTP ----------
    def _handler_class(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                with server._lock:
                    server.connections += 1
                    server.active_connections += 1
                    server.max_active_connections = max(
                        server.max_active_connections, server.active_connections
                    )

            def finish(self):
                try:
                    super().finish()
                finally:
                    with server._lock:
                        server.active_connections = max(0, server.active_connections - 1)

            def log_message(self, fmt, *args):  # 静音: 不往 stderr 刷日志
                pass

            def do_GET(self):
                server._handle(self)

            def do_HEAD(self):
                server._handle(self, head=True)

            def do_POST(self):
                server._handle(self)

        return Handler

    def _handle(self, handler: BaseHTTPRequestHandler, head: bool = False) -> None:
        with self._lock:
            self.active_requests += 1
            self.max_active_requests = max(
                self.max_active_requests, self.active_requests
            )
        try:
            self._handle_inner(handler, head)
        finally:
            with self._lock:
                self.active_requests = max(0, self.active_requests - 1)

    def _handle_inner(self, handler: BaseHTTPRequestHandler, head: bool) -> None:
        url = urlparse(handler.path)
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        record = RecordedRequest(
            handler.command, url.path, parse_qs(url.query), dict(handler.headers), body
        )
        with self._lock:
            self.requests.append(record)
            spec = self._routes.get(url.path)
            delay = self.delay
        if delay > 0:
            time.sleep(delay)
        if spec is None:
            spec = (404, {"errno": 404, "msg": "no route: %s" % url.path}, {})
        status, payload, headers = spec
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(data)))
            for key, value in headers.items():
                handler.send_header(key, value)
            handler.end_headers()
            if not head:
                handler.wfile.write(data)
        except OSError:
            # 客户端超时或主动断开时写响应会失败，这是用例的预期路径。
            pass
        # 不回 Connection: close 头，只让服务端静默断链：客户端的 keep-alive 池
        # 里会留下一条死连接，下一次请求必须靠传输层重试兜底。
        if self.close_after_response:
            handler.close_connection = True
