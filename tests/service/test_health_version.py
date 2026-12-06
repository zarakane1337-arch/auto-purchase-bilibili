"""SPEC-010：health 版本号来源与静态路径回归。"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core

ROOT = Path(__file__).resolve().parents[2]
SERVER_PATH = ROOT / "server.py"


def load_server():
    spec = importlib.util.spec_from_file_location("ap_server_spec010", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch("core.store.Store.load", lambda self: None):
        spec.loader.exec_module(module)
    return module


SERVER = load_server()


class Handler:
    def __init__(self):
        self.responses = []

    def json(self, status, obj):
        self.responses.append((status, obj))


class HealthVersionTest(unittest.TestCase):
    def test_health_reads_core_version_at_call_time(self):
        handler = Handler()
        with mock.patch.object(core, "__version__", "9.9.9-probe"):
            SERVER.api_health(handler, None, {})

        status, body = handler.responses[-1]
        self.assertEqual(status, 200)
        self.assertEqual(body["version"], "9.9.9-probe",
                         "health 版本必须跟随 core.__version__，不能是硬编码字面量")
        self.assertEqual(set(body), {"ok", "version", "server_time"},
                         "匿名 health 不返回账号信息")

    def test_module_version_is_sourced_from_core(self):
        self.assertEqual(SERVER.VERSION, core.__version__)


class StaticPathRegressionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.web = os.path.join(self.tmp.name, "web")
        self.web2 = os.path.join(self.tmp.name, "web2")
        os.makedirs(self.web)
        os.makedirs(self.web2)
        for name in ("index.html", "app.js", "style.css"):
            with open(os.path.join(self.web, name), "w", encoding="utf-8") as fh:
                fh.write("ok")
        with open(os.path.join(self.web2, "secret.txt"), "w", encoding="utf-8") as fh:
            fh.write("secret")

    def test_normal_assets_resolve(self):
        for name in ("index.html", "app.js", "style.css"):
            with self.subTest(name=name):
                path = SERVER.resolve_static_path("/" + name, self.web)
                self.assertEqual(path, os.path.realpath(os.path.join(self.web, name)))

    def test_root_and_web_prefix_resolve_to_index(self):
        expected = os.path.realpath(os.path.join(self.web, "index.html"))
        for rel in ("/", "", "/web/index.html"):
            with self.subTest(rel=rel):
                self.assertEqual(SERVER.resolve_static_path(rel, self.web), expected)

    def test_traversal_and_encoded_variants_are_rejected(self):
        for rel in ("../web2/secret.txt", "%2e%2e%2fweb2%2fsecret.txt",
                    "/%2e%2e%2fweb2%2fsecret.txt"):
            with self.subTest(rel=rel):
                self.assertIsNone(SERVER.resolve_static_path(rel, self.web))

    def test_missing_file_is_rejected(self):
        self.assertIsNone(SERVER.resolve_static_path("/nope.js", self.web))


if __name__ == "__main__":
    unittest.main()
