"""SPEC-017：标准库请求头画像 + gzip/deflate 解码。

不碰 TLS/HTTP2（标准库做不到，ADR 0009）：只验证「标准库能发的浏览器头」与
「声明了 gzip/deflate 就必须解得开」。
"""

from __future__ import annotations

import gzip
import os
import tempfile
import unittest
import zlib

from core.bili import BiliClient
from core.httpc import CHROME_MAJOR, DEFAULT_UA, SEC_CH_UA, HostClient, _decode_body
from core.store import Store
from tests.support.fake_show_server import FakeShowServer


class HeaderProfileTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self.server.route("/probe", {"ok": 1})
        self.client = HostClient(self.server.host, port=self.server.port, scheme="http")
        self.addCleanup(self.client.close_all)

    def test_browser_headers_present_and_version_consistent(self):
        self.client.get("/probe")
        req = self.server.last_request("/probe")
        self.assertIsNotNone(req)

        self.assertEqual(req.header("sec-ch-ua"), SEC_CH_UA)
        self.assertEqual(req.header("sec-ch-ua-platform"), '"Windows"')
        self.assertEqual(req.header("sec-ch-ua-mobile"), "?0")
        self.assertEqual(req.header("sec-fetch-site"), "same-site")
        self.assertEqual(req.header("sec-fetch-mode"), "cors")
        self.assertEqual(req.header("sec-fetch-dest"), "empty")

        ua = req.header("user-agent")
        self.assertEqual(ua, DEFAULT_UA)
        # 版本单一来源：UA 里的 Chrome 主版本 == sec-ch-ua 里的主版本
        self.assertIn("Chrome/%s" % CHROME_MAJOR, ua)
        self.assertIn('"Google Chrome";v="%s"' % CHROME_MAJOR, req.header("sec-ch-ua"))

    def test_accept_encoding_is_gzip_deflate_only(self):
        self.client.get("/probe")
        ae = (self.server.last_request("/probe").header("accept-encoding") or "").lower()
        self.assertIn("gzip", ae)
        self.assertIn("deflate", ae)
        self.assertNotIn("br", ae)
        self.assertNotIn("zstd", ae)

    def test_prewarm_head_carries_browser_headers(self):
        self.client.prewarm(count=1, path="/probe")
        req = self.server.last_request("/probe")
        self.assertIsNotNone(req)
        self.assertEqual(req.method, "HEAD")
        self.assertEqual(req.header("sec-ch-ua"), SEC_CH_UA)


class BiliHeadersMergeTest(unittest.TestCase):
    """经 bili._headers 发出的请求不能被覆盖掉 sec-ch-*。"""

    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self.server.route(
            "/api/ticket/project/getV2",
            {"errno": 0, "data": {"id": 1001, "name": "假项目", "skus": []}},
        )
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        store = Store(os.path.join(self._tmp.name, "data.json"))
        store.set("cookies", {"SESSDATA": "s", "bili_jct": "c"})
        self.client = BiliClient(
            store, scheme="http", show_host=self.server.host,
            show_port=self.server.port, encode="json",
        )
        self.addCleanup(self.client.show.close_all)

    def test_project_request_keeps_sec_ch_headers(self):
        self.client.project_detail(1001)
        req = self.server.last_request("/api/ticket/project/getV2")
        self.assertIsNotNone(req)
        self.assertEqual(req.header("sec-ch-ua"), SEC_CH_UA)
        self.assertEqual(
            req.header("referer"),
            "https://show.bilibili.com/platform/detail.html?id=1001",
        )


class DecodeBodyTest(unittest.TestCase):
    def test_gzip(self):
        raw = b'{"a": 1}'
        self.assertEqual(_decode_body(gzip.compress(raw), "gzip"), raw)

    def test_deflate_zlib_wrapper(self):
        raw = b'{"a": 2}'
        self.assertEqual(_decode_body(zlib.compress(raw), "deflate"), raw)

    def test_deflate_raw(self):
        raw = b'{"a": 3}'
        comp = zlib.compressobj(wbits=-15)
        data = comp.compress(raw) + comp.flush()
        self.assertEqual(_decode_body(data, "deflate"), raw)

    def test_no_encoding_passthrough(self):
        raw = b'{"a": 4}'
        self.assertEqual(_decode_body(raw, ""), raw)
        self.assertEqual(_decode_body(raw, "identity"), raw)

    def test_bad_gzip_returns_raw(self):
        raw = b"not actually gzip"
        self.assertEqual(_decode_body(raw, "gzip"), raw)

    def test_truncated_gzip_returns_raw(self):
        data = gzip.compress(b'{"a": 5}')[:-8]
        self.assertEqual(_decode_body(data, "gzip"), data)

    def test_truncated_deflate_zlib_wrapper_returns_raw(self):
        data = zlib.compress(b'{"a": 6}')[:-5]
        self.assertEqual(_decode_body(data, "deflate"), data)

    def test_truncated_raw_deflate_returns_raw(self):
        compressor = zlib.compressobj(wbits=-15)
        data = (compressor.compress(b'{"a": 7}') + compressor.flush())[:-5]
        self.assertEqual(_decode_body(data, "deflate"), data)


if __name__ == "__main__":
    unittest.main()
