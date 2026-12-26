"""SPEC-021：停止收尾、资源诊断和连续启停。"""

from __future__ import annotations

import threading
import time
import unittest

from core.engine import Engine
from tests.engine.test_stop_semantics import base_cfg, wait_for
from tests.support.fake_client import FakeClient, RecordingBus


class _CancellableShow:
    def __init__(self):
        self.started = threading.Event()
        self.closed = threading.Event()

    def prewarm(self, count=1, path="/", deadline=None, max_parallel=None,
                cancel_event=None):
        self.started.set()
        while not (cancel_event and cancel_event.is_set()):
            time.sleep(0.01)
        self.closed.set()
        return 0


class BoundedShutdownTest(unittest.TestCase):
    def test_stop_interrupts_owned_prewarm_and_reports_clean_shutdown(self):
        client = FakeClient()
        client.show = _CancellableShow()
        bus = RecordingBus()
        engine = Engine(client, bus)
        task = engine.start(base_cfg(mode="now", concurrency=1))
        self.assertTrue(client.show.started.wait(2))
        started = time.monotonic()
        self.assertTrue(engine.stop(task.id))
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 30)
        self.assertTrue(task.cleanup_done)
        self.assertEqual(task.residual_resources, [])
        self.assertEqual(task.status, "stopped")

    def test_repeated_start_stop_does_not_leave_active_task_threads(self):
        engine = Engine(FakeClient(), RecordingBus())
        tasks = []
        for _ in range(3):
            task = engine.start(base_cfg(mode="now", concurrency=1))
            tasks.append(task)
            wait_for(lambda: task.status in ("success", "firing", "failed"), 2)
            if task.status not in ("success", "failed"):
                engine.stop(task.id)
            if task.thread:
                task.thread.join(2)
        self.assertFalse(engine.has_active_task())
        self.assertTrue(all(not t.thread.is_alive() for t in tasks if t.thread))


if __name__ == "__main__":
    unittest.main()
