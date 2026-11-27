"""非单订单模式：并发 worker 各自下单，任务只记住一张订单。

single_order=False 时引擎不拿「一单一单来」的锁，两个 worker 可以同时处在
submit_order 里。用例用一次握手把这个重叠钉死：A 卡在 submit_order 里等 B 也进来，
B 只有真的进来才会放行 A —— 如果锁还在，A 会等到超时，B 也就不会有第二次提交。
"""

from __future__ import annotations

import threading
import unittest

from core.bili import OrderSuccess
from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.waiting import wait_task


class WinnerTest(unittest.TestCase):
    def test_parallel_workers_overlap_and_the_task_keeps_one_order(self):
        a_in = threading.Event()
        b_in = threading.Event()

        def slow_a(_client):
            a_in.set()
            self.assertTrue(b_in.wait(5), "第二个 worker 没能同时下单：下单被串行化了")
            return OrderSuccess("ORDER-A", "https://show.bilibili.com/order/ORDER-A", 48000)

        def fast_b(_client):
            b_in.set()
            return OrderSuccess("ORDER-B", "https://show.bilibili.com/order/ORDER-B", 48000)

        client = FakeClient(submit_script=[slow_a, fast_b])
        bus = RecordingBus()
        engine = Engine(client, bus)
        task = engine.start({
            "mode": "now",
            "project_id": 1001,
            "screen_id": 2002,
            "sku_id": 3003,
            "buyers": [{"name": "张三", "personal_id": "110101199003071234",
                        "tel": "13800138000"}],
            "retry_ms": 50,
            "fire_seconds": 3,
            "concurrency": 2,
            "single_order": False,
        })

        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(client.count("submit_order"), 2, "两个 worker 各下了一单")
        self.assertIn(task.order_id, ("ORDER-A", "ORDER-B"), "任务只记一张订单")
        self.assertTrue(task.pay_url.endswith(task.order_id), "支付链接跟着那张订单走")


if __name__ == "__main__":
    unittest.main()
