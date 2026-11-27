"""T1 引擎特征化测试：用假客户端钉住 Engine 现有行为。

只断言外部可观察行为：任务状态、事件流、客户端被调用的参数与时刻。
不碰 core/ 一行代码；真实时钟只用于等待，单条 sleep 不超过 6s。
"""

from __future__ import annotations

import threading
import time
import unittest

from core.bili import OrderFailure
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


def wait_for(predicate, timeout: float = 5.0, what: str = "条件") -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("%s 未在 %.1fs 内满足" % (what, timeout))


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

    def test_timed_mode_waits_then_fires_and_prewarms(self):
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus)
        target_ms = int(time.time() * 1000) + 1500

        task = engine.start(base_cfg(mode="timed", target_ms=target_ms))
        wait_done(engine, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(
            bus.statuses(task.id),
            ["preparing", "waiting", "firing", "success"],
            "定时模式的状态轨迹必须仍是 准备→等待→开抢→成功",
        )
        self.assertGreaterEqual(client.count("show.prewarm"), 1, "开抢前必须预热连接")

    def test_monitor_mode_polls_until_stock_then_fires(self):
        sku = {"id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 0}
        bus = RecordingBus()
        client = FakeClient(sku=sku, stock_script=[(0, sku), (0, sku), (5, sku)])
        engine = Engine(client, bus)

        task = engine.start(base_cfg(mode="monitor", monitor_ms=200))
        wait_done(engine, task)

        self.assertEqual(task.status, "success")
        self.assertGreaterEqual(client.count("stock_of"), 3, "库存为 0 时应继续轮询")
        self.assertEqual(bus.statuses(task.id), ["preparing", "monitoring", "firing", "success"])

    def test_errno_zero_without_order_id_is_not_success(self):
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("risk", 0, "返回成功但无订单号（疑似风控拦截）")])
        engine = Engine(client, bus)

        task = engine.start(base_cfg(mode="now", fire_seconds=1, retry_ms=50))
        wait_done(engine, task)

        self.assertEqual(task.status, "failed", "errno=0 但无订单号不能判成功")
        self.assertIn("无订单号", task.last_error)
        self.assertIsNone(task.order_id)
        self.assertEqual(client.count("pay"), 0, "没有订单号就不该去支付")

    def test_single_order_mode_submits_only_once_under_concurrency(self):
        client = FakeClient()
        engine = Engine(client, RecordingBus())

        task = engine.start(base_cfg(mode="now", concurrency=2, single_order=True))
        wait_done(engine, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(client.count("submit_order"), 1, "单订单模式下并发 worker 也只能提交一次")


class CancelTest(unittest.TestCase):
    def test_stop_halts_further_submissions_and_marks_stopped(self):
        gate = threading.Event()
        client = FakeClient(order_gate=gate, submit_script=[OrderFailure("retry", -1, "接口繁忙，请稍后再试")])
        engine = Engine(client, RecordingBus())

        task = engine.start(base_cfg(mode="now", concurrency=1, fire_seconds=5, retry_ms=50))
        wait_for(lambda: client.count("submit_order") >= 1, 5, "第一次 submit_order")

        self.assertTrue(engine.stop(task.id), "stop 应能找到正在跑的任务")
        gate.set()
        wait_done(engine, task)

        self.assertEqual(task.status, "stopped")
        self.assertEqual(client.count("submit_order"), 1, "按下停止后不得再发出 submit_order")


class BackoffTest(unittest.TestCase):
    def test_risk_control_backoff_never_shrinks(self):
        client = FakeClient(submit_script=[OrderFailure("risk", -412, "请求过于频繁，请稍后再试")])
        engine = Engine(client, RecordingBus())

        task = engine.start(base_cfg(mode="now", concurrency=1, fire_seconds=6, retry_ms=50))
        try:
            wait_for(lambda: client.count("submit_order") >= 3, 6, "三次下单尝试")
        finally:
            engine.stop(task.id)
        wait_done(engine, task)

        times = [c.at for c in client.calls_to("submit_order")[:3]]
        self.assertEqual(len(times), 3)
        gap1 = times[1] - times[0]
        gap2 = times[2] - times[1]
        self.assertGreaterEqual(gap1, 0.95, "命中 -412 后第一次退避不应短于 1s")
        self.assertGreaterEqual(gap2, gap1 - 0.05, "连续风控时退避间隔不得变短")


class ConfigValidationTest(unittest.TestCase):
    def test_missing_screen_id_is_rejected(self):
        engine = Engine(FakeClient(), RecordingBus())
        cfg = base_cfg()
        cfg.pop("screen_id")
        with self.assertRaises(ValueError):
            engine.start(cfg)

    def test_missing_sku_id_is_rejected(self):
        engine = Engine(FakeClient(), RecordingBus())
        cfg = base_cfg()
        cfg.pop("sku_id")
        with self.assertRaises(ValueError):
            engine.start(cfg)

    def test_empty_buyers_is_rejected(self):
        engine = Engine(FakeClient(), RecordingBus())
        with self.assertRaises(ValueError):
            engine.start(base_cfg(buyers=[]))

    def test_start_while_another_task_runs_is_rejected(self):
        gate = threading.Event()
        client = FakeClient(order_gate=gate)
        engine = Engine(client, RecordingBus())
        task = engine.start(base_cfg(mode="now", concurrency=1, fire_seconds=5))
        try:
            wait_for(lambda: task.status == "firing", 5, "首个任务进入 firing")
            with self.assertRaises(RuntimeError):
                engine.start(base_cfg(mode="now"))
        finally:
            engine.stop(task.id)
            gate.set()
            wait_done(engine, task)


if __name__ == "__main__":
    unittest.main()