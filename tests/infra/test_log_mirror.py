"""SPEC-011：日志轮转、写入容错、token 不落日志、手机号打码。"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from core.util import mask_phone

ROOT = Path(__file__).resolve().parents[2]
SERVER_PATH = ROOT / "server.py"


def load_server():
    spec = importlib.util.spec_from_file_location("ap_server_spec011", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch("core.store.Store.load", lambda self: None):
        spec.loader.exec_module(module)
    return module


SERVER = load_server()


class RotatingLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "app.log")

    def read(self, path=None):
        with open(path or self.path, "r", encoding="utf-8") as fh:
            return fh.read()

    def test_rotation_creates_dot_one_and_keeps_writing(self):
        log = SERVER._RotatingLog(self.path, max_bytes=120)
        log.write("A" * 50)
        log.write("B" * 50)
        log.write("C" * 50)  # 100 + 50 > 120 -> 先轮转，再写新文件
        log.close()

        self.assertTrue(os.path.exists(self.path + ".1"), "超过阈值必须生成 app.log.1")
        self.assertEqual(self.read(self.path + ".1"), "A" * 50 + "B" * 50)
        self.assertEqual(self.read(), "C" * 50)

    def test_multi_thread_writes_are_not_lost_when_rotation_disabled(self):
        log = SERVER._RotatingLog(self.path, max_bytes=0)
        errors = []

        def worker(tag):
            try:
                for _ in range(50):
                    log.write(tag * 10)
            except Exception as exc:  # pragma: no cover - 失败时给出线索
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=("ABCD"[i],)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        log.close()

        self.assertEqual(errors, [])
        self.assertEqual(os.path.getsize(self.path), 4 * 50 * 10,
                         "并发写入不得丢字节")

    def test_unwritable_target_degrades_silently(self):
        log = SERVER._RotatingLog(self.tmp.name, max_bytes=100)  # 目标是目录 -> open 失败
        log.write("still alive")
        log.close()

    def test_tee_without_log_never_raises(self):
        tee = SERVER._Tee(None, None)
        self.assertEqual(tee.write("x"), 1)
        tee.flush()


class TokenNotLoggedTest(unittest.TestCase):
    def test_security_banner_only_prints_path(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        token_path = os.path.join(tmp.name, "api-token")
        secret = "SECRET-TOKEN-SHOULD-NOT-APPEAR"

        SERVER.configure_security("127.0.0.1", 8765, token_path=token_path, token=secret)
        banner = SERVER.security_banner()

        self.assertIn(token_path, banner)
        self.assertNotIn(secret, banner, "启动横幅不得包含完整 token")


class PhoneMaskTest(unittest.TestCase):
    def test_phone_is_masked_to_three_and_four(self):
        self.assertEqual(mask_phone("13800138000"), "138****8000")
        self.assertNotIn("13800138000", mask_phone("13800138000"))
        self.assertEqual(mask_phone("138-0013-8000"), "138****8000")
        self.assertEqual(mask_phone(""), "")


if __name__ == "__main__":
    unittest.main()
