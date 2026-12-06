"""SPEC-003：并行预热、开抢前截止、now 模式不阻塞首单。"""

from __future__ import annotations

import threading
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
        "retry_ms": 50,
        "fire_seconds": 2,
    }
    cfg.update(overrides)
    return cfg


class PrewarmDeadlineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.client = FakeClient(clock=self.clock)
        self.bus = RecordingBus()
        self.engine = Engine(self.client, self.bus, clock=self.clock)

    def first_submit_at(self) -> float:
        calls = self.client.calls_to("submit_order")
        self.assertTrue(calls, "任务必须真的发出 submit_order")
        return calls[0].at

    def messages(self) -> list:
        return self.bus.messages()

    def test_slow_prewarm_still_fires_on_time_and_logs_incomplete(self):
        target_local = self.clock.now() + 2.0

        def slow_prewarm(count, path, deadline, max_parallel):
            # 模拟每条连接 5s、目标只剩 2s：到截止点仍未完成任何一条。
            cutoff = deadline if deadline is not None else self.clock.now() + 5.0
            remain = cutoff - self.clock.now()
            if remain > 0:
                self.clock.advance(remain)
            return 0

        self.client.show.prewarm_hook = slow_prewarm

        task = self.engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            lead_ms=1500,
            concurrency=1,
        ))
        wait_task(self.bus, task)

        self.assertEqual(task.status, "success")
        self.assertAlmostEqual(
            self.first_submit_at(), target_local, delta=0.1,
            msg="慢预热不得把开抢拖过目标时刻",
        )
        self.assertTrue(
            any("未完成" in m or "跳过" in m for m in self.messages()),
            "日志必须明确记录预热未完成/跳过：%r" % self.messages(),
        )

    def test_now_mode_submits_before_prewarm_finishes(self):
        gate = threading.Event()
        self.client.show.prewarm_gate = gate
        try:
            task = self.engine.start(base_cfg(mode="now", concurrency=1))
            self.assertTrue(
                self.client.show.prewarm_started.wait(2.0),
                "后台预热线程没有启动",
            )
            wait_task(self.bus, task)

            self.assertEqual(task.status, "success")
            self.assertGreaterEqual(self.client.count("submit_order"), 1)
            self.assertFalse(gate.is_set(), "预热完成事件不应已经发生")
        finally:
            gate.set()

    def test_lead_ms_zero_skips_prewarm(self):
        target_local = self.clock.now() + 1.0
        task = self.engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            lead_ms=0,
        ))
        wait_task(self.bus, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(self.client.count("show.prewarm"), 0)
        self.assertTrue(any("lead_ms=0" in m for m in self.messages()))

    def test_prewarm_count_and_deadline_match_fire_window(self):
        target_local = self.clock.now() + 2.0
        task = self.engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            lead_ms=1500,
            concurrency=3,
        ))
        wait_task(self.bus, task)

        calls = self.client.calls_to("show.prewarm")
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call.args[0], 9, "count 必须是 concurrency * 3")
        self.assertEqual(call.kwargs["max_parallel"], 9)
        self.assertEqual(call.kwargs["path"], "/", "不能再用整页详情 HTML 预热")
        self.assertAlmostEqual(
            call.kwargs["deadline"], target_local - 0.1, delta=0.01,
            msg="预热必须在开抢前 100ms 截止",
        )

    def test_prewarm_exception_only_warns(self):
        def explode(count, path, deadline, max_parallel):
            raise RuntimeError("预热哨兵失败")

        self.client.show.prewarm_hook = explode
        target_local = self.clock.now() + 1.0
        task = self.engine.start(base_cfg(
            mode="timed",
            target_server_ms=round(target_local * 1000),
            lead_ms=1500,
        ))
        wait_task(self.bus, task)

        self.assertEqual(task.status, "success")
        self.assertTrue(any("预热失败" in m for m in self.messages()))


if __name__ == "__main__":
    unittest.main()
