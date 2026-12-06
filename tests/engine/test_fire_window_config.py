"""SPEC-007：开抢窗口参数、配置 clamp、场次/票档、限购与邮寄限制。"""

from __future__ import annotations

import unittest

from core.bili import OrderFailure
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
        "retry_ms": 50,
        "fire_seconds": 2,
    }
    cfg.update(overrides)
    return cfg


def two_buyers() -> list:
    return [
        {"name": "张三", "personal_id": "110101199003071234", "tel": "13800138000"},
        {"name": "李四", "personal_id": "110101199003071235", "tel": "13800138001"},
    ]


class FireWindowTest(unittest.TestCase):
    def make_engine(self):
        clock = FakeClock()
        client = FakeClient(clock=clock)
        bus = RecordingBus()
        return clock, client, bus, Engine(client, bus, clock=clock)

    def test_retry_ms_and_fire_seconds_below_minimum_are_clamped_with_warn(self):
        clock, client, bus, engine = self.make_engine()
        task = engine.start(base_cfg(mode="now", retry_ms=0, fire_seconds=0))
        wait_task(bus, task)

        self.assertEqual(task.cfg["retry_ms"], 50)
        self.assertEqual(task.cfg["fire_seconds"], 1)
        messages = bus.messages()
        self.assertTrue(any("retry_ms" in m and "50" in m for m in messages), messages)
        self.assertTrue(any("fire_seconds" in m for m in messages), messages)

    def test_now_mode_honors_fire_seconds_window(self):
        clock, client, bus, engine = self.make_engine()
        client.submit_script = [OrderFailure("retry", -1, "接口繁忙")]

        task = engine.start(base_cfg(
            mode="now", concurrency=1, fire_seconds=1, retry_ms=50,
        ))
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        elapsed_ms = task.finished_at - task.fire_at
        self.assertGreaterEqual(elapsed_ms, 900, "now 模式应按 fire_seconds=1 结束")
        self.assertLessEqual(elapsed_ms, 1600)
        self.assertGreaterEqual(client.count("submit_order"), 1)

    def test_timed_mode_ignores_max_seconds_and_honors_fire_seconds(self):
        clock, client, bus, engine = self.make_engine()
        client.submit_script = [OrderFailure("retry", -1, "接口繁忙")]
        target_local = clock.now() + 0.5

        task = engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            fire_seconds=2,
            max_seconds=10,
            concurrency=1,
            retry_ms=50,
        ))
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        elapsed_ms = task.finished_at - task.fire_at
        self.assertGreaterEqual(elapsed_ms, 1500, "开抢阶段应约 2s 结束")
        self.assertLessEqual(elapsed_ms, 3000, "timed 不得被 max_seconds=10 拉长")

    def test_monitor_max_seconds_below_minimum_is_clamped_with_warn(self):
        clock, client, bus, engine = self.make_engine()
        sku = {"id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 0}
        client.stock_script = [(0, sku)]

        task = engine.start(base_cfg(
            mode="monitor", monitor_ms=800, max_seconds=5, fire_seconds=2,
        ))
        wait_task(bus, task)

        self.assertEqual(task.cfg["max_seconds"], 10)
        self.assertTrue(any("max_seconds" in m for m in bus.messages()), bus.messages())

    def test_monitor_mode_uses_max_seconds_as_total_deadline(self):
        clock, client, bus, engine = self.make_engine()
        sku = {"id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 0}
        client.stock_script = [(0, sku)]

        task = engine.start(base_cfg(
            mode="monitor", monitor_ms=800, max_seconds=10, fire_seconds=2,
        ))
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        self.assertIn("蹲票超时", task.detail)
        elapsed_ms = task.finished_at - task.created_at
        self.assertGreaterEqual(elapsed_ms, 9500, "monitor 应蹲满 max_seconds")
        self.assertLessEqual(elapsed_ms, 11500)
        self.assertGreaterEqual(client.count("stock_of"), 2)


class ConfigValidationTest(unittest.TestCase):
    def make_engine(self, client=None):
        clock = FakeClock()
        client = client or FakeClient(clock=clock)
        bus = RecordingBus()
        return clock, client, bus, Engine(client, bus, clock=clock)

    def test_declared_sku_screen_mismatch_is_rejected_before_start(self):
        _clock, _client, _bus, engine = self.make_engine()
        with self.assertRaisesRegex(ValueError, "场次与票档不匹配"):
            engine.start(base_cfg(mode="now", screen_id=9999, sku_screen_id=2002))

    def test_screen_and_sku_mismatch_fails_before_submitting(self):
        _clock, client, bus, engine = self.make_engine()
        task = engine.start(base_cfg(mode="now", screen_id=9999))
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        self.assertIn("场次与票档不匹配", task.detail)
        self.assertEqual(client.count("submit_order"), 0)

    def test_limit_exceeded_only_warns(self):
        clock = FakeClock()
        client = FakeClient(
            clock=clock,
            sku={"id": 3003, "screen_id": 2002, "desc": "看台 A",
                 "price": 48000, "stock": 10, "limit": 1},
        )
        _clock, _client, bus, engine = self.make_engine(client)
        task = engine.start(base_cfg(mode="now", buyers=two_buyers()))
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertTrue(any("限购" in m for m in bus.messages()), bus.messages())

    def test_express_delivery_is_rejected_before_start(self):
        _clock, _client, _bus, engine = self.make_engine()
        with self.assertRaisesRegex(ValueError, "邮寄模式暂未开放"):
            engine.start(base_cfg(mode="now", deliver="express"))

    def test_legacy_max_seconds_only_still_starts_timed_task(self):
        clock, client, bus, engine = self.make_engine()
        target_local = clock.now() + 1.0
        task = engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            max_seconds=10,
        ))
        wait_task(bus, task)
        self.assertEqual(task.status, "success")
        self.assertGreaterEqual(client.count("submit_order"), 1)


if __name__ == "__main__":
    unittest.main()
