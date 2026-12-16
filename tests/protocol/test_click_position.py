"""SPEC-015：下单体 clickPosition 坐标随机化。

通过公开的构造参数注入随机源，并从假服务端记录的请求体验证：x/y 落在配置区间、
随调用变化；origin/now 的相对偏移保持不变；同种子可复现、异种子不同。
"""

from __future__ import annotations

import os
import random
import tempfile
import unittest

from core.bili import (
    CLICK_X_MAX,
    CLICK_X_MIN,
    CLICK_Y_MAX,
    CLICK_Y_MIN,
    BiliClient,
)
from core.store import Store
from tests.support.fake_show_server import FakeShowServer

CREATE_V2 = "/api/ticket/order/createV2"


class ClickPositionOrderBodyTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(os.path.join(self._tmp.name, "data.json"))
        self.store.set("cookies", {"SESSDATA": "s", "bili_jct": "c"})

    def _order_clicks(self, seed: int, calls: int = 6) -> list:
        """用固定种子构造客户端，通过 create_order 发出请求并读回 clickPosition。"""
        client = BiliClient(
            self.store,
            scheme="http",
            show_host=self.server.host,
            show_port=self.server.port,
            encode="json",
            rng=random.Random(seed),
        )
        self.addCleanup(client.show.close_all)
        buyer_info = [{
            "id": 11, "name": "张三", "tel": "13800000001",
            "personal_id": "110101199001010011", "id_type": 0,
        }]
        deliver_info = {"deliver": "electronic", "name": "张三", "tel": "13800000001"}
        before = len(self.server.requests_for(CREATE_V2))
        for _ in range(calls):
            client.create_order(
                100, 200, 300, 1, 5000, buyer_info, deliver_info, token="tok",
            )
        requests = self.server.requests_for(CREATE_V2)[before:]
        self.assertEqual(len(requests), calls)
        out = []
        for req in requests:
            body = req.json()
            out.append((body["timestamp"], body["clickPosition"]))
        return out

    def test_order_bodies_get_varying_in_range_coordinates(self):
        records = self._order_clicks(2024)
        xs, ys = set(), set()
        for timestamp, click in records:
            self.assertEqual(set(click), {"x", "y", "origin", "now"})
            self.assertEqual(click["now"], timestamp - 5000)
            self.assertEqual(click["origin"], timestamp - 13000)
            self.assertGreaterEqual(click["x"], CLICK_X_MIN)
            self.assertLessEqual(click["x"], CLICK_X_MAX)
            self.assertGreaterEqual(click["y"], CLICK_Y_MIN)
            self.assertLessEqual(click["y"], CLICK_Y_MAX)
            xs.add(click["x"])
            ys.add(click["y"])
        self.assertGreater(len(xs), 1, "多次下单的 x 坐标应变化")
        self.assertGreater(len(ys), 1, "多次下单的 y 坐标应变化")

    def test_same_seed_reproducible_different_seed_differs(self):
        def positions(seed: int) -> list:
            return [(click["x"], click["y"]) for _ts, click in self._order_clicks(seed, 4)]

        a = positions(7)
        b = positions(7)
        self.assertEqual(a, b, "同一随机种子必须可复现")
        c = positions(8)
        self.assertNotEqual(a, c, "不同随机种子应产生不同序列")


if __name__ == "__main__":
    unittest.main()
