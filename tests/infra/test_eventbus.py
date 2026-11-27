"""事件总线(EventBus)的契约：投递、退订、慢订阅者不阻塞发布者、历史重放。

总线是 SSE 的唯一上游。它一旦在某个慢订阅者上阻塞，抢票线程的下一次日志
就会跟着卡住，所以「慢订阅者不阻塞发布者」是硬契约，不是性能优化。
"""

from __future__ import annotations

import queue
import time
import unittest

from core.util import EventBus


class DeliveryTest(unittest.TestCase):
    def test_every_subscriber_receives_every_event_in_order(self):
        bus = EventBus()
        first, second = bus.subscribe(), bus.subscribe()
        self.addCleanup(bus.unsubscribe, first)
        self.addCleanup(bus.unsubscribe, second)

        bus.publish({"type": "log", "msg": "1"})
        bus.publish({"type": "log", "msg": "2"})

        for sub in (first, second):
            self.assertEqual([sub.get_nowait()["msg"] for _ in range(2)], ["1", "2"])

    def test_published_event_is_copied_and_stamped(self):
        bus = EventBus()
        sub = bus.subscribe()
        self.addCleanup(bus.unsubscribe, sub)

        payload = {"type": "log", "msg": "x"}
        bus.publish(payload)
        event = sub.get_nowait()

        self.assertIn("ts", event)
        self.assertNotIn("ts", payload, "发布者传进来的 dict 不该被改写")

    def test_unsubscribed_queue_stops_receiving(self):
        bus = EventBus()
        sub = bus.subscribe()
        bus.unsubscribe(sub)
        bus.unsubscribe(sub)  # 重复退订无害

        bus.publish({"type": "log"})
        self.assertTrue(sub.empty())


class SlowSubscriberTest(unittest.TestCase):
    def test_full_queue_never_blocks_the_publisher(self):
        bus = EventBus()
        slow, fast = bus.subscribe(), bus.subscribe()
        self.addCleanup(bus.unsubscribe, slow)
        self.addCleanup(bus.unsubscribe, fast)

        while True:  # 直接灌满慢订阅者的队列，不靠 sleep 制造时序
            try:
                slow.put_nowait({"type": "x"})
            except queue.Full:
                break

        started = time.monotonic()
        for i in range(50):
            bus.publish({"type": "log", "msg": str(i)})
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.5, "慢订阅者把 publish 拖住了")
        self.assertEqual(fast.qsize(), 50, "慢订阅者不该害得快订阅者丢事件")
        self.assertTrue(slow.full(), "队列满了就该丢，不该阻塞")


class HistoryTest(unittest.TestCase):
    def test_recent_returns_the_newest_slice_within_the_cap(self):
        bus = EventBus(history=3)
        for i in range(5):
            bus.publish({"type": "log", "msg": str(i)})

        self.assertEqual([e["msg"] for e in bus.recent(2)], ["3", "4"])
        self.assertEqual([e["msg"] for e in bus.recent(99)], ["2", "3", "4"])


if __name__ == "__main__":
    unittest.main()
