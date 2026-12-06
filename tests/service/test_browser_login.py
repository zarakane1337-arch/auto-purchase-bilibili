"""SPEC-004：一键登录的重复启动、取消语义与旧 Cookie 恢复。

不启动真实浏览器、不访问网络：线程用假对象，登录流程用假 `_launch`，
Cookie 校验用假 client。
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest import mock

from core.browser_login import BrowserLogin


class _AliveThread:
    def is_alive(self) -> bool:
        return True


class RecordingBus:
    def __init__(self) -> None:
        self.events: list = []

    def publish(self, event: dict) -> None:
        self.events.append(dict(event))


class _Store:
    def __init__(self) -> None:
        self.saved: dict = {}

    def set(self, key, value) -> None:
        self.saved[key] = value


class FakeClient:
    def __init__(self, cookies=None, user=None, nav_error=None) -> None:
        self._cookies = dict(cookies or {})
        self.user = user or {"uname": "张三", "mid": 7}
        self.nav_error = nav_error
        self.store = _Store()
        self.set_calls: list = []
        self.nav_calls = 0
        self.logout_calls = 0

    def cookies(self) -> dict:
        return dict(self._cookies)

    def set_cookie_string(self, header: str) -> None:
        self.set_calls.append(header)

    def nav(self) -> dict:
        self.nav_calls += 1
        if self.nav_error is not None:
            raise self.nav_error
        return dict(self.user)

    def logout(self) -> None:
        self.logout_calls += 1


class BrowserLoginTest(unittest.TestCase):
    def make_login(self, client=None, bus=None) -> BrowserLogin:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return BrowserLogin(
            client or FakeClient(),
            bus or RecordingBus(),
            os.path.join(tmp.name, "browser-profile"),
        )

    def test_start_returns_quickly_when_thread_is_alive(self):
        login = self.make_login()
        fake_thread = _AliveThread()
        login._thread = fake_thread
        login.state = "waiting"
        login.message = "等待登录"

        started = time.monotonic()
        status = login.start()
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1, "重复 start 不能卡在非重入锁上")
        self.assertEqual(status["state"], "waiting")
        self.assertIs(login._thread, fake_thread, "不应启动第二条线程")

    def test_cancel_keeps_idle_when_run_reports_a_late_error(self):
        login = self.make_login()
        login.state = "waiting"
        login._thread = _AliveThread()
        login.cancel()
        self.assertEqual(login.status()["state"], "idle")

        def cancelled_launch(stop=None):
            raise RuntimeError("已取消")

        login._launch = cancelled_launch
        login._run()
        self.assertEqual(login.status()["state"], "idle", "取消后 _run 不得写回 error")

        self.assertFalse(login._set_state(login._stop, "error", "迟到的失败"))
        self.assertEqual(login.status()["state"], "idle")

    def test_cancel_then_start_starts_a_new_run_and_old_run_cannot_win(self):
        login = self.make_login()
        runs: list = []

        def fake_run(stop):
            runs.append(stop)
            stop.wait(2.0)

        login._run = fake_run
        with mock.patch("core.browser_login.find_browser", lambda: "fake-browser.exe"):
            first = login.start()
            self.assertIn(first["state"], ("launching", "waiting"))
            old_stop = login._stop

            login.cancel()
            self.assertEqual(login.status()["state"], "idle")
            self.assertTrue(old_stop.is_set())

            second = login.start()

        self.assertIn(second["state"], ("launching", "waiting"))
        self.assertIsNot(login._stop, old_stop, "新一轮必须使用新的 stop 事件")
        self.assertFalse(login._stop.is_set())
        self.assertFalse(
            login._set_state(old_stop, "error", "旧线程的失败"),
            "旧线程不得覆盖新任务状态",
        )
        self.assertIn(login.status()["state"], ("launching", "waiting"))
        self.assertTrue(runs, "至少启动过一轮登录线程")

        login.cancel()  # 收尾，避免测试进程里留下等待线程

    def test_finish_success_sets_logged_in(self):
        bus = RecordingBus()
        client = FakeClient(user={"uname": "已登录", "mid": 42})
        login = self.make_login(client=client, bus=bus)
        login.state = "waiting"

        login._finish({"SESSDATA": "a", "bili_jct": "b"}, login._stop)

        self.assertEqual(login.status()["state"], "logged_in")
        self.assertEqual(login.status()["user"]["uname"], "已登录")
        self.assertEqual(len(client.set_calls), 1)
        self.assertTrue(any("已通过浏览器自动登录" in e.get("msg", "") for e in bus.events))

    def test_finish_validation_failure_restores_old_cookie(self):
        client = FakeClient(
            cookies={"SESSDATA": "old-cookie"},
            nav_error=RuntimeError("接口拒绝"),
        )
        login = self.make_login(client=client)
        login.state = "waiting"

        login._finish({"SESSDATA": "new", "bili_jct": "b"}, login._stop)

        self.assertEqual(login.status()["state"], "error")
        self.assertEqual(client.store.saved.get("cookies"), {"SESSDATA": "old-cookie"})
        self.assertIn("校验失败", login.status()["message"])

    def test_cancel_during_finish_keeps_idle_and_skips_validation(self):
        client = FakeClient()
        login = self.make_login(client=client)
        login.state = "waiting"
        login.cancel()

        login._finish({"SESSDATA": "a", "bili_jct": "b"}, login._stop)

        self.assertEqual(login.status()["state"], "idle")
        self.assertEqual(client.set_calls, [])
        self.assertEqual(client.nav_calls, 0)


if __name__ == "__main__":
    unittest.main()
