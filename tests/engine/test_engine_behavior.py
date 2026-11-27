"""T1 引擎特征化测试：用假客户端钉住 Engine 现有行为。

只断言外部可观察行为：任务状态、事件流、客户端被调用的参数与时刻。
不碰 core/ 一行代码；真实时钟只用于等待，单条 sleep 不超过 6s。
"""

from __future__ import annotations

import time
import unittest

from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus

TERMINAL = ("success", "failed", "stopped")


def wait_done(engine: Engine, task, timeout: float = 10.0):
    """等任务进入终态；超时直接失败，失败信息带当前状态。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if task.status in TERMINAL:
            return task
        time.sleep(0.01)
    raise AssertionError("任务未在 %.1fs 内结束，当前状态 %s" % (timeout, task.status))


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
        "monitor_ms": 200,
        "fire_seconds": 2,
    }
    cfg.update(overrides)
    return cfg


class NowModeTest(unittest.TestCase):
    def test_now_mode_success_places_order_and_pays(self):
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus)

        task = engine.start(base_cfg(mode="now"))
        wait_done(engine, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(task.order_id, "ORDER-1")
        self.assertTrue(task.pay_url, "成功下单后 pay_url 必须非空")
        self.assertGreaterEqual(task.attempts, 1)
        self.assertEqual(len(client.calls_to("pay")), 1, "成功后必须调一次 pay")


if __name__ == "__main__":
    unittest.main()
