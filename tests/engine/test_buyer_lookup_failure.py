"""SPEC-006：buyer/list 失败必须作为接口错误上报，不能伪装成实名缺失。"""

from __future__ import annotations

import unittest

from core.bili import BiliError
from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.waiting import wait_task


def base_cfg(**overrides) -> dict:
    cfg = {
        "mode": "now",
        "project_id": 1001,
        "screen_id": 2002,
        "sku_id": 3003,
        "buyers": [{
            "name": "张三",
            "personal_id": "110101199003071234",
            "tel": "13800138000",
        }],
        "retry_ms": 50,
        "fire_seconds": 2,
    }
    cfg.update(overrides)
    return cfg


class BuyerLookupFailureTest(unittest.TestCase):
    def test_auth_error_from_buyer_list_is_reported_as_api_error(self):
        client = FakeClient()

        def fail_buyer_list(project_id, buyers):
            raise BiliError(-101, "请先登录")

        client.resolve_buyers = fail_buyer_list
        bus = RecordingBus()
        engine = Engine(client, bus)

        task = engine.start(base_cfg(mode="now"))
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        self.assertIn("接口错误：请先登录", task.detail)
        self.assertNotIn("实名信息不完整", task.detail)
        self.assertEqual(client.count("submit_order"), 0)


if __name__ == "__main__":
    unittest.main()
