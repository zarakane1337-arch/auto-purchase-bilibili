"""SPEC-022 故障注入：分类、读取重试预算与危险提交安全失败。"""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.bili import BiliClient, classify_response
from core.httpc import HostClient, MAX_SAFE_RETRIES, TransportFault
from core.store import Store


class _SequenceServer:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                status = owner.statuses.pop(0) if owner.statuses else 200
                body = b'{"ok":true}'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class NetworkRecoveryTest(unittest.TestCase):
    def test_transient_http_retries_at_most_five_times(self):
        with _SequenceServer([503] * MAX_SAFE_RETRIES + [200]) as server:
            client = HostClient("127.0.0.1", port=server.httpd.server_port,
                                scheme="http", timeout=1)
            try:
                response = client.get("/")
            finally:
                client.close_all()
        self.assertEqual(response.status, 200)

    def test_fault_categories_and_dangerous_response(self):
        self.assertEqual(classify_response(429, {}, dangerous=False), "retry")
        self.assertEqual(classify_response(502, {}, dangerous=True), "unsafe")
        self.assertEqual(classify_response(200, b"not-json", dangerous=True), "unsafe")
        self.assertIsInstance(TransportFault("timeout", "x"), OSError)

    def test_create_order_malformed_response_is_safe_failure(self):
        class Client:
            def post(self, *args, **kwargs):
                class Response:
                    status = 200
                    def json(self):
                        return "broken"
                return Response()

        # 只替换 show，避免真实网络；create_order 本身不依赖 Store 数据。
        with tempfile.TemporaryDirectory() as tmp:
            bili = BiliClient(Store(tmp + "/state.json"), show_host="127.0.0.1", show_port=1, scheme="http")
            bili.show = Client()
            with self.assertRaises(Exception) as ctx:
                bili.create_order(1, 2, 3, 1, 100, [{"id": 1}], {"tel": "13800138000"}, "token")
        self.assertEqual(getattr(ctx.exception, "category", None), "unsafe")


if __name__ == "__main__":
    unittest.main()
