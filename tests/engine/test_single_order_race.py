"""单订单模式的并发竞态：成单判定与 winner 置位必须在同一把下单锁内完成。

历史缺陷：core/engine.py 的 winner.set() 原先落在 order_lock.release() 之后。
于是存在一个窗口 —— 前一个 worker 已经拿到订单、但还没置位 winner，后一个 worker
拿到锁时看到 winner 未置位，就再发一次下单；限购>1 时会下出两张票、扣两次款。

本用例把「读成单结果」这一步故意放慢（SlowSuccess 第一次读 order_id 时睡一下），
把那个窗口放大到必现：修复前 submit_order 会被调用 2 次，修复后只会有 1 次。
"""

from __future__ import annotations

import threading
import time
import unittest

from core.bili import OrderSuccess
from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus


class SlowSuccess(OrderSuccess):
    """第一次读 order_id 时睡一下，模拟「成单结果已到手、状态还没落定」的那段处理时间。"""

    def __init__(self, order_id, pay_url: str = "", pay_money: int = 0):
        self._slept = False
        super().__init__(order_id, pay_url, pay_money)

    @property
    def order_id(self):
        if not self._slept:
            self._slept = True
            time.sleep(0.15)
        return self.__dict__["_order_id"]

    @order_id.setter
    def order_id(self, value):
        self.__dict__["_order_id"] = value


def wait_done(engine, task, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if task.status in ("success", "failed", "stopped"):
            return task
        time.sleep(0.01)
    raise AssertionError("任务未在 %.1fs 内结束，当前状态 %s" % (timeout, task.status))


class SingleOrderRaceTest(unittest.TestCase):
    def test_winner_is_set_inside_the_submit_lock(self):
        client = FakeClient(
            logged_in=True,
            submit_script=[lambda c: SlowSuccess(
                "ORDER-RACE",
                "https://show.bilibili.com/platform/orderDetail.html?orderId=ORDER-RACE",
                48000,
            )],
        )
        bus = RecordingBus()
        engine = Engine(client, bus)
        task = engine.start({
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
            "fire_seconds": 3,
            "concurrency": 2,
            "single_order": True,
        })
        wait_done(engine, task)
        self.assertEqual(task.status, "success", "并发下单成功后任务应落 success")
        self.assertEqual(task.order_id, "ORDER-RACE")
        self.assertEqual(
            client.count("submit_order"), 1,
            "单订单模式下一旦成单，第二个 worker 不得再发一次下单（否则会下出两张票）",
        )


if __name__ == "__main__":
    unittest.main()
