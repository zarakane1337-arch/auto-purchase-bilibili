"""会员购协议线格式特征化(T2)。

真实 BiliClient 跑在本地桩上: 断言请求体字段形状、字符串化、时间偏移、
错误码分类与字段归一化。不联网、不写真实数据目录。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

from core.bili import BiliClient, build_deliver_info
from core.httpc import HostClient
from core.store import Store
from tests.support.fake_show_server import FakeShowServer

CREATE_V2 = "/api/ticket/order/createV2"
PREPARE = "/api/ticket/order/prepare"
PAY = "/api/ticket/order/pay"
BUYER_LIST = "/api/ticket/buyer/list"

# 注入的服务器时间偏移(秒): 与 raw 本机时间差 1 小时, 用来证明用的是校准时间
OFFSET = 3600.0


class StubbedClientCase(unittest.TestCase):
    """每个用例一个桩 + 一个指向桩的真实 BiliClient。"""

    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(os.path.join(self._tmp.name, "data.json"))
        self.store.set("cookies", {"SESSDATA": "sess", "bili_jct": "csrf-token"})
        self.client = BiliClient(
            self.store,
            None,
            scheme="http",
            show_host=self.server.host,
            show_port=self.server.port,
        )
        self.client.ts.offset = OFFSET
        self.addCleanup(self.client.show.close_all)

    def in_calibrated_window(self, fn):
        """在调用前后取校准时间窗口, 返回 (结果, lo_ms, hi_ms)。"""
        lo = int((time.time() + OFFSET) * 1000)
        result = fn()
        hi = int((time.time() + OFFSET) * 1000)
        return result, lo, hi


class CreateV2WireFormatTest(StubbedClientCase):
    def test_create_v2_body_shape(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 456}})
        buyers = [
            {"id": 11, "name": "张三", "tel": "13800000001",
             "personal_id": "110101199001010011", "id_type": 0},
            {"id": 12, "name": "李四", "tel": "13800000002",
             "personal_id": "110101199001010022", "id_type": 0},
        ]
        deliver = build_deliver_info({"deliver": "electronic"}, buyers[0])

        _, lo, hi = self.in_calibrated_window(lambda: self.client.create_order(
            project_id=100, screen_id=200, sku_id=300, count=len(buyers),
            price=5000, buyer_info=buyers, deliver_info=deliver, token="tok-1",
        ))

        req = self.server.last_request(CREATE_V2)
        self.assertIsNotNone(req, "createV2 请求没有到达本地桩")
        body = req.json()

        # buyer_info / deliver_info 必须是 JSON 字符串, 不是对象
        self.assertIsInstance(body["buyer_info"], str)
        self.assertIsInstance(body["deliver_info"], str)
        self.assertEqual([b["id"] for b in json.loads(body["buyer_info"])], [11, 12])
        self.assertEqual(json.loads(body["deliver_info"])["tel"], "13800000001")

        # timestamp = 校准服务器时间 + 5000
        self.assertGreaterEqual(body["timestamp"], lo + 5000)
        self.assertLessEqual(body["timestamp"], hi + 5000)
        self.assertGreater(body["timestamp"] - int(time.time() * 1000), 3_600_000)

        # 风控四键
        self.assertEqual(body["deviceId"], "")
        self.assertEqual(body["newRisk"], "true")
        self.assertEqual(body["requestSource"], "neul-next")
        click = body["clickPosition"]
        self.assertEqual(set(click), {"x", "y", "origin", "now"})
        self.assertEqual(click["now"], body["timestamp"] - 5000)
        self.assertEqual(click["origin"], body["timestamp"] - 13000)

        # 顶层联系人取第一位观演人
        self.assertEqual(body["buyer"], "11")
        self.assertEqual(body["tel"], "13800000001")

        # 金额 = 单价 * 人数; count = 观演人数
        self.assertEqual(body["count"], len(buyers))
        self.assertEqual(body["pay_money"], 5000 * len(buyers))

        # 查询参数
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.query["project_id"], ["100"])
        self.assertEqual(req.query["screen_id"], ["200"])
        self.assertEqual(req.query["sku_id"], ["300"])


class TransportSeamTest(unittest.TestCase):
    def test_default_host_client_unchanged(self):
        client = HostClient("show.bilibili.com")
        self.assertEqual(client.host, "show.bilibili.com")
        self.assertEqual(client.port, 443)
        self.assertEqual(client.scheme, "https")

    def test_http_scheme_targets_loopback_stub(self):
        with FakeShowServer() as server:
            server.route("/", {"errno": 0})
            client = HostClient(server.host, port=server.port, scheme="http")
            self.addCleanup(client.close_all)
            self.assertEqual(client.prewarm(2), 2)
            hits = server.requests_for("/")
            self.assertEqual(len(hits), 2)
            self.assertTrue(all(r.host.startswith("127.0.0.1") for r in hits))
