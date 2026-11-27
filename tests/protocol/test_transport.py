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


if __name__ == "__main__":
    unittest.main()
