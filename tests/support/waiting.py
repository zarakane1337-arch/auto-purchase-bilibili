"""等待任务进入终态：靠总线事件，不靠 sleep 轮询。

时间用例里出现真实 sleep 会同时违背两件事：套件变慢，而且在慢机器上会把
竞态窗口悄悄拉大到「必过」或「必红」。RecordingBus 收到终态 task 事件时会
notify_all，用例在条件变量上等自己那个任务。

断言对象是事件里的 status：引擎先发事件、再落 task.status，二者差微秒级，
盯着 task.status 等会偶发假红。
"""

from __future__ import annotations

TERMINAL = ("success", "failed", "stopped")


def wait_task(bus, task, timeout: float = 15.0):
    """等这个任务进入终态；超时直接失败，失败信息带当前状态。"""
    with bus.condition:
        arrived = bus.condition.wait_for(
            lambda: task.id in bus.terminal_status, timeout)
        status = bus.terminal_status.get(task.id)
    if not arrived:
        raise AssertionError("任务未在 %.1fs 内结束，当前状态 %s" % (timeout, task.status))
    if status not in TERMINAL:
        raise AssertionError("终态事件的 status 异常：%r" % (status,))
    return status
