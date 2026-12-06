"""手动推进的假时钟：Engine 时钟接缝在测试侧的实现。

只做四件事：给出当前时刻（秒 / 毫秒）、记录并「假装」睡过一段时间、
给出单调时钟读数。sleep 不真实阻塞，只把秒数记进队列并前进虚拟时间，
于是「粗睡 → 细睡 → 自旋」的节奏可以被逐次断言，而用例本身毫秒级跑完。

读时刻时前进一个极小 tick 是有意为之：引擎最后一程是
`while clock.now() < target_local: pass` 的自旋，如果读数恒等于同一个值，
假时钟下这个循环永远到不了点。tick 小到不会影响任何 sleep 边界断言。
"""

from __future__ import annotations

import threading

# 随便挑的一个非零时刻（2023-11-15 06:13:20 UTC+8），便于在日志里一眼认出「这是假的」。
DEFAULT_START = 1_700_000_000.0
# 每次读时刻前进的量：自旋从 0.12s 到点约 600 次读数，真实耗时仍是毫秒级。
DEFAULT_TICK = 0.0002


class FakeClock:
    """Engine(clock=...) 的测试适配器。"""

    def __init__(self, start: float = DEFAULT_START, tick: float = DEFAULT_TICK) -> None:
        self._now = float(start)
        self._mono = 0.0
        self._tick = float(tick)
        self._lock = threading.Lock()
        self.sleeps: list = []

    # ---------- 引擎用到的时钟协议 ----------
    def now(self) -> float:
        with self._lock:
            value = self._now
            self._now += self._tick
            self._mono += self._tick
            return value

    def now_ms(self) -> int:
        return int(self.now() * 1000)

    def sleep(self, sec: float, stop_event=None) -> None:
        # 假时钟不真实阻塞；stop_event 只为与生产时钟的签名保持一致。
        # 需要验证“停止打断真实等待”的用例使用 SystemClock。
        sec = float(sec)
        with self._lock:
            self.sleeps.append(sec)
            if sec > 0:
                self._now += sec
                self._mono += sec

    def monotonic(self) -> float:
        with self._lock:
            value = self._mono
            self._mono += self._tick
            return value

    # ---------- 用例辅助 ----------
    def advance(self, sec: float) -> None:
        """从用例侧推进虚拟时间（引擎没有在等待时用）。"""
        with self._lock:
            self._now += float(sec)
            self._mono += float(sec)

    def recorded(self) -> list:
        """到目前为止引擎要求睡过的秒数，按调用顺序。"""
        with self._lock:
            return list(self.sleeps)
