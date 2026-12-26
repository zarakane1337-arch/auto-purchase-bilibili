import threading
import unittest
from unittest import mock

import server


class NonCriticalStartupTests(unittest.TestCase):
    def test_browser_probe_runs_in_background_and_is_diagnostic(self):
        started = threading.Event()
        release = threading.Event()

        def probe():
            started.set()
            release.wait(2)
            return r"C:\Program Files\Google\Chrome\Application\chrome.exe"

        with mock.patch.object(server, "find_browser", side_effect=probe):
            worker = server.start_noncritical_initialization()
            self.assertTrue(started.wait(1), "后台初始化没有启动")
            self.assertTrue(worker.is_alive())
            # 线程仍在探测时，调用方可以继续提供 health/index，不应同步等待。
            self.assertEqual(server.startup_diagnostics()["browser"]["state"], "pending")
            release.set()
            worker.join(1)

        state = server.startup_diagnostics()["browser"]
        self.assertEqual(state["state"], "ready")
        self.assertEqual(state["path"], "chrome.exe")
        self.assertNotIn("Program Files", state["path"])

    def test_background_failure_is_recorded_without_raising(self):
        with mock.patch.object(server, "find_browser", side_effect=OSError("probe failed")):
            worker = server.start_noncritical_initialization()
            worker.join(1)

        state = server.startup_diagnostics()["browser"]
        self.assertEqual(state["state"], "error")
        self.assertIn("probe failed", state["error"])


if __name__ == "__main__":
    unittest.main()
