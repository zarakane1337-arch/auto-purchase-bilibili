"""SPEC-002：开抢目标统一为服务器 epoch 的回归用例。

覆盖三件事：
1. 手动输入（本机时间 + offset）在 ±2s 偏移下仍落在目标本机时刻；
2. 自动填入的 saleStart 是服务器 epoch，不能再被 offset 二次转换；
3. 新字段 target_server_ms 优先、旧 target_ms 兼容，60s 过去时间校验用服务器时基。
"""

from __future__ import annotations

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


class ServerEpochTargetTest(unittest.TestCase):
    """target_server_ms 是唯一入口：手动输入加 offset，saleStart 不再二次加。"""

    def make_engine(self, offset: float):
        clock = FakeClock()
        # FakeClient 记录调用时用同一个假时钟，才能断言「第一次 submit 发生在何时」。
        client = FakeClient(offset=offset, clock=clock)
        bus = RecordingBus()
        return clock, client, bus, Engine(client, bus, clock=clock)

    def start_timed(self, engine, bus, target_server_ms: int, **overrides):
        cfg = base_cfg(mode="timed", target_server_ms=target_server_ms, lead_ms=1500)
        cfg.update(overrides)
        task = engine.start(cfg)
        wait_task(bus, task)
        return task

    def first_submit_at(self, client) -> float:
        calls = client.calls_to("submit_order")
        self.assertTrue(calls, "任务必须真的发出 submit_order")
        return calls[0].at

    def check_manual_local_target(self, offset: float) -> None:
        clock, client, bus, engine = self.make_engine(offset)
        local_target = clock.now() + 10
        # 前端手动输入：本机 epoch + offset = 服务器 epoch。
        target_server_ms = round((local_target + offset) * 1000)

        task = self.start_timed(engine, bus, target_server_ms)

        self.assertEqual(task.status, "success")
        submitted = self.first_submit_at(client)
        self.assertAlmostEqual(
            submitted, local_target, delta=0.1,
            msg="offset=%+.0fs 时第一次 submit 应落在手动输入的本机时刻 ±100ms" % offset,
        )

    def test_manual_local_time_with_positive_offset(self):
        self.check_manual_local_target(+2.0)

    def test_manual_local_time_with_negative_offset(self):
        self.check_manual_local_target(-2.0)

    def test_autofilled_sale_start_is_not_offset_twice(self):
        for offset in (+2.0, -2.0):
            with self.subTest(offset=offset):
                clock, client, bus, engine = self.make_engine(offset)
                sale_start_server = clock.now() + 10
                # 自动填入：saleStart 本身已经是服务器 epoch，前端原样提交。
                task = self.start_timed(engine, bus, round(sale_start_server * 1000))

                self.assertEqual(task.status, "success")
                submitted_local = self.first_submit_at(client)
                # 本机时刻 + offset 应回到 saleStart：既没有提前也没有延后一个 offset。
                self.assertAlmostEqual(
                    submitted_local + offset, sale_start_server, delta=0.1,
                    msg="自动填入的 saleStart 不得被 offset 二次转换",
                )

    def test_target_server_ms_wins_when_both_fields_are_present(self):
        offset = +2.0
        clock, client, bus, engine = self.make_engine(offset)
        local_target = clock.now() + 10
        cfg = base_cfg(
            mode="timed",
            lead_ms=1500,
            target_server_ms=round((local_target + offset) * 1000),
            target_ms=round((local_target + 3 + offset) * 1000),
        )

        task = engine.start(cfg)
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertAlmostEqual(
            self.first_submit_at(client), local_target, delta=0.1,
            msg="target_server_ms 与 target_ms 同时存在时必须前者优先",
        )
        self.assertEqual(task.fire_at, int(cfg["target_server_ms"]))

    def test_legacy_target_ms_is_still_interpreted_as_server_epoch(self):
        offset = +2.0
        clock, client, bus, engine = self.make_engine(offset)
        local_target = clock.now() + 10
        # 旧客户端只发 target_ms，语义按服务器 epoch；换算后仍应落在 local_target。
        legacy_server_ms = round((local_target + offset) * 1000)

        task = engine.start(base_cfg(
            mode="timed", lead_ms=1500, target_ms=legacy_server_ms,
        ))
        wait_task(bus, task)

        self.assertEqual(task.status, "success")
        self.assertAlmostEqual(self.first_submit_at(client), local_target, delta=0.1)
        self.assertEqual(task.fire_at, legacy_server_ms, "旧字段也要归一化进 fire_at")

    def test_target_more_than_60s_in_the_past_is_rejected(self):
        clock, _client, _bus, engine = self.make_engine(+2.0)
        server_now_ms = round((clock.now() + 2.0) * 1000)

        with self.assertRaisesRegex(ValueError, "开抢时间已经过去了"):
            engine.start(base_cfg(
                mode="timed",
                target_server_ms=server_now_ms - 61_000,
            ))

    def test_target_within_60s_in_the_past_fires_immediately(self):
        clock, client, bus, engine = self.make_engine(+2.0)
        started_local = clock.now()
        server_now_ms = round((started_local + 2.0) * 1000)

        task = self.start_timed(
            engine, bus, server_now_ms - 30_000, fire_seconds=2,
        )

        self.assertEqual(task.status, "success")
        self.assertLess(
            self.first_submit_at(client), started_local + 1.0,
            "服务器时间过去 30s 仍应允许并立即开抢",
        )


if __name__ == "__main__":
    unittest.main()
