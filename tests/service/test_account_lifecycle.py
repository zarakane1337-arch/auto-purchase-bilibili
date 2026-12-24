"""登录事务与任务/账号互斥；只使用假账号、假客户端响应、临时 Store。"""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from core.bili import BiliClient
from core.engine import Engine, Task
from core.store import Store
from tests.service.test_server_slim import SERVER, RecordingHandler, FakeEngine, make_buyer


class AccountLifecycleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "state.json"))
        self.old = {"SESSDATA": "synthetic-old", "bili_jct": "synthetic-old-csrf"}
        self.candidate = {"SESSDATA": "synthetic-new", "bili_jct": "synthetic-new-csrf"}
        self.store.update({"cookies": self.old, "user": {"mid": 1}})
        self.client = BiliClient(self.store)
        self.engine = mock.Mock(wraps=FakeEngine())
        self.engine.has_active_task = mock.Mock(return_value=False)
        self.browser = mock.Mock()
        self.browser.status.return_value = {"state": "idle"}
        self.browser.start.return_value = {"state": "launching"}
        for name, obj in (("STORE", self.store), ("CLIENT", self.client),
                          ("ENGINE", self.engine), ("BROWSER", self.browser)):
            patch = mock.patch.object(SERVER, name, obj)
            patch.start()
            self.addCleanup(patch.stop)

    def login(self):
        raw = "; ".join(f"{k}={v}" for k, v in self.candidate.items())
        h = RecordingHandler({"cookie": raw})
        SERVER.api_login_cookie(h, None, {})
        return h

    def test_manual_validation_failure_preserves_both_fields(self):
        with mock.patch.object(self.client.api, "get", side_effect=OSError("offline fixture")):
            with self.assertRaisesRegex(ValueError, "网络异常"):
                self.login()
        self.assertEqual(self.store.get_many("cookies", "user"),
                         {"cookies": self.old, "user": {"mid": 1}})

    def test_validation_uses_candidate_without_publishing_until_success(self):
        def get(_path, *, headers):
            self.assertEqual(self.store.get_many("cookies", "user"),
                             {"cookies": self.old, "user": {"mid": 1}})
            self.assertEqual(headers["Cookie"], "; ".join(f"{k}={v}" for k, v in self.candidate.items()))
            response = mock.Mock()
            response.json.return_value = {"data": {"isLogin": True, "mid": 2, "uname": "fixture"}}
            return response

        with mock.patch.object(self.client.api, "get", side_effect=get):
            self.assertEqual(self.login().responses[-1][0], 200)
        state = self.store.get_many("cookies", "user")
        self.assertEqual(state["cookies"], self.candidate)
        self.assertEqual(state["user"]["mid"], 2)
        self.assertEqual(self.client.session_snapshot()["user"]["mid"], 2)

    def test_active_task_rejects_every_credential_change(self):
        self.engine.has_active_task.return_value = True
        with mock.patch.object(self.client.api, "get") as get:
            with self.assertRaisesRegex(RuntimeError, "任务仍在运行"):
                self.login()
            for handler in (SERVER.api_logout, SERVER.api_login_browser):
                with self.assertRaisesRegex(RuntimeError, "任务仍在运行"):
                    handler(RecordingHandler({}), None, {})
            get.assert_not_called()
        self.browser.start.assert_not_called()
        self.assertEqual(self.client.cookies(), self.old)

    def test_browser_validation_rejects_manual_changes_and_task_start(self):
        self.browser.status.return_value = {"state": "waiting"}
        with mock.patch.object(self.client.api, "get") as get:
            with self.assertRaisesRegex(RuntimeError, "浏览器登录仍在进行"):
                self.login()
            with self.assertRaisesRegex(RuntimeError, "浏览器登录仍在进行"):
                SERVER.api_logout(RecordingHandler({}), None, {})
            with self.assertRaisesRegex(RuntimeError, "浏览器登录仍在进行"):
                SERVER.api_task_start(RecordingHandler({"buyers": [make_buyer()]}), None, {})
            get.assert_not_called()
        self.engine.start.assert_not_called()

    def test_task_start_is_rejected_during_manual_validation(self):
        entered, release, started = threading.Event(), threading.Event(), threading.Event()
        errors = []

        def login_validate(_cookies):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test timeout")
            return {"mid": 2}

        def do_login():
            try:
                self.login()
            except Exception as exc:
                errors.append(exc)

        def do_start():
            try:
                SERVER.api_task_start(RecordingHandler({"buyers": [make_buyer()]}), None, {})
            except Exception as exc:
                errors.append(exc)
            finally:
                started.set()

        with mock.patch.object(self.client, "validate_login", side_effect=login_validate):
            login_thread = threading.Thread(target=do_login)
            start_thread = threading.Thread(target=do_start)
            login_thread.start()
            try:
                self.assertTrue(entered.wait(2))
                start_thread.start()
                self.assertTrue(started.wait(2))
                self.engine.start.assert_not_called()
            finally:
                release.set()
                login_thread.join(3)
                if start_thread.ident is not None:
                    start_thread.join(3)
        self.assertFalse(login_thread.is_alive())
        self.assertFalse(start_thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertRegex(str(errors[0]), "账号操作正在进行")
        self.engine.start.assert_not_called()
        self.assertEqual(self.store.get("user")["mid"], 2)
        SERVER.api_task_start(RecordingHandler({"buyers": [make_buyer()]}), None, {})
        self.engine.start.assert_called_once()


class ActiveTaskTest(unittest.TestCase):
    def test_active_and_terminal_with_live_thread_block_as_appropriate(self):
        engine = Engine(mock.Mock(), mock.Mock())
        task = Task({})
        engine._tasks[task.id] = task
        self.assertTrue(engine.has_active_task())
        task.status = "stopped"
        task.thread = mock.Mock()
        task.thread.is_alive.return_value = True
        self.assertTrue(engine.has_active_task())
        task.thread.is_alive.return_value = False
        self.assertFalse(engine.has_active_task())
