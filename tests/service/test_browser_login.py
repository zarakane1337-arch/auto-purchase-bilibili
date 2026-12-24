"""SPEC-004：一键登录的重复启动、取消语义与旧 Cookie 恢复。

不启动真实浏览器、不访问网络：线程用假对象，登录流程用假 `_launch`，
Cookie 校验用假 client。
"""

from __future__ import annotations

import os
import tempfile
import threading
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


class FakeClient:
    def __init__(self, cookies=None, user=None, nav_error=None) -> None:
        self._cookies = dict(cookies or {})
        self.user = user or {"uname": "张三", "mid": 7}
        self.nav_error = nav_error
        self.commit_calls: list = []
        self.validate_calls: list = []

    def cookies(self) -> dict:
        return dict(self._cookies)

    def validate_login(self, cookies: dict) -> dict:
        self.validate_calls.append(dict(cookies))
        if self.nav_error is not None:
            raise self.nav_error
        return dict(self.user)

    def commit_login(self, cookies, user) -> None:
        self.commit_calls.append((dict(cookies), dict(user)))
        self._cookies = dict(cookies)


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
        self.assertEqual(len(client.commit_calls), 1)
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
        self.assertEqual(client.cookies(), {"SESSDATA": "old-cookie"})
        self.assertEqual(client.commit_calls, [])
        self.assertIn("校验失败", login.status()["message"])

    def test_cancel_during_finish_keeps_idle_and_skips_validation(self):
        client = FakeClient()
        login = self.make_login(client=client)
        login.state = "waiting"
        login.cancel()

        login._finish({"SESSDATA": "a", "bili_jct": "b"}, login._stop)

        self.assertEqual(login.status()["state"], "idle")
        self.assertEqual(client.commit_calls, [])
        self.assertEqual(client.validate_calls, [])

    def test_cancel_while_validation_is_in_flight_never_commits(self):
        client = FakeClient(cookies={"SESSDATA": "old-cookie"})
        login = self.make_login(client=client)
        login.state = "waiting"
        entered, release = threading.Event(), threading.Event()

        def validate(_cookies):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test timeout")
            return {"mid": 42}

        with mock.patch.object(client, "validate_login", side_effect=validate):
            worker = threading.Thread(target=login._finish,
                                      args=({"SESSDATA": "new", "bili_jct": "new"}, login._stop))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(client.cookies(), {"SESSDATA": "old-cookie"})
                login.cancel()
            finally:
                release.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(login.status()["state"], "idle")
        self.assertEqual(client.commit_calls, [])

    def test_old_validation_cannot_overwrite_new_login(self):
        client = FakeClient(cookies={"SESSDATA": "old"})
        login = self.make_login(client=client)
        login.state = "waiting"
        old_stop = login._stop
        entered, release = threading.Event(), threading.Event()

        def validate(cookies):
            if cookies["SESSDATA"] == "first":
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("test timeout")
                return {"mid": 1}
            return {"mid": 2}

        with mock.patch.object(client, "validate_login", side_effect=validate):
            worker = threading.Thread(target=login._finish,
                                      args=({"SESSDATA": "first", "bili_jct": "f"}, old_stop))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                login.cancel()
                with login._lock:
                    login._stop = threading.Event()
                    login.state = "waiting"
                login._finish({"SESSDATA": "second", "bili_jct": "s"}, login._stop)
            finally:
                release.set()
                worker.join(3)
        self.assertEqual(login.status()["user"]["mid"], 2)
        self.assertEqual([u["mid"] for _, u in client.commit_calls], [2])
        self.assertEqual(client.cookies()["SESSDATA"], "second")

    def test_cancel_after_success_does_not_misreport_login(self):
        login = self.make_login()
        login.state = "waiting"
        login._finish({"SESSDATA": "a", "bili_jct": "b"}, login._stop)
        self.assertEqual(login.cancel()["state"], "logged_in")


if __name__ == "__main__":
    unittest.main()
