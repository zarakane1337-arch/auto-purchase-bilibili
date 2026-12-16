"""T3 时钟与任务 ID 注入：秒边界等待节奏、45s 重对时、假时钟下不真实阻塞。

断言对象仍是外部可观察行为：任务状态轨迹、事件流、客户端被调用的次数与参数，
以及「注入的时钟被要求睡了多久」。用例自身不出现真实等待（除轮询任务状态）。
"""

from __future__ import annotations

import re
import time
import unittest

from core.bili import OrderFailure
from core.engine import Engine
from tests.support.fake_client import FakeClient, FakeTimeSync, RecordingBus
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


class RecordingTimeSync(FakeTimeSync):
    """记住每次 sync 的轮数：45s 补对时用的是 3 轮，启动时是 6 轮。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.rounds: list = []

    def sync(self, rounds: int = 6) -> float:
        self.rounds.append(rounds)
        return super().sync(rounds)


class TimedWaitRhythmTest(unittest.TestCase):
    def test_far_out_wait_is_coarse_and_near_fire_wait_is_fine(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus, clock=clock)
        target_ms = int((clock.now() + 30) * 1000)

        task = engine.start(base_cfg(mode="timed", target_ms=target_ms))
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        sleeps = clock.recorded()
        self.assertTrue(sleeps, "假时钟必须收到 sleep 调用，而不是被真实 time.sleep 绕过")

        # 剩余约 30s 时走粗睡分支：sleep(min(remain-5, 8))，睡醒后剩余落在 [remain-8, remain-5]。
        first = sleeps[0]
        self.assertGreaterEqual(first, 5.0, "剩余 30s 时必须粗睡而不是细睡，首个 sleep=%r" % first)
        self.assertLessEqual(first, 8.0, "粗睡封顶 8s，首个 sleep=%r" % first)

        fine_index = next((i for i, s in enumerate(sleeps) if s <= 0.02), None)
        self.assertIsNotNone(fine_index, "临近开抢必须出现 0.01 级细睡，记录=%r" % sleeps[:20])
        self.assertTrue(
            all(s > 0.02 for s in sleeps[:fine_index]),
            "细睡不得出现在粗睡之前，记录=%r" % sleeps[:fine_index + 3],
        )
        self.assertGreaterEqual(
            len([s for s in sleeps if s <= 0.02]), 1, "细睡次数至少 1"
        )


class ResyncTest(unittest.TestCase):
    def test_waiting_more_than_45s_re_syncs_with_three_rounds(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient()
        client.ts = RecordingTimeSync()
        engine = Engine(client, bus, clock=clock)
        target_ms = int((clock.now() + 60) * 1000)

        started = time.time()
        task = engine.start(base_cfg(mode="timed", target_ms=target_ms))
        wait_task(bus, task)
        elapsed = time.time() - started

        self.assertEqual(task.status, "success")
        self.assertEqual(client.ts.rounds[0], 6, "启动时仍是一次 6 轮对时")
        self.assertIn(
            3, client.ts.rounds[1:],
            "假时钟推进超过 45s 后必须补一次 3 轮对时，实际=%r" % (client.ts.rounds,),
        )
        self.assertLess(elapsed, 1.0, "假时钟下 60s 等待不得真实阻塞（实际 %.2fs）" % elapsed)


class FakeClockEndToEndTest(unittest.TestCase):
    def test_timed_mode_reaches_success_without_real_waiting(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus, clock=clock)
        target_ms = int((clock.now() + 12) * 1000)

        started = time.time()
        task = engine.start(base_cfg(mode="timed", target_ms=target_ms))
        wait_task(bus, task)
        elapsed = time.time() - started

        self.assertEqual(task.status, "success")
        self.assertEqual(task.order_id, "ORDER-1")
        self.assertEqual(client.count("submit_order"), 1)
        self.assertEqual(
            bus.statuses(task.id),
            ["preparing", "waiting", "firing", "success"],
            "定时模式的状态轨迹必须仍是 准备→等待→开抢→成功",
        )
        self.assertLess(elapsed, 1.0, "假时钟下端到端必须秒内结束（实际 %.2fs）" % elapsed)


class MonitorModeClockTest(unittest.TestCase):
    def test_monitor_polling_interval_goes_through_injected_clock(self):
        clock = FakeClock()
        sku = {"id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 0}
        client = FakeClient(sku=sku, stock_script=[(0, sku), (0, sku), (0, sku), (5, sku)])
        bus = RecordingBus()
        engine = Engine(client, bus, clock=clock)

        started = time.time()
        task = engine.start(base_cfg(mode="monitor", monitor_ms=800))
        wait_task(bus, task)
        elapsed = time.time() - started

        self.assertEqual(task.status, "success")
        self.assertEqual(bus.statuses(task.id), ["preparing", "monitoring", "firing", "success"])
        self.assertGreaterEqual(client.count("stock_of"), 4, "库存为 0 时应继续轮询")
        sleeps = clock.recorded()
        self.assertTrue(sleeps, "轮询间隔必须走注入时钟，记录=%r" % (sleeps,))
        self.assertTrue(
            all(0.8 * (1 - 0.3) <= s <= 0.8 * (1 + 0.3) for s in sleeps),
            "轮询间隔必须带 ±30%% 抖动且走注入时钟，记录=%r" % (sleeps,),
        )
        self.assertLess(elapsed, 1.0, "假时钟下蹲票轮询不得真实阻塞（实际 %.2fs）" % elapsed)


class FireRetryClockTest(unittest.TestCase):
    def test_order_retry_interval_goes_through_injected_clock(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "接口繁忙，请稍后再试")])
        engine = Engine(client, bus, clock=clock)

        started = time.time()
        task = engine.start(base_cfg(mode="now", fire_seconds=1, retry_ms=50))
        wait_task(bus, task)
        elapsed = time.time() - started

        self.assertEqual(task.status, "failed", "一直未成单的任务最终落 failed")
        self.assertGreaterEqual(client.count("submit_order"), 2, "失败后必须继续重试")
        sleeps = clock.recorded()
        self.assertTrue(sleeps, "重试间隔必须走注入时钟，记录=%r" % (sleeps,))
        self.assertTrue(
            all(0.05 <= s <= 0.05 * (1 + 0.3) for s in sleeps),
            "重试间隔必须带 ±30%% 抖动、不低于 50ms 下限且走注入时钟，记录=%r" % (sleeps,),
        )
        self.assertLess(elapsed, 1.0, "假时钟下重试退避不得真实阻塞（实际 %.2fs）" % elapsed)


class TaskIdTest(unittest.TestCase):
    def test_task_id_comes_from_injected_factory(self):
        clock = FakeClock()
        bus = RecordingBus()
        engine = Engine(FakeClient(), bus, clock=clock, id_factory=lambda: "TASKFIXED001")

        task = engine.start(base_cfg(mode="now"))
        wait_task(bus, task)

        self.assertEqual(task.id, "TASKFIXED001")
        self.assertEqual([t["id"] for t in engine.snapshot()], ["TASKFIXED001"])

    def test_default_ids_stay_uuid4_hex_prefix(self):
        bus = RecordingBus()
        engine = Engine(FakeClient(), bus)
        before = int(time.time() * 1000)
        first = engine.start(base_cfg(mode="now"))
        wait_task(bus, first)
        second = engine.start(base_cfg(mode="now"))
        wait_task(bus, second, )
        after = int(time.time() * 1000)

        self.assertRegex(first.id, r"^[0-9a-f]{12}$", "默认任务 ID 仍是 uuid4 前 12 位")
        self.assertNotEqual(first.id, second.id, "两个任务不得共用同一个 ID")
        self.assertGreaterEqual(first.created_at, before - 1000)
        self.assertLessEqual(first.created_at, after + 1000)
