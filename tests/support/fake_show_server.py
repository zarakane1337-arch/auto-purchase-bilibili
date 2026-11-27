"""会员购本地桩服务端(标准库, 零第三方依赖)。

真实 BiliClient 指向本桩, 用请求记录把线格式钉死:
- ThreadingHTTPServer + port=0, 只监听 127.0.0.1, 用例结束 shutdown。
- 按路由返回预设 JSON, 记录方法 / 路径 / 查询串 / 请求头 / 请求体。
- 记录里带 Host 头, 用来断言请求确实只打到回环地址。
"""

from __future__ import annotations

import json
import threading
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
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self._httpd.daemon_threads = True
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

            def log_message(self, fmt, *args):  # 静音: 不往 stderr 刷日志
                pass

            def do_GET(self):
                server._handle(self)

            def do_POST(self):
                server._handle(self)

        return Handler

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        url = urlparse(handler.path)
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        record = RecordedRequest(
            handler.command, url.path, parse_qs(url.query), dict(handler.headers), body
        )
        with self._lock:
            self.requests.append(record)
            spec = self._routes.get(url.path)
        if spec is None:
            spec = (404, {"errno": 404, "msg": "no route: %s" % url.path}, {})
        status, payload, headers = spec
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(data)))
        for key, value in headers.items():
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(data)
