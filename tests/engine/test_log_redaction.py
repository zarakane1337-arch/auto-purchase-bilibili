"""SPEC-011：任务日志里的联系人手机号必须打码，且关键日志仍在。"""

from __future__ import annotations

import unittest

from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.fake_clock import FakeClock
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
        "addr_name": "联系人",
        "addr_tel": "13800138000",
        "retry_ms": 50,
        "fire_seconds": 2,
    }
    cfg.update(overrides)
    return cfg


class ContactLogRedactionTest(unittest.TestCase):
    def test_contact_phone_is_masked_and_core_logs_remain(self):
        clock = FakeClock()
        client = FakeClient(clock=clock)
        bus = RecordingBus()
        engine = Engine(client, bus, clock=clock)

        task = engine.start(base_cfg())
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        messages = bus.messages()
        joined = "\n".join(messages)

        self.assertIn("联系人：联系人 138****8000", joined)
        self.assertNotIn("13800138000", joined, "完整手机号不得进入日志")
        self.assertTrue(any(m.startswith("下单参数：count=1") for m in messages),
                        "下单参数日志必须保留")
        self.assertTrue(any("已生成订单" in m for m in messages),
                        "成功日志必须保留")


if __name__ == "__main__":
    unittest.main()
