"""submit_order 的线格式契约(T4)。

真实 BiliClient 跑在本地桩上: submit_order 内部完成 prepare → createV2 → pay,
请求体必须与 T2 钉住的 golden 逐项一致(字段集合、字符串化、+5000 偏移、
风控四键、顶层联系人), 返回值必须是类型化结果而不是原始返回体。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

from core.bili import BiliClient, OrderFailure, OrderSuccess, order_pay_url
from core.store import Store
from tests.support.fake_show_server import FakeShowServer

PREPARE = "/api/ticket/order/prepare"
CREATE_V2 = "/api/ticket/order/createV2"
PAY = "/api/ticket/order/pay"

# 注入的服务器时间偏移(秒): 与 raw 本机时间差 1 小时, 用来证明用的是校准时间
OFFSET = 3600.0

# T2 钉住的 createV2 字段全集: 少一个字段或多一个字段都算协议变更
GOLDEN_FIELDS = {
    "project_id", "screen_id", "sku_id", "count", "pay_money", "order_type", "again",
    "token", "timestamp", "deviceId", "newRisk", "requestSource", "clickPosition",
    "buyer", "tel", "buyer_info", "deliver_info",
}


class SubmitOrderCase(unittest.TestCase):
    """每个用例一个桩 + 一个指向桩的真实 BiliClient。"""

    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(os.path.join(self._tmp.name, "data.json"))
        self.store.set("cookies", {"SESSDATA": "sess", "bili_jct": "csrf-token"})
        # 请求编码在构造期给定, 用例不受环境变量 BILI_ENCODE 影响
        self.client = BiliClient(
            self.store,
            scheme="http",
            show_host=self.server.host,
            show_port=self.server.port,
            encode="json",
        )
        self.client.ts.offset = OFFSET
        self.addCleanup(self.client.show.close_all)

    @staticmethod
    def sample_buyers():
        return [
            {"id": 11, "name": "张三", "tel": "13800000001",
             "personal_id": "110101199001010011", "id_type": 0},
            {"id": 12, "name": "李四", "tel": "13800000002",
             "personal_id": "110101199001010022", "id_type": 0},
        ]

    def calibrated_window(self, fn):
        lo = int((time.time() + OFFSET) * 1000)
        result = fn()
        hi = int((time.time() + OFFSET) * 1000)
        return result, lo, hi


class SubmitOrderWireFormatTest(SubmitOrderCase):
    def test_body_matches_t2_golden_and_returns_typed_success(self):
        self.server.route(PREPARE, {"errno": 0, "data": {"token": "tok-1"}})
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 456, "pay_money": 10000}})
        self.server.route(PAY, {"errno": 0, "data": {"pay_url": "https://pay.bilibili.com/456"}})
        buyers = self.sample_buyers()

        out, lo, hi = self.calibrated_window(lambda: self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=len(buyers), price=5000,
            buyers=buyers, deliver_cfg={"deliver": "electronic"}, token="tok-1",
        ))

        self.assertIsInstance(out, OrderSuccess)
        self.assertEqual(out.order_id, 456)
        self.assertEqual(out.pay_money, 10000)
        self.assertEqual(out.pay_url, "https://pay.bilibili.com/456")

        # token 由调用方给出时, submit_order 不得再发 prepare
        self.assertEqual(self.server.requests_for(PREPARE), [])

        req = self.server.last_request(CREATE_V2)
        self.assertIsNotNone(req, "createV2 请求没有到达本地桩")
        body = req.json()

        # 字段全集与 T2 golden 完全一致
        self.assertEqual(set(body), GOLDEN_FIELDS)

        # buyer_info / deliver_info 必须是 JSON 字符串, 不是对象
        self.assertIsInstance(body["buyer_info"], str)
        self.assertIsInstance(body["deliver_info"], str)
        self.assertEqual([b["id"] for b in json.loads(body["buyer_info"])], [11, 12])
        self.assertEqual(json.loads(body["deliver_info"])["tel"], "13800000001")

        # timestamp = 校准服务器时间 + 5000
        self.assertGreaterEqual(body["timestamp"], lo + 5000)
        self.assertLessEqual(body["timestamp"], hi + 5000)
        self.assertGreater(body["timestamp"] - int(time.time() * 1000), 3_600_000)

        # 风控四键
        self.assertEqual(body["deviceId"], "")
        self.assertEqual(body["newRisk"], "true")
        self.assertEqual(body["requestSource"], "neul-next")
        click = body["clickPosition"]
        self.assertEqual(set(click), {"x", "y", "origin", "now"})
        self.assertEqual(click["now"], body["timestamp"] - 5000)
        self.assertEqual(click["origin"], body["timestamp"] - 13000)

        # 顶层联系人取第一位观演人
        self.assertEqual(body["buyer"], "11")
        self.assertEqual(body["tel"], "13800000001")

        # 金额 = 单价 * 人数; count = 观演人数; token 透传
        self.assertEqual(body["count"], len(buyers))
        self.assertEqual(body["pay_money"], 5000 * len(buyers))
        self.assertEqual(body["token"], "tok-1")

        # 查询参数与 T2 一致
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.query["project_id"], ["100"])
        self.assertEqual(req.query["screen_id"], ["200"])
        self.assertEqual(req.query["sku_id"], ["300"])

        # 支付参数请求由 submit_order 内部完成
        pay = self.server.last_request(PAY)
        self.assertIsNotNone(pay, "成单后必须取支付参数")
        pay_body = pay.json()
        self.assertEqual(pay_body["orderId"], 456)
        self.assertEqual(pay_body["pay_money"], 10000)
        self.assertEqual(pay_body["project_id"], 100)
        self.assertEqual(pay_body["csrf"], "csrf-token")

    def test_prepare_is_internal_when_token_is_missing(self):
        self.server.route(PREPARE, {"errno": 0, "data": {"token": "tok-from-prepare"}})
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 789}})
        self.server.route(PAY, {"errno": 0, "data": {}})

        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=68000,
            buyers=[self.sample_buyers()[0]], deliver_cfg={"deliver": "electronic"},
        )

        self.assertIsInstance(out, OrderSuccess)
        prep = self.server.last_request(PREPARE)
        self.assertIsNotNone(prep, "token 为空时 submit_order 必须自己 prepare")
        self.assertEqual(prep.json()["count"], 1)
        self.assertEqual(prep.query["project_id"], ["100"])
        self.assertEqual(self.server.last_request(CREATE_V2).json()["token"], "tok-from-prepare")

    def test_contact_tel_overrides_empty_first_buyer_tel(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 321}})
        self.server.route(PAY, {"errno": 0, "data": {}})
        buyer = dict(self.sample_buyers()[0], tel="")

        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[buyer],
            deliver_cfg={
                "deliver": "electronic",
                "addr_name": "联系人",
                "addr_tel": "138-0013-8000",
            },
            token="tok",
        )

        self.assertIsInstance(out, OrderSuccess)
        body = self.server.last_request(CREATE_V2).json()
        info = json.loads(body["deliver_info"])
        self.assertEqual(info["tel"], "13800138000")
        self.assertEqual(body["tel"], "13800138000", "顶层 tel 必须优先用联系人手机号")

    def test_masked_contact_tel_is_buyer_failure_without_create(self):
        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[self.sample_buyers()[0]],
            deliver_cfg={
                "deliver": "electronic",
                "addr_name": "联系人",
                "addr_tel": "138****0000",
            },
            token="tok",
        )

        self.assertIsInstance(out, OrderFailure)
        self.assertEqual(out.category, "buyer")
        self.assertIn("打码", out.msg)
        self.assertEqual(self.server.requests_for(CREATE_V2), [])

    def test_prepare_without_token_skips_create_v2(self):
        self.server.route(PREPARE, {"errno": 0, "data": {}})

        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[self.sample_buyers()[0]], deliver_cfg={"deliver": "electronic"},
        )

        self.assertIsInstance(out, OrderFailure)
        self.assertEqual(out.category, "retry")
        self.assertIn("prepare 未返回 token", out.msg)
        self.assertEqual(len(self.server.requests_for(PREPARE)), 1)
        self.assertEqual(self.server.requests_for(CREATE_V2), [], "无 token 不得创建订单")

    def test_express_deliver_info_keeps_address_fields(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        self.server.route(PAY, {"errno": 0, "data": {}})
        self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[self.sample_buyers()[0]],
            deliver_cfg={"deliver": "express", "addr_name": "收件人", "addr_tel": "13700000000",
                         "addr_id": 5, "addr": "上海市", "addr_detail": "xx路1号"},
            token="tok",
        )
        info = json.loads(self.server.last_request(CREATE_V2).json()["deliver_info"])
        self.assertEqual((info["name"], info["tel"]), ("收件人", "13700000000"))
        self.assertEqual((info["addr_id"], info["addr"], info["addr_detail"]),
                         (5, "上海市", "xx路1号"))


class PayUrlAllowlistTest(SubmitOrderCase):
    """SPEC-009：支付链接只允许 https + bilibili.com 子域，否则回落订单页。"""

    def submit_with_pay_url(self, pay_url):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": "ORD-ALLOW"}})
        self.server.route(PAY, {"errno": 0, "data": {"pay_url": pay_url}})
        return self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[self.sample_buyers()[0]],
            deliver_cfg={"deliver": "electronic"},
            token="tok",
        )

    def test_javascript_scheme_falls_back_to_order_detail(self):
        out = self.submit_with_pay_url("javascript:alert(1)")
        self.assertIsInstance(out, OrderSuccess)
        self.assertEqual(out.pay_url, order_pay_url("ORD-ALLOW"))

    def test_foreign_host_falls_back_to_order_detail(self):
        out = self.submit_with_pay_url("https://evil.example/pay")
        self.assertIsInstance(out, OrderSuccess)
        self.assertEqual(out.pay_url, order_pay_url("ORD-ALLOW"))

    def test_plain_http_is_rejected(self):
        out = self.submit_with_pay_url("http://pay.bilibili.com/pay")
        self.assertEqual(out.pay_url, order_pay_url("ORD-ALLOW"))

    def test_bilibili_subdomain_is_kept(self):
        out = self.submit_with_pay_url("https://pay.bilibili.com/abc?x=1")
        self.assertEqual(out.pay_url, "https://pay.bilibili.com/abc?x=1")

    def test_malformed_url_falls_back(self):
        out = self.submit_with_pay_url("https://[::1")
        self.assertEqual(out.pay_url, order_pay_url("ORD-ALLOW"))

    def test_fallback_url_shape_is_stable(self):
        self.assertEqual(
            order_pay_url("ORD-9"),
            "https://show.bilibili.com/platform/orderDetail.html?orderId=ORD-9",
        )


class SubmitOrderFailureTest(SubmitOrderCase):
    def test_errno_zero_without_order_id_is_risk_failure(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {}})

        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
            buyers=[self.sample_buyers()[0]], deliver_cfg={"deliver": "electronic"},
            token="tok",
        )

        self.assertIsInstance(out, OrderFailure)
        self.assertEqual(out.category, "risk")
        self.assertIn("无订单号", out.msg)
        self.assertEqual(self.server.requests_for(PAY), [], "没有订单号就不该去支付")

    def test_error_code_maps_to_failure_category(self):
        cases = [
            ((-412, "请求过于频繁，请稍后再试"), "risk"),
            ((900001, "系统繁忙"), "risk"),
            ((-101, "请先登录"), "auth"),
            ((100001, "任意"), "auth"),
            ((-1, "观演人实名信息不完整"), "buyer"),
            ((-1, "超过限购数量"), "limit"),
            ((-1, "活动已结束"), "closed"),
            ((-1, "库存不足"), "soldout"),
            ((-1, "需要人工处理"), "need_manual"),
            ((-1, "未知错误"), "retry"),
        ]
        buyers = [self.sample_buyers()[0]]
        for (code, msg), expected in cases:
            with self.subTest(code=code, msg=msg):
                self.server.route(CREATE_V2, {"errno": code, "msg": msg})
                out = self.client.submit_order(
                    project_id=100, screen_id=200, sku_id=300, count=1, price=5000,
                    buyers=buyers, deliver_cfg={"deliver": "electronic"}, token="tok",
                )
                self.assertIsInstance(out, OrderFailure)
                self.assertEqual(out.category, expected)
                self.assertEqual(out.msg, msg)

    def test_pay_failure_keeps_order_success_with_detail_url(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": "ORD-9"}})
        self.server.route(PAY, {"errno": -1, "msg": "支付参数获取失败"})

        out = self.client.submit_order(
            project_id=100, screen_id=200, sku_id=300, count=2, price=5000,
            buyers=self.sample_buyers(), deliver_cfg={"deliver": "electronic"}, token="tok",
        )

        self.assertIsInstance(out, OrderSuccess)
        self.assertEqual(out.order_id, "ORD-9")
        self.assertEqual(out.pay_money, 10000)
        self.assertIn("orderId=ORD-9", out.pay_url)
