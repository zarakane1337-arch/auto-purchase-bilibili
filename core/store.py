"""本地 JSON 持久化：Cookie、账号信息、常用配置。"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading


class Store:
    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self._lock = threading.RLock()
        self._data: dict = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._data = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._data = {}

    def _persist(self, data: dict) -> None:
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(self.path) + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def save(self) -> None:
        with self._lock:
            self._persist(self._data)

    def _commit(self, data: dict) -> None:
        # 持锁序列化，只有磁盘写入成功才替换内存状态。
        self._persist(data)
        self._data = data

    def get(self, key: str, default=None):
        with self._lock:
            return copy.deepcopy(self._data.get(key, default))

    def get_many(self, *keys: str) -> dict:
        """在一个锁内读取相关字段，避免拿到不同版本的登录态。"""
        with self._lock:
            return copy.deepcopy({key: self._data.get(key) for key in keys})

    def set(self, key: str, value) -> None:
        self.update({key: value})

    def update(self, patch: dict) -> None:
        with self._lock:
            data = self._data.copy()
            data.update(copy.deepcopy(patch or {}))
            self._commit(data)

    def drop(self, *keys: str) -> None:
        with self._lock:
            data = self._data.copy()
            for key in keys:
                data.pop(key, None)
            self._commit(data)
