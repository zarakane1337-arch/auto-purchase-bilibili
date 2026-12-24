"""持久化事务：磁盘写入失败时内存与磁盘均保留最后一次成功状态。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.store import Store


class StoreTransactionTest(unittest.TestCase):
    def test_failed_replace_does_not_mutate_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = Store(str(path))
            store.update({"cookies": {"old": "value"}, "user": {"mid": 1}, "roster": [1]})
            baseline = path.read_bytes()
            expected = store.get_many("cookies", "user", "roster")
            for change in (
                lambda: store.set("roster", [2]),
                lambda: store.update({"cookies": {"new": "value"}, "user": {"mid": 2}}),
                lambda: store.drop("cookies", "user"),
            ):
                with self.subTest(change=change):
                    with mock.patch("core.store.os.replace", side_effect=OSError("mock failure")):
                        with self.assertRaises(OSError):
                            change()
                    self.assertEqual(store.get_many("cookies", "user", "roster"), expected)
                    self.assertEqual(path.read_bytes(), baseline)
                    self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_successful_multi_key_update_and_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            store = Store(path)
            store.update({"cookies": {"a": "b"}, "user": {"mid": 2}, "roster": [1]})
            self.assertEqual(Store(path).get_many("cookies", "user"),
                             {"cookies": {"a": "b"}, "user": {"mid": 2}})
            store.drop("cookies", "user")
            self.assertEqual(Store(path).get_many("cookies", "user", "roster"),
                             {"cookies": None, "user": None, "roster": [1]})
