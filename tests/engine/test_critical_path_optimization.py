"""关键路径快路径回归：重试不得重复构造不变的协议字段。"""

import unittest

from core.bili import OrderFailure, OrderSuccess
from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.waiting import wait_task


class PreparedClient(FakeClient):
    def __init__(self):
        super().__init__(submit_script=[
            OrderFailure("retry", 500, "busy"),
            OrderSuccess("ORDER-FAST", "https://show.bilibili.com/platform/orderDetail.html?orderId=ORDER-FAST", 48000),
        ])
        self.prepare_calls = 0

    def prepare_submission(self, buyers, deliver_cfg):
        self.prepare_calls += 1
        return ([{"id": 11, "name": "张三", "tel": "13800138000", "personal_id": "110101199003071234", "id_type": 0}],
                {"name": "张三", "tel": "13800138000", "addr_id": 0, "addr": "", "addr_detail": ""})

    def submit_order(self, *args, **kwargs):
        self._record("submit_order", args, kwargs)
        return self._take("submit_order", self.submit_script)


class CriticalPathOptimizationTest(unittest.TestCase):
    def test_prepared_submission_is_reused_for_retries(self):
        client = PreparedClient()
        bus = RecordingBus()
        task = Engine(client, bus).start({
            "mode": "now", "project_id": 1001, "screen_id": 2002, "sku_id": 3003,
            "buyers": [{"name": "张三", "personal_id": "110101199003071234", "tel": "13800138000"}],
            "retry_ms": 50, "fire_seconds": 2, "jitter": 0, "concurrency": 1,
        })
        wait_task(bus, task)
        self.assertEqual(task.status, "success")
        self.assertEqual(client.prepare_calls, 1)
        calls = client.calls_to("submit_order")
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0].kwargs["_prepared"], calls[1].kwargs["_prepared"])


if __name__ == "__main__":
    unittest.main()
