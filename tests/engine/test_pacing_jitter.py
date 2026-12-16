"""SPEC-014：请求节奏抖动与风控退避保持。

断言对象是「引擎要求注入时钟睡了多久」：普通重试 / 蹲票轮询必须带 ±30% 抖动，
风控指数退避保持确定（1/2/4/8/10），jitter=0 时回到精确间隔。
"""

from __future__ import annotations

import random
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
        "fire_seconds": 1,
    }
    cfg.update(overrides)
    return cfg


class _LowestRng:
    """总返回抖动区间下界的随机源，用来钉住最终等待下限。"""

    def uniform(self, low, high):
        return low


class RetryJitterTest(unittest.TestCase):
    def test_retry_interval_is_jittered_within_ratio(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "接口繁忙，请稍后再试")])
        engine = Engine(client, bus, clock=clock, rng=random.Random(2024))
        task = engine.start(base_cfg(fire_seconds=1, retry_ms=50, concurrency=1, jitter=0.3))
        wait_task(bus, task)

        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 2, "失败后必须继续重试")
        for s in sleeps:
            self.assertGreaterEqual(s, 0.05 - 1e-9, "抖动后不得低于 50ms 下限，记录=%r" % (sleeps,))
            self.assertLessEqual(s, 0.05 * 1.3 + 1e-9, "记录=%r" % (sleeps,))
        self.assertGreater(
            len({round(s, 6) for s in sleeps}), 1, "重试间隔应有抖动而非恒等，记录=%r" % (sleeps,)
        )

    def test_jitter_never_takes_retry_below_floor(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "稍后再试")])
        engine = Engine(client, bus, clock=clock, rng=_LowestRng())
        task = engine.start(base_cfg(fire_seconds=1, retry_ms=50, concurrency=1, jitter=0.9))
        wait_task(bus, task)

        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 2)
        for s in sleeps:
            self.assertEqual(s, 0.05, "最坏抖动也必须钳回 50ms，记录=%r" % (sleeps,))


class DefaultRetryTest(unittest.TestCase):
    def test_default_retry_is_250ms_and_jittered(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "稍后再试")])
        engine = Engine(client, bus, clock=clock, rng=random.Random(2024))
        cfg = base_cfg(fire_seconds=1, concurrency=1)
        cfg.pop("retry_ms")
        task = engine.start(cfg)
        wait_task(bus, task)

        self.assertEqual(task.cfg["retry_ms"], 250)
        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 2)
        for s in sleeps:
            self.assertGreaterEqual(s, 0.25 * 0.7 - 1e-9, "记录=%r" % (sleeps,))
            self.assertLessEqual(s, 0.25 * 1.3 + 1e-9, "记录=%r" % (sleeps,))


class MonitorJitterTest(unittest.TestCase):
    def test_monitor_poll_interval_is_jittered_within_ratio(self):
        clock = FakeClock()
        sku = {"id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 0}
        client = FakeClient(sku=sku, stock_script=[(0, sku)] * 6 + [(5, sku)])
        bus = RecordingBus()
        engine = Engine(client, bus, clock=clock, rng=random.Random(2024))
        task = engine.start(base_cfg(mode="monitor", monitor_ms=800, jitter=0.3, max_seconds=60))
        wait_task(bus, task)

        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 2)
        for s in sleeps:
            self.assertGreaterEqual(s, 0.8 * 0.7 - 1e-9, "记录=%r" % (sleeps,))
            self.assertLessEqual(s, 0.8 * 1.3 + 1e-9, "记录=%r" % (sleeps,))
        self.assertGreater(len({round(s, 6) for s in sleeps}), 1)


class BackoffNotJitteredTest(unittest.TestCase):
    def test_risk_backoff_stays_deterministic(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("risk", -412, "请求过于频繁")])
        engine = Engine(client, bus, clock=clock, rng=random.Random(2024))
        task = engine.start(base_cfg(fire_seconds=120, retry_ms=50, concurrency=1, jitter=0.3))
        wait_task(bus, task)

        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 5)
        self.assertEqual(
            sleeps[:5], [1.0, 2.0, 4.0, 8.0, 10.0],
            "风控退避不得抖动，保持 1/2/4/8/10，记录=%r" % (sleeps[:8],),
        )


class PrewarmAndFireJitterTest(unittest.TestCase):
    def _run(self, rng, jitter=0.3):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(clock=clock)
        engine = Engine(client, bus, clock=clock, rng=rng)
        target_local = clock.now() + 5.0
        task = engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            lead_ms=1500,
            fire_seconds=1,
            concurrency=1,
            jitter=jitter,
        ))
        wait_task(bus, task)
        self.assertEqual(task.status, "success")
        return target_local, client

    def test_prewarm_start_and_fire_moment_are_both_jittered(self):
        target_local, client = self._run(_LowestRng())

        prewarm = client.calls_to("show.prewarm")
        self.assertEqual(len(prewarm), 1)
        self.assertAlmostEqual(
            prewarm[0].at, target_local - 1.5 * 0.7, delta=0.01,
            msg="预热起点应带 ±30%% 抖动，实际=%r" % (prewarm[0].at,),
        )
        submit = client.calls_to("submit_order")
        self.assertTrue(submit)
        self.assertAlmostEqual(
            submit[0].at, target_local - 0.05 * 0.3, delta=0.01,
            msg="开抢瞬间应带极小抖动且仍落在 ±100ms 精度内，实际=%r" % (submit[0].at,),
        )

    def test_zero_jitter_keeps_prewarm_and_fire_exact(self):
        target_local, client = self._run(_LowestRng(), jitter=0)

        self.assertAlmostEqual(
            client.calls_to("show.prewarm")[0].at, target_local - 1.5, delta=0.01,
        )
        self.assertAlmostEqual(
            client.calls_to("submit_order")[0].at, target_local, delta=0.01,
        )

    def test_two_seeded_runs_have_different_prewarm_and_fire_moments(self):
        a_target, a_client = self._run(random.Random(11))
        b_target, b_client = self._run(random.Random(29))
        a_prewarm = a_client.calls_to("show.prewarm")[0].at - a_target
        b_prewarm = b_client.calls_to("show.prewarm")[0].at - b_target
        a_fire = a_client.calls_to("submit_order")[0].at - a_target
        b_fire = b_client.calls_to("submit_order")[0].at - b_target

        self.assertNotEqual(round(a_prewarm, 6), round(b_prewarm, 6))
        self.assertNotEqual(round(a_fire, 6), round(b_fire, 6))
        self.assertLessEqual(abs(a_fire), 0.015 + 1e-9)
        self.assertLessEqual(abs(b_fire), 0.015 + 1e-9)


class JitterDisabledTest(unittest.TestCase):
    def test_zero_jitter_yields_exact_interval(self):
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "稍后再试")])
        engine = Engine(client, bus, clock=clock)
        task = engine.start(base_cfg(fire_seconds=1, retry_ms=50, concurrency=1, jitter=0.0))
        wait_task(bus, task)

        sleeps = clock.recorded()
        self.assertGreaterEqual(len(sleeps), 2)
        for s in sleeps:
            self.assertAlmostEqual(s, 0.05, places=9, msg="jitter=0 时必须精确 0.05s，记录=%r" % (sleeps,))


class TwoRunsDifferTest(unittest.TestCase):
    @staticmethod
    def _sleeps(seed: int) -> list:
        clock = FakeClock()
        bus = RecordingBus()
        client = FakeClient(submit_script=[OrderFailure("retry", -1, "稍后再试")])
        engine = Engine(client, bus, clock=clock, rng=random.Random(seed))
        task = engine.start(base_cfg(fire_seconds=1, retry_ms=50, concurrency=1, jitter=0.3))
        wait_task(bus, task)
        return [round(s, 6) for s in clock.recorded()]

    def test_two_runs_produce_different_sequences(self):
        self.assertNotEqual(self._sleeps(1), self._sleeps(2), "不同随机种子的时间序列应不同")


if __name__ == "__main__":
    unittest.main()
