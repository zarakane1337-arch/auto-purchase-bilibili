"""SPEC-008：offset 新鲜时启动只做 1 轮轻校准，不新鲜仍跑 6 轮。"""

from __future__ import annotations

import unittest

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


class AgedTimeSync(FakeTimeSync):
    """带 age() 的假对时，用来区分「新鲜复用」与「强制 6 轮」。"""

    def __init__(self, age_s: float) -> None:
        super().__init__()
        self.age_s = float(age_s)
        self.rounds: list = []

    def age(self) -> float:
        return self.age_s

    def sync(self, rounds: int = 6) -> float:
        self.rounds.append(rounds)
        return super().sync(rounds)


class StartupSyncReuseTest(unittest.TestCase):
    def make_engine(self, ts) -> tuple:
        clock = FakeClock()
        client = FakeClient(clock=clock)
        client.ts = ts
        bus = RecordingBus()
        return client, bus, Engine(client, bus, clock=clock)

    def test_fresh_offset_only_does_one_round(self):
        client, bus, engine = self.make_engine(AgedTimeSync(30.0))

        task = engine.start(base_cfg(mode="now"))
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(client.ts.rounds, [1], "60s 内的 offset 应复用，只做 1 轮校准")

    def test_stale_offset_still_does_six_rounds(self):
        client, bus, engine = self.make_engine(AgedTimeSync(600.0))

        task = engine.start(base_cfg(mode="now"))
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertEqual(client.ts.rounds, [6], "超过 60s 的 offset 必须重新跑满 6 轮")


if __name__ == "__main__":
    unittest.main()
