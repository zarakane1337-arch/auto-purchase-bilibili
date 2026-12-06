"""SPEC-001：停止后不再发起新下单，且停止能打断粗睡/退避。

关键用例不靠“睡一会儿再断言”放大窗口：
- 排队 worker 用一把可观测的 order_lock 确认它确实卡在锁上；
- 停止打断真实等待用 SystemClock + Event 验证；
- 时间相关用例用 FakeClock 推进虚拟时间。
"""

from __future__ import annotations

import threading
import time
import unittest

from core.bili import OrderFailure, OrderSuccess
from core.engine import Engine, SystemClock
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
        "fire_seconds": 5,
        "concurrency": 2,
        "single_order": True,
    }
    cfg.update(overrides)
    return cfg


def wait_for(predicate, timeout: float = 5.0, what: str = "条件") -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("%s 未在 %.1fs 内满足" % (what, timeout))


class _OrderLock:
    """只替换 _fire 里第二把 Lock（order_lock），用来确认 worker 卡在锁上。"""

    def __init__(self) -> None:
        real_lock = threading.Lock
        self._lock = real_lock()
        self._guard = real_lock()
        self.calls = 0
        self.second_waiter = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1):
        with self._guard:
            self.calls += 1
            if self.calls >= 2:
                self.second_waiter.set()
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()


class StopBeforeSubmitTest(unittest.TestCase):
    def test_stop_prevents_a_worker_already_waiting_on_order_lock(self):
        gate = threading.Event()
        client = FakeClient(
            order_gate=gate,
            submit_script=[OrderFailure("retry", -1, "接口繁忙")],
        )
        bus = RecordingBus()
        order_lock = _OrderLock()
        engine = Engine(client, bus, order_lock_factory=lambda: order_lock)

        task = engine.start(base_cfg(concurrency=2, fire_seconds=5))
        wait_for(lambda: client.count("submit_order") >= 1, 5, "第一次 submit_order")
        self.assertTrue(order_lock.second_waiter.wait(5), "第二个 worker 没有卡在 order_lock 上")

        self.assertTrue(engine.stop(task.id))
        gate.set()
        wait_task(bus, task)

        self.assertEqual(task.status, "stopped")
        self.assertEqual(client.count("submit_order"), 1, "停止后排队 worker 不得再提交")

    def test_inflight_success_after_stop_still_wins(self):
        gate = threading.Event()
        client = FakeClient(
            order_gate=gate,
            submit_script=[OrderSuccess(
                "ORDER-STOP",
                "https://show.bilibili.com/platform/orderDetail.html?orderId=ORDER-STOP",
                48000,
            )],
        )
        bus = RecordingBus()
        engine = Engine(client, bus)

        task = engine.start(base_cfg(concurrency=1, fire_seconds=5))
        wait_for(lambda: client.count("submit_order") >= 1, 5, "在途 submit_order")

        self.assertTrue(engine.stop(task.id))
        gate.set()
        wait_task(bus, task)

        self.assertEqual(task.status, "success", "在途成功不得被 stopped 覆盖")
        self.assertEqual(task.order_id, "ORDER-STOP")
        self.assertTrue(task.pay_url.endswith("ORDER-STOP"))
        self.assertEqual(client.count("submit_order"), 1)

    def test_worker_waiting_past_deadline_does_not_submit(self):
        gate = threading.Event()
        clock = FakeClock()
        client = FakeClient(
            order_gate=gate,
            submit_script=[OrderFailure("retry", -1, "接口繁忙")],
        )
        bus = RecordingBus()
        order_lock = _OrderLock()
        engine = Engine(client, bus, clock=clock, order_lock_factory=lambda: order_lock)

        task = engine.start(base_cfg(concurrency=2, fire_seconds=1))
        wait_for(lambda: client.count("submit_order") >= 1, 5, "第一次 submit_order")
        self.assertTrue(order_lock.second_waiter.wait(5), "第二个 worker 没有卡在 order_lock 上")

        clock.advance(2.0)  # 跨过 fire_seconds=1 的 deadline
        gate.set()
        wait_task(bus, task)

        self.assertEqual(task.status, "failed")
        self.assertEqual(client.count("submit_order"), 1, "跨过 deadline 的排队 worker 不得提交")


class StopInterruptsWaitTest(unittest.TestCase):
    def test_system_clock_sleep_returns_when_stop_is_set(self):
        stop = threading.Event()
        clock = SystemClock()
        done = threading.Event()

        thread = threading.Thread(
            target=lambda: (clock.sleep(10.0, stop), done.set()),
            daemon=True,
        )
        thread.start()
        time.sleep(0.05)
        started = time.monotonic()
        stop.set()
        self.assertTrue(done.wait(0.2), "停止没有打断 10s 的真实 sleep")
        self.assertLess(time.monotonic() - started, 0.2)

    def test_stop_interrupts_coarse_timed_wait(self):
        client = FakeClient()
        bus = RecordingBus()
        engine = Engine(client, bus)
        target_ms = int((time.time() + 60) * 1000)

        task = engine.start(base_cfg(
            mode="timed",
            target_ms=target_ms,
            lead_ms=1500,
        ))
        wait_for(lambda: task.status == "waiting", 5, "进入等待")
        started = time.monotonic()
        self.assertTrue(engine.stop(task.id))
        wait_task(bus, task)

        self.assertEqual(task.status, "stopped")
        self.assertLess(
            time.monotonic() - started,
            0.5,
            "停止应打断 8s 粗睡；200ms 目标，测试留调度余量",
        )

    def test_stop_interrupts_risk_backoff(self):
        client = FakeClient(
            submit_script=[OrderFailure("risk", -412, "请求过于频繁")],
        )
        bus = RecordingBus()
        engine = Engine(client, bus)

        task = engine.start(base_cfg(
            mode="now",
            concurrency=1,
            fire_seconds=10,
            retry_ms=50,
        ))
        wait_for(lambda: task.last_error, 5, "第一次失败进入风控退避")
        started = time.monotonic()
        self.assertTrue(engine.stop(task.id))
        wait_task(bus, task)

        self.assertEqual(task.status, "stopped")
        self.assertLess(
            time.monotonic() - started,
            0.5,
            "停止应打断风控退避；200ms 目标，测试留调度余量",
        )


if __name__ == "__main__":
    unittest.main()
