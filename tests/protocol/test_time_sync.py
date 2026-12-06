"""对时(TimeSync)的偏移计算：秒边界探测、RTT、失败降级。

对时是最脆的一条链：算错的量会原样变成下单时间戳的错误。这里用「假探针 +
可脚本化的 time.time」把算法钉死，不碰网络。
"""

from __future__ import annotations

import email.utils
import unittest
from unittest import mock

from core.httpc import TimeSync


def httpdate(epoch: float) -> str:
    return email.utils.formatdate(epoch, usegmt=True)


class Resp:
    __slots__ = ("headers",)

    def __init__(self, headers: dict) -> None:
        self.headers = headers


class FakeProbe:
    """TimeSync 只用到 client.get(path, timeout=...) -> resp.headers['date']。"""

    def __init__(self, dates: list) -> None:
        self.dates = list(dates)
        self.calls = 0

    def get(self, path, params=None, headers=None, timeout=None):
        self.calls += 1
        item = self.dates[min(self.calls - 1, len(self.dates) - 1)]
        if isinstance(item, BaseException):
            raise item
        if item is None:
            return Resp({})
        return Resp({"date": item})


class OffsetTest(unittest.TestCase):
    def test_second_boundary_jump_sets_the_offset(self):
        base = 1_700_000_000.0  # 整秒
        probe = FakeProbe([httpdate(base), httpdate(base + 1), httpdate(base + 1)])
        sync = TimeSync(probe)
        # 三轮 get 各读两次 time.time + 收尾写 synced_at 一次
        clock = [1000.00, 1000.02, 1000.30, 1000.32, 1000.60, 1000.62, 1000.70]

        with mock.patch("core.httpc.time.time", side_effect=clock):
            offset = sync.sync(rounds=3)

        # Date 在第二、三次采样间跳了 1 秒 -> mid1=1000.01, mid2=1000.31
        self.assertAlmostEqual(offset, base + 1 - 1000.16, places=6)
        self.assertGreater(offset, 1e9)
        self.assertGreaterEqual(sync.rounds, 2)
        self.assertAlmostEqual(sync.rtt, 0.02, places=6)

    def test_offset_direction_is_consistent_with_both_converters(self):
        base = 1_700_000_000.0
        probe = FakeProbe([httpdate(base)] * 6)
        sync = TimeSync(probe)
        clock = [2000.0, 2000.1] * 7  # rounds*2 + 收尾 synced_at

        with mock.patch("core.httpc.time.time", side_effect=clock):
            offset = sync.sync(rounds=6)

        self.assertAlmostEqual(sync.to_server(1000.0), 1000.0 + offset)
        self.assertAlmostEqual(sync.to_local(1000.0 + offset), 1000.0)
        self.assertGreater(sync.age(), 0.0)

    def test_all_failed_probes_keep_the_previous_offset(self):
        probe = FakeProbe([OSError("boom")] * 4)
        sync = TimeSync(probe)
        sync.offset = 12.5

        with mock.patch("core.httpc.time.time", side_effect=[1.0] * 4):
            self.assertEqual(sync.sync(rounds=4), 12.5)
        self.assertEqual(sync.rounds, 0)

    def test_missing_date_header_is_skipped_without_touching_offset(self):
        probe = FakeProbe([None] * 3)
        sync = TimeSync(probe)
        sync.offset = 3.0

        with mock.patch("core.httpc.time.time", side_effect=[2.0, 2.1] * 3):
            self.assertEqual(sync.sync(rounds=3), 3.0)
        self.assertEqual(sync.rounds, 0)


class SyncBudgetTest(unittest.TestCase):
    def test_slow_probes_return_within_eight_seconds(self):
        class VirtualClock:
            def __init__(self) -> None:
                self.value = 0.0

            def __call__(self) -> float:
                return self.value

            def advance(self, sec: float) -> None:
                self.value += sec

        clock = VirtualClock()

        class SlowProbe:
            def __init__(self) -> None:
                self.calls = 0

            def get(self, path, params=None, headers=None, timeout=None):
                self.calls += 1
                # 假探针遵守传入的超时：真实 HostClient 也是这个语义。
                clock.advance(min(5.0, timeout if timeout is not None else 5.0))
                raise TimeoutError("probe too slow")

        probe = SlowProbe()
        sync = TimeSync(probe)
        sync.offset = 9.0

        with mock.patch("core.httpc.time.monotonic", clock):
            offset = sync.sync(rounds=6)

        self.assertEqual(offset, 9.0, "预算耗尽后必须保留旧 offset")
        self.assertLessEqual(clock.value, 8.0 + 1e-9, "sync 总预算不得超过 8s")
        self.assertGreaterEqual(probe.calls, 1)


class FreshnessTest(unittest.TestCase):
    def test_freshness_uses_sixty_second_threshold(self):
        sync = TimeSync(FakeProbe([]))
        sync.synced_at = 1000.0

        with mock.patch("core.httpc.time.time", return_value=1030.0):
            self.assertTrue(sync.is_fresh())
        with mock.patch("core.httpc.time.time", return_value=1070.0):
            self.assertFalse(sync.is_fresh())
        sync.synced_at = 0.0
        self.assertFalse(sync.is_fresh(), "从未对时过不算新鲜")


if __name__ == "__main__":
    unittest.main()
