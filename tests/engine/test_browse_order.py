"""SPEC-015 / FR-6：下单前必须保持「拉项目详情 → 拉观演人 → 下单(prepare)」的顺序。

引擎在 _run 里先 project_normalized（getV2）→ resolve_buyers（buyer/list），
之后才 submit_order（内部 prepare）。本用例断言这个调用顺序没有被改坏。
"""

from __future__ import annotations

import unittest

from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.fake_clock import FakeClock
from tests.support.waiting import wait_task


class BrowseBeforeOrderTest(unittest.TestCase):
    def test_project_and_buyers_are_queried_before_submit(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus, clock=clock)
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
            "fire_seconds": 1,
        }
        task = engine.start(cfg)
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        names = [c.name for c in client.calls]
        self.assertIn("project_normalized", names)
        self.assertIn("resolve_buyers", names)
        self.assertIn("submit_order", names)
        self.assertLess(
            names.index("project_normalized"), names.index("resolve_buyers"),
            "必须先拉项目详情再拉观演人，实际=%r" % names,
        )
        self.assertLess(
            names.index("resolve_buyers"), names.index("submit_order"),
            "必须先拉观演人再下单，实际=%r" % names,
        )


if __name__ == "__main__":
    unittest.main()
