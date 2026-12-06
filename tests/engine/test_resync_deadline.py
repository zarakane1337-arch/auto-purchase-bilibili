"""SPEC-008 / AC-6：等待期间 offset 变化后，开抢 deadline 必须按新 offset 重算。"""

from __future__ import annotations

import unittest

from core.engine import Engine
from tests.support.fake_client import FakeClient, FakeTimeSync, RecordingBus
from tests.support.fake_clock import FakeClock
from tests.support.waiting import wait_task


def base_cfg(**overrides) -> dict:
    cfg = {
        "mode": "timed",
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


class DriftingTimeSync(FakeTimeSync):
    """第一次 sync 后 offset 保持 0；之后的补对时改成 +10s。"""

    def __init__(self, drift: float = 10.0) -> None:
        super().__init__(offset=0.0)
        self.drift = float(drift)
        self.rounds: list = []
        self.calls = 0

    def age(self) -> float:
        return 1e9

    def sync(self, rounds: int = 6) -> float:
        self.rounds.append(rounds)
        self.calls += 1
        if self.calls >= 2:
            self.offset = self.drift
        return self.offset


class StableTimeSync(FakeTimeSync):
    def __init__(self) -> None:
        super().__init__(offset=0.0)
        self.rounds: list = []

    def age(self) -> float:
        return 1e9

    def sync(self, rounds: int = 6) -> float:
        self.rounds.append(rounds)
        return super().sync(rounds)


class ResyncDeadlineTest(unittest.TestCase):
    def run_task(self, ts):
        clock = FakeClock()
        client = FakeClient(clock=clock)
        client.ts = ts
        bus = RecordingBus()
        engine = Engine(client, bus, clock=clock)

        started = clock.now()
        target_server_ms = round((started + 60) * 1000)
        task = engine.start(base_cfg(mode="timed", target_server_ms=target_server_ms))
        wait_task(bus, task)
        return started, clock, client, task

    def test_offset_change_during_wait_moves_fire_deadline(self):
        started, _clock, client, task = self.run_task(DriftingTimeSync(drift=10.0))

        self.assertEqual(task.status, "success")
        self.assertIn(3, client.ts.rounds[1:], "等待期间必须发生一次 3 轮补对时")
        first_at = client.calls_to("submit_order")[0].at
        # offset 从 0 变成 +10s：同一服务器 epoch 换算到本机提前 10s。
        self.assertAlmostEqual(first_at, started + 50, delta=0.1)

    def test_stable_offset_keeps_original_fire_time(self):
        started, _clock, client, task = self.run_task(StableTimeSync())

        self.assertEqual(task.status, "success")
        first_at = client.calls_to("submit_order")[0].at
        self.assertAlmostEqual(first_at, started + 60, delta=0.1)


if __name__ == "__main__":
    unittest.main()
