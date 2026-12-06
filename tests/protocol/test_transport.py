"""传输层接缝：keep-alive 复用、错误传播、超时真的下传。

T2 把目标主机/协议做成注入口之后，这三条只能在回环上的假服务端里验证：
连不上、不回应、连两次 —— 都是以前只能靠真实站点才碰得到的路径。
"""

from __future__ import annotations

import socket
import threading
import time
import unittest

from core.httpc import HostClient
from tests.support.fake_show_server import FakeShowServer

PROJECT = "/api/ticket/project/getV2"


class KeepAliveTest(unittest.TestCase):
    def test_two_requests_reuse_one_tcp_connection(self):
        with FakeShowServer() as server:
            server.route(PROJECT, {"errno": 0, "data": {}})
            client = HostClient(server.host, port=server.port, pool_size=4,
                                timeout=5.0, scheme="http")
            try:
                client.get(PROJECT)
                client.get(PROJECT)
            finally:
                client.close_all()

        self.assertEqual(len(server.requests), 2)
        self.assertEqual(server.connections, 1, "第二个请求应该复用池里的连接")


class ErrorPropagationTest(unittest.TestCase):
    def test_refused_connection_raises_oserror(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()  # 端口空出来但没人监听 -> 连接被拒

        client = HostClient("127.0.0.1", port=port, pool_size=2,
                            timeout=1.0, scheme="http")
        try:
            with self.assertRaises(OSError):
                client.get(PROJECT)
        finally:
            client.close_all()

    def test_silent_server_hits_the_configured_timeout(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.settimeout(0.2)
        port = listener.getsockname()[1]
        held: list = []
        stop = threading.Event()

        def accept_loop() -> None:
            while not stop.is_set():
                try:
                    held.append(listener.accept()[0])
                except OSError:
                    continue

        thread = threading.Thread(target=accept_loop, name="silent-server", daemon=True)
        thread.start()
        try:
            client = HostClient("127.0.0.1", port=port, pool_size=1,
                                timeout=0.3, scheme="http")
            started = time.monotonic()
            try:
                with self.assertRaises(OSError):
                    client.get(PROJECT)
            finally:
                client.close_all()
            self.assertLess(time.monotonic() - started, 5.0, "超时参数没有下传到 socket")
        finally:
            stop.set()
            thread.join(timeout=2)
            listener.close()
            for conn in held:
                conn.close()

    def test_error_status_is_returned_not_raised(self):
        with FakeShowServer() as server:
            server.route(PROJECT, {"errno": -412, "msg": "请求过于频繁"}, status=412)
            client = HostClient(server.host, port=server.port, pool_size=2,
                                timeout=5.0, scheme="http")
            try:
                resp = client.get(PROJECT)
            finally:
                client.close_all()

        self.assertEqual(resp.status, 412)
        self.assertEqual(resp.json()["errno"], -412, "风控由上层按 errno 分类，传输层不改写")


class PerRequestTimeoutTest(unittest.TestCase):
    def test_pooled_connection_honors_per_request_timeout(self):
        with FakeShowServer() as server:
            server.route(PROJECT, {"errno": 0, "data": {}})
            client = HostClient(server.host, port=server.port, pool_size=4,
                                timeout=5.0, scheme="http")
            try:
                client.get(PROJECT)  # 先建连并放进池
                server.delay = 1.0
                started = time.monotonic()
                with self.assertRaises(OSError):
                    client.get(PROJECT, timeout=0.2)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 0.5, "per-request timeout 没有下传到池化 socket")

                # AC-2：坏连接必须被丢弃，下一次正常请求重新建连即可成功。
                server.delay = 0.0
                resp = client.get(PROJECT)
            finally:
                client.close_all()

        self.assertEqual(resp.status, 200)
        self.assertEqual(server.connections, 2, "超时连接应被丢弃并重新建连")


class GetRetryTest(unittest.TestCase):
    def test_get_retries_once_when_pooled_connection_was_closed(self):
        with FakeShowServer() as server:
            server.route(PROJECT, {"errno": 0, "data": {}})
            server.close_after_response = True  # 响应后静默断链，客户端仍会池化这条连接
            client = HostClient(server.host, port=server.port, pool_size=2,
                                timeout=5.0, scheme="http")
            try:
                first = client.get(PROJECT)
                self.assertEqual(first.status, 200)
                time.sleep(0.05)  # 等 FIN 到达，确保第二次用的是死连接
                second = client.get(PROJECT)
            finally:
                client.close_all()

        self.assertEqual(second.status, 200)
        self.assertEqual(len(server.requests_for(PROJECT)), 2, "重试后服务端应收到 2 次请求")
        self.assertEqual(server.connections, 2, "重试必须换新连接，不能复用死连接")

    def test_post_is_never_retried_on_connection_close(self):
        with FakeShowServer() as server:
            server.route(PROJECT, {"errno": 0, "data": {}})
            server.route("/api/ticket/order/createV2", {"errno": 0, "data": {}})
            server.close_after_response = True
            client = HostClient(server.host, port=server.port, pool_size=2,
                                timeout=5.0, scheme="http")
            try:
                client.get(PROJECT)  # 预热连接；响应后服务端断链
                time.sleep(0.05)
                before = server.connections
                with self.assertRaises(OSError):
                    client.post("/api/ticket/order/createV2", body={"a": 1})
                self.assertEqual(
                    server.connections, before, "POST 不得自动重连重试"
                )
                self.assertLessEqual(
                    len(server.requests_for("/api/ticket/order/createV2")), 1,
                    "POST 在传输层最多只发一次",
                )
            finally:
                client.close_all()


class PrewarmTest(unittest.TestCase):
    """并行预热：HEAD、轻量路径、并发上限、截止与失败降级。"""

    def test_prewarm_uses_head_instead_of_full_get(self):
        with FakeShowServer() as server:
            server.route("/warm", {"ok": True})
            client = HostClient(server.host, port=server.port, pool_size=8,
                                timeout=5.0, scheme="http")
            try:
                ok = client.prewarm(3, path="/warm")
            finally:
                client.close_all()

        hits = server.requests_for("/warm")
        self.assertEqual(ok, 3)
        self.assertEqual(len(hits), 3)
        self.assertTrue(all(r.method == "HEAD" for r in hits), "预热不能拉整页 HTML")

    def test_parallel_prewarm_respects_max_parallel_and_finishes_sooner(self):
        with FakeShowServer() as server:
            server.delay = 0.2
            server.route("/warm", {"ok": True})
            client = HostClient(server.host, port=server.port, pool_size=8,
                                timeout=5.0, scheme="http")
            started = time.monotonic()
            try:
                ok = client.prewarm(
                    6, path="/warm",
                    deadline=time.time() + 5.0,
                    max_parallel=2,
                )
            finally:
                client.close_all()
            elapsed = time.monotonic() - started

        self.assertEqual(ok, 6)
        self.assertLessEqual(server.max_active_requests, 2, "不能超过 max_parallel")
        self.assertLessEqual(server.max_active_connections, 6, "总连接数不能超过 count")
        self.assertLess(elapsed, 1.0, "并行预热应明显快于 6×0.2s 串行")

    def test_deadline_already_passed_returns_zero_without_requests(self):
        with FakeShowServer() as server:
            server.route("/warm", {"ok": True})
            client = HostClient(server.host, port=server.port, pool_size=4,
                                timeout=5.0, scheme="http")
            try:
                ok = client.prewarm(4, path="/warm", deadline=time.time() - 1)
            finally:
                client.close_all()

        self.assertEqual(ok, 0)
        self.assertEqual(server.requests_for("/warm"), [])

    def test_deadline_abandons_slow_prewarm(self):
        with FakeShowServer() as server:
            server.delay = 0.6
            server.route("/warm", {"ok": True})
            client = HostClient(server.host, port=server.port, pool_size=4,
                                timeout=5.0, scheme="http")
            started = time.monotonic()
            try:
                ok = client.prewarm(
                    4, path="/warm",
                    deadline=time.time() + 0.15,
                    max_parallel=1,
                )
            finally:
                client.close_all()
            elapsed = time.monotonic() - started

        self.assertEqual(ok, 0, "截止前没有完整预热，不应虚报成功数")
        self.assertLess(elapsed, 0.5, "必须到点返回，不能等完 0.6s 响应")

    def test_connection_errors_only_affect_success_count(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()

        client = HostClient("127.0.0.1", port=port, pool_size=2,
                            timeout=0.5, scheme="http")
        try:
            ok = client.prewarm(2, deadline=time.time() + 2.0)
        finally:
            client.close_all()
        self.assertEqual(ok, 0, "预热失败只影响计数，不向上抛")


if __name__ == "__main__":
    unittest.main()
