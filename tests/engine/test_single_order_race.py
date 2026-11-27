"""单订单模式的并发竞态：成单判定与 winner 置位必须在同一把下单锁内完成。

历史缺陷：core/engine.py 的 winner.set() 原先落在 order_lock.release() 之后。
于是存在一个窗口 —— 前一个 worker 已经拿到订单、但还没置位 winner，后一个 worker
拿到锁时看到 winner 未置位，就再发一次下单；限购>1 时会下出两张票、扣两次款。

这里不用「故意睡一会儿」来放大窗口（那会在慢机器上变成假绿）：第一个 worker 在
submit_order 里挂住，把下单锁一直握着，直到用例断言完「此刻没有第二次下单」才放行。
窗口是被真的撑开的，不是被时序撞出来的。
"""

from __future__ import annotations

import threading
import unittest

from core.bili import OrderSuccess
from core.engine import Engine
from tests.support.fake_client import FakeClient, RecordingBus
from tests.support.waiting import wait_task


class SingleOrderRaceTest(unittest.TestCase):
    def test_winner_is_set_inside_the_submit_lock(self):
        inside = threading.Event()   # 第一个 worker 已进入 submit_order
        release = threading.Event()  # 用例放行

        def held_submit(_client):
            inside.set()
            release.wait(10)
            return OrderSuccess(
                "ORDER-RACE",
                "https://show.bilibili.com/platform/orderDetail.html?orderId=ORDER-RACE",
                48000,
            )

        client = FakeClient(submit_script=[held_submit])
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

        self.assertTrue(inside.wait(10), "第一个 worker 没进到 submit_order")
        try:
            # 锁被握着, 第二个 worker 只能等在锁外 —— 此刻绝不能有第二次下单
            self.assertEqual(client.count("submit_order"), 1,
                             "下单锁没挡住第二个 worker：它在前一单未落定时又下了一单")
        finally:
            release.set()

        wait_task(bus, task)
        self.assertEqual(task.status, "success", "并发下单成功后任务应落 success")
        self.assertEqual(task.order_id, "ORDER-RACE")
        self.assertEqual(client.count("submit_order"), 1,
                         "单订单模式下一旦成单, 第二个 worker 不得再发一次下单")


if __name__ == "__main__":
    unittest.main()
