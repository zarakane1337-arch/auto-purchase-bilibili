"""SPEC-005：本地 API Cookie 鉴权、Host/Origin、Content-Type 与静态路径。

用真实 ThreadingHTTPServer 绑定临时回环端口，走真实 HTTP 请求；服务层依赖
（Store.load / ENGINE）在测试内打桩，不读真实 data/、不联网。
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER_PATH = ROOT / "server.py"


def load_server():
    spec = importlib.util.spec_from_file_location("ap_server_spec005", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch("core.store.Store.load", lambda self: None):
        spec.loader.exec_module(module)
    return module


SERVER = load_server()
TOKEN = "test-token-0123456789abcdef"


class ApiAuthTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmpdir = tmp.name
        self.httpd = SERVER.ThreadingHTTPServer(("127.0.0.1", 0), SERVER.Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.token_path = os.path.join(self.tmpdir, "api-token")
        SERVER.configure_security(
            "127.0.0.1", self.port,
            token_path=self.token_path, token=TOKEN,
        )
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, name="auth-test-server", daemon=True
        )
        self.thread.start()

        def stop():
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(timeout=3)

        self.addCleanup(stop)

    # ---------- HTTP 辅助 ----------
    def headers(self, *, cookie=True, origin=None, host=None, content_type=None) -> dict:
        out = {}
        if cookie:
            out["Cookie"] = "%s=%s" % (SERVER.SESSION_COOKIE, TOKEN)
        if origin is not None:
            out["Origin"] = origin
        if host is not None:
            out["Host"] = host
        if content_type is not None:
            out["Content-Type"] = content_type
        return out

    def request(self, method, path, headers=None, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, data
        finally:
            conn.close()

    def post_json(self, path, obj, *, cookie=True, origin=None, ctype="application/json"):
        body = json.dumps(obj).encode("utf-8")
        return self.request(
            "POST", path,
            headers=self.headers(cookie=cookie, origin=origin, content_type=ctype),
            body=body,
        )

    def json_of(self, data: bytes) -> dict:
        return json.loads(data.decode("utf-8"))

    # ---------- AC-1 / AC-2 ----------
    def test_control_api_without_cookie_is_403_and_handler_not_run(self):
        with mock.patch.object(SERVER.ENGINE, "stop") as stop:
            status, _hdrs, data = self.post_json(
                "/api/task/stop", {"id": "task-x"}, cookie=False,
            )
        self.assertEqual(status, 403)
        self.assertFalse(self.json_of(data)["ok"])
        stop.assert_not_called()

    def test_control_api_with_cookie_and_origin_works(self):
        origin = "http://127.0.0.1:%d" % self.port
        with mock.patch.object(SERVER.ENGINE, "stop", return_value=False) as stop:
            status, _hdrs, data = self.post_json(
                "/api/task/stop", {"id": "nope"}, origin=origin,
            )
        self.assertEqual(status, 200, data)
        stop.assert_called_once_with("nope")
        self.assertIn("ok", self.json_of(data))

    # ---------- AC-3 ----------
    def test_wrong_host_or_cross_site_origin_is_403(self):
        status, _hdrs, data = self.request(
            "GET", "/api/tasks",
            headers=self.headers(host="evil.example"),
        )
        self.assertEqual(status, 403)
        self.assertIn("Host", self.json_of(data)["error"])

        status, _hdrs, data = self.request(
            "GET", "/api/tasks",
            headers=self.headers(origin="http://evil.example"),
        )
        self.assertEqual(status, 403)
        self.assertIn("Origin", self.json_of(data)["error"])

    def test_missing_origin_is_allowed_with_cookie(self):
        status, _hdrs, data = self.request("GET", "/api/tasks", headers=self.headers())
        self.assertEqual(status, 200, data)
        body = self.json_of(data)
        self.assertIn("tasks", body)
        self.assertIn("status_text", body)

    # ---------- AC-4 ----------
    def test_text_plain_post_is_415_and_handler_not_run(self):
        with mock.patch.object(SERVER.ENGINE, "stop") as stop:
            status, _hdrs, data = self.post_json(
                "/api/task/stop", {"id": "task-x"}, ctype="text/plain",
            )
        self.assertEqual(status, 415)
        self.assertIn("application/json", self.json_of(data)["error"])
        stop.assert_not_called()

    # ---------- AC-5 ----------
    def test_anonymous_health_is_narrow(self):
        status, _hdrs, data = self.request("GET", "/api/health", headers={})
        self.assertEqual(status, 200)
        body = self.json_of(data)
        self.assertEqual(set(body), {"ok", "version", "server_time"})
        self.assertNotIn("user", body)
        self.assertNotIn("logged_in", body)

    # ---------- AC-6 ----------
    def test_page_sets_session_cookie_and_cookie_works(self):
        status, hdrs, data = self.request("GET", "/", headers={})
        self.assertEqual(status, 200)
        self.assertIn("text/html", hdrs.get("content-type", ""))
        set_cookie = hdrs.get("set-cookie", "")
        self.assertIn("%s=" % SERVER.SESSION_COOKIE, set_cookie)
        self.assertIn("Path=/", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        self.assertNotIn("Secure", set_cookie)

        jar = SimpleCookie()
        jar.load(set_cookie)
        morsel = jar[SERVER.SESSION_COOKIE]
        self.assertEqual(morsel.value, TOKEN)
        cookie_header = "%s=%s" % (SERVER.SESSION_COOKIE, morsel.value)

        status, _hdrs, data = self.request(
            "GET", "/api/session", headers={"Cookie": cookie_header},
        )
        self.assertEqual(status, 200, data)
        self.assertTrue(self.json_of(data)["ok"])

        _status, js_headers, _data = self.request("GET", "/app.js", headers={})
        self.assertNotIn("set-cookie", js_headers, "只有静态 HTML 下发 Cookie")

    # ---------- AC-7 ----------
    def test_token_file_is_created_reused_and_banner_hides_value(self):
        path = os.path.join(self.tmpdir, "token-file")
        token = SERVER.load_or_create_token(path)
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.access(path, os.R_OK | os.W_OK))
        with open(path, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), token)
        self.assertEqual(SERVER.load_or_create_token(path), token, "已存在的 token 必须复用")

        SERVER.configure_security(
            "127.0.0.1", self.port, token_path=path, token=None,
        )
        banner = SERVER.security_banner()
        self.assertIn(path, banner)
        self.assertNotIn(token, banner, "启动日志不得打印完整 token")

    # ---------- AC-8 ----------
    def test_static_traversal_cannot_escape_web_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = os.path.join(tmp, "web")
            web2 = os.path.join(tmp, "web2")
            os.makedirs(web)
            os.makedirs(web2)
            index = os.path.join(web, "index.html")
            secret = os.path.join(web2, "secret.txt")
            with open(index, "w", encoding="utf-8") as fh:
                fh.write("ok")
            with open(secret, "w", encoding="utf-8") as fh:
                fh.write("TOP-SECRET")

            self.assertEqual(os.path.normcase(SERVER.resolve_static_path("/index.html", web)),
                             os.path.normcase(os.path.realpath(index)))
            self.assertIsNone(SERVER.resolve_static_path("../web2/secret.txt", web))
            self.assertIsNone(
                SERVER.resolve_static_path("%2e%2e%2fweb2%2fsecret.txt", web)
            )

            with mock.patch.object(SERVER, "WEB_DIR", web):
                status, _hdrs, data = self.request(
                    "GET", "/%2e%2e%2fweb2%2fsecret.txt", headers={},
                )
                self.assertEqual(status, 404, data)
                self.assertNotIn(b"TOP-SECRET", data)
                status, _hdrs, data = self.request("GET", "/index.html", headers={})
                self.assertEqual(status, 200)
                self.assertEqual(data, b"ok")

    # ---------- AC-9 ----------
    def test_sse_requires_cookie_and_streams_with_cookie(self):
        status, _hdrs, data = self.request("GET", "/api/events", headers={})
        self.assertEqual(status, 403)
        self.assertFalse(self.json_of(data)["ok"])

        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(
                "GET", "/api/events",
                headers=self.headers(),
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))
            chunk = b""
            for _ in range(4):
                line = resp.readline()
                if not line:
                    break
                chunk += line
                if b"hello" in chunk:
                    break
            self.assertIn(b"hello", chunk, "SSE 首帧没有正常推送：%r" % chunk)
        finally:
            conn.close()

    # ---------- AC-10 ----------
    def test_existing_route_table_is_unchanged(self):
        routes = [(m, p.pattern, fn.__name__) for m, p, fn in SERVER.Handler.ROUTES]
        self.assertEqual(len(routes), 18)
        self.assertIn(("GET", "/api/health", "api_health"), routes)
        self.assertIn(("POST", "/api/task/stop", "api_task_stop"), routes)


if __name__ == "__main__":
    unittest.main()
