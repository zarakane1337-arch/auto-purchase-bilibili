"""会员购协议线格式特征化(T2)。

真实 BiliClient 跑在本地桩上: 断言请求体字段形状、字符串化、时间偏移、
错误码分类与字段归一化。不联网、不写真实数据目录。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

from core.bili import (
    BiliError,
    BiliClient,
    build_deliver_info,
    classify_error,
    normalize_project,
    normalize_sku,
)
from core.httpc import HostClient
from core.store import Store
from tests.support.fake_show_server import FakeShowServer

CREATE_V2 = "/api/ticket/order/createV2"
PREPARE = "/api/ticket/order/prepare"
PAY = "/api/ticket/order/pay"
BUYER_LIST = "/api/ticket/buyer/list"

# 注入的服务器时间偏移(秒): 与 raw 本机时间差 1 小时, 用来证明用的是校准时间
OFFSET = 3600.0


class StubbedClientCase(unittest.TestCase):
    """每个用例一个桩 + 一个指向桩的真实 BiliClient。"""

    def setUp(self):
        self.server = FakeShowServer().start()
        self.addCleanup(self.server.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(os.path.join(self._tmp.name, "data.json"))
        self.store.set("cookies", {"SESSDATA": "sess", "bili_jct": "csrf-token"})
        # 请求编码在构造期给定, 用例不受环境变量 BILI_ENCODE 影响
        self.client = self.make_client(encode="json")

    def make_client(self, **kwargs) -> BiliClient:
        """指向本地桩的真实客户端; 编码等选项走构造参数, 不改写模块全局。"""
        client = BiliClient(
            self.store,
            scheme="http",
            show_host=self.server.host,
            show_port=self.server.port,
            **kwargs,
        )
        client.ts.offset = OFFSET
        self.addCleanup(client.show.close_all)
        return client

    def in_calibrated_window(self, fn):
        """在调用前后取校准时间窗口, 返回 (结果, lo_ms, hi_ms)。"""
        lo = int((time.time() + OFFSET) * 1000)
        result = fn()
        hi = int((time.time() + OFFSET) * 1000)
        return result, lo, hi

    @staticmethod
    def sample_buyers():
        return [
            {"id": 11, "name": "张三", "tel": "13800000001",
             "personal_id": "110101199001010011", "id_type": 0},
            {"id": 12, "name": "李四", "tel": "13800000002",
             "personal_id": "110101199001010022", "id_type": 0},
        ]


class CreateV2WireFormatTest(StubbedClientCase):
    def test_create_v2_body_shape(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 456}})
        buyers = self.sample_buyers()
        deliver = build_deliver_info({"deliver": "electronic"}, buyers[0])

        _, lo, hi = self.in_calibrated_window(lambda: self.client.create_order(
            project_id=100, screen_id=200, sku_id=300, count=len(buyers),
            price=5000, buyer_info=buyers, deliver_info=deliver, token="tok-1",
        ))

        req = self.server.last_request(CREATE_V2)
        self.assertIsNotNone(req, "createV2 请求没有到达本地桩")
        body = req.json()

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

        # 金额 = 单价 * 人数; count = 观演人数
        self.assertEqual(body["count"], len(buyers))
        self.assertEqual(body["pay_money"], 5000 * len(buyers))

        # 查询参数
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.query["project_id"], ["100"])
        self.assertEqual(req.query["screen_id"], ["200"])
        self.assertEqual(req.query["sku_id"], ["300"])

    def test_single_buyer_is_wrapped_not_object(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        buyer = self.sample_buyers()[0]
        self.client.create_order(100, 200, 300, 1, 68000, [buyer],
                                 build_deliver_info({}, buyer), "tok")
        body = self.server.last_request(CREATE_V2).json()
        parsed = json.loads(body["buyer_info"])
        self.assertIsInstance(parsed, list)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["id"], 11)
        self.assertEqual(body["pay_money"], 68000)
        self.assertEqual(body["count"], 1)


class PrepareWireFormatTest(StubbedClientCase):
    def test_prepare_uses_calibrated_server_time(self):
        self.server.route(PREPARE, {"errno": 0, "data": {"token": "tok"}})
        _, lo, hi = self.in_calibrated_window(
            lambda: self.client.prepare(100, 200, 300, count=2)
        )
        req = self.server.last_request(PREPARE)
        body = req.json()
        self.assertGreaterEqual(body["timestamp"], lo)
        self.assertLessEqual(body["timestamp"], hi)
        # 与 raw 本机时间至少差 50 分钟, 证明时间戳来自校准后的服务器时间
        self.assertGreater(body["timestamp"] - int(time.time() * 1000), 3_000_000)
        self.assertEqual(body["project_id"], 100)
        self.assertEqual(body["screen_id"], 200)
        self.assertEqual(body["sku_id"], 300)
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["order_type"], 1)
        self.assertEqual(req.query["project_id"], ["100"])


class PayWireFormatTest(StubbedClientCase):
    def test_pay_body_shape(self):
        self.server.route(PAY, {"errno": 0, "data": {"pay_money": 10000}})
        _, lo, hi = self.in_calibrated_window(
            lambda: self.client.pay(100, "ord-9", 10000)
        )
        body = self.server.last_request(PAY).json()
        self.assertEqual(body["orderId"], "ord-9")
        self.assertEqual(body["project_id"], 100)
        self.assertEqual(body["pay_money"], 10000)
        self.assertEqual(body["order_type"], 1)
        self.assertGreaterEqual(body["timestamp"], lo)
        self.assertLessEqual(body["timestamp"], hi)
        self.assertEqual(body["csrf"], "csrf-token")


class BuyerListTest(StubbedClientCase):
    def test_buyer_list_query_and_parse(self):
        self.server.route(BUYER_LIST, {"errno": 0, "data": {"list": [
            {"id": 7, "name": "王五", "tel": "13900000007",
             "personal_id": "110101199001010033", "id_type": 0},
            {"buyer_id": 8, "buyer_name": "赵六", "phone": "13900000008",
             "id_card": "110101199001010044"},
        ]}})
        out = self.client.buyer_list(100)

        req = self.server.last_request(BUYER_LIST)
        self.assertEqual(req.method, "GET")
        self.assertEqual(req.query["project_id"], ["100"])
        self.assertEqual(req.query["channel"], ["3"])
        self.assertEqual(req.query["nomask"], ["1"])

        self.assertEqual([b["id"] for b in out], [7, 8])
        self.assertEqual([b["name"] for b in out], ["王五", "赵六"])
        self.assertEqual([b["tel"] for b in out], ["13900000007", "13900000008"])
        self.assertEqual([b["personal_id"] for b in out],
                         ["110101199001010033", "110101199001010044"])


class ResolveBuyersTest(StubbedClientCase):
    """多位观演人只查一次 buyer/list；查询失败要原样上抛。"""

    def test_three_buyers_share_a_single_buyer_list_request(self):
        self.server.route(BUYER_LIST, {"errno": 0, "data": {"list": [
            {"id": 7, "name": "王五", "tel": "13900000007",
             "personal_id": "110101199001010033", "id_type": 0},
            {"id": 8, "name": "赵六", "tel": "13900000008",
             "personal_id": "110101199001010044", "id_type": 0},
            {"id": 9, "name": "钱七", "tel": "13900000009",
             "personal_id": "110101199001010055", "id_type": 0},
        ]}})

        out = self.client.resolve_buyers(100, [{"id": 7}, {"id": 8}, {"id": 9}])

        self.assertEqual(len(self.server.requests_for(BUYER_LIST)), 1)
        self.assertEqual([b["id"] for b in out], [7, 8, 9])
        self.assertEqual([b["name"] for b in out], ["王五", "赵六", "钱七"])
        self.assertEqual([b["tel"] for b in out],
                         ["13900000007", "13900000008", "13900000009"])

    def test_buyer_list_auth_error_is_not_swallowed(self):
        self.server.route(BUYER_LIST, {"errno": -101, "msg": "请先登录"})

        with self.assertRaises(BiliError) as ctx:
            self.client.resolve_buyers(100, [{"id": 7}])

        self.assertEqual(ctx.exception.code, -101)
        self.assertEqual(ctx.exception.category, "auth")
        self.assertIn("请先登录", ctx.exception.msg)
        self.assertEqual(len(self.server.requests_for(BUYER_LIST)), 1)

    def test_missing_identity_for_one_buyer_still_reports_its_index(self):
        self.server.route(BUYER_LIST, {"errno": 0, "data": {"list": []}})

        with self.assertRaises(BiliError) as ctx:
            self.client.resolve_buyers(100, [{"name": "", "personal_id": ""}])

        self.assertIn("第 1 位观演人实名信息不完整", ctx.exception.msg)


class EncodeBranchTest(StubbedClientCase):
    def _create(self, encode: str):
        client = self.make_client(encode=encode)
        buyer = self.sample_buyers()[0]
        client.create_order(100, 200, 300, 1, 5000, [buyer],
                            build_deliver_info({}, buyer), "tok")
        return client

    def test_json_branch_keeps_fields_as_strings(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        self._create("json")
        req = self.server.last_request(CREATE_V2)
        self.assertTrue(req.header("Content-Type").startswith("application/json"))
        body = req.json()
        self.assertIsInstance(body["buyer_info"], str)
        self.assertIsInstance(body["deliver_info"], str)

    def test_form_branch_adds_csrf_and_keeps_fields_as_strings(self):
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        self._create("form")
        req = self.server.last_request(CREATE_V2)
        self.assertTrue(
            req.header("Content-Type").startswith("application/x-www-form-urlencoded")
        )
        form = req.form()
        self.assertEqual(form["csrf"], "csrf-token")
        self.assertIsInstance(form["buyer_info"], str)
        self.assertIsInstance(form["deliver_info"], str)
        self.assertEqual(json.loads(form["buyer_info"])[0]["id"], 11)
        self.assertEqual(json.loads(form["deliver_info"])["name"], "张三")


class LoopbackOnlyTest(StubbedClientCase):
    def test_all_requests_stay_on_loopback(self):
        self.server.route(PREPARE, {"errno": 0, "data": {"token": "t"}})
        self.server.route(CREATE_V2, {"errno": 0, "data": {"order_id": 1}})
        buyer = self.sample_buyers()[0]
        self.client.prepare(100, 200, 300, 1)
        self.client.create_order(100, 200, 300, 1, 5000, [buyer], {}, "t")

        self.assertEqual(self.client.show.host, self.server.host)
        self.assertEqual(self.client.show.port, self.server.port)
        self.assertEqual(self.client.show.scheme, "http")
        self.assertEqual(len(self.server.requests), 2)
        for req in self.server.requests:
            self.assertTrue(req.host.startswith("127.0.0.1:"), req.host)
            self.assertIn(str(self.server.port), req.host)


class TransportSeamTest(unittest.TestCase):
    def test_default_host_client_unchanged(self):
        client = HostClient("show.bilibili.com")
        self.assertEqual(client.host, "show.bilibili.com")
        self.assertEqual(client.port, 443)
        self.assertEqual(client.scheme, "https")

    def test_default_bili_client_hosts_unchanged(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client = BiliClient(Store(os.path.join(tmp.name, "d.json")))
        self.assertEqual((client.show.host, client.show.port, client.show.scheme),
                         ("show.bilibili.com", 443, "https"))
        self.assertEqual((client.passport.host, client.passport.port),
                         ("passport.bilibili.com", 443))
        self.assertEqual((client.api.host, client.api.port), ("api.bilibili.com", 443))

    def test_http_scheme_targets_loopback_stub(self):
        with FakeShowServer() as server:
            server.route("/", {"errno": 0})
            client = HostClient(server.host, port=server.port, scheme="http")
            self.addCleanup(client.close_all)
            self.assertEqual(client.prewarm(2), 2)
            hits = server.requests_for("/")
            self.assertEqual(len(hits), 2)
            self.assertTrue(all(r.host.startswith("127.0.0.1") for r in hits))


class ClassifyErrorTest(unittest.TestCase):
    def test_code_and_message_classification(self):
        cases = [
            ((-101, "任意"), "auth"),
            ((-400, "任意"), "auth"),
            ((100001, "任意"), "auth"),
            ((2, "任意"), "auth"),
            ((0, "未登录"), "auth"),
            ((0, "csrf 校验失败"), "auth"),
            ((0, "实名信息不完整"), "buyer"),
            ((0, "该观演人不可购买"), "buyer"),
            ((0, "证件号有误"), "buyer"),
            ((0, "超过限购数量"), "limit"),
            ((0, "已达上限"), "limit"),
            ((0, "活动已结束"), "closed"),
            ((0, "项目不存在"), "closed"),
            ((0, "商品已下架"), "closed"),
            ((0, "接口繁忙，请稍后再试"), "risk"),
            ((0, "操作超限"), "risk"),
            ((0, "系统繁忙，请稍后再试"), "retry"),
            (("0", ""), "retry"),
        ]
        for (code, msg), expected in cases:
            with self.subTest(code=code, msg=msg):
                self.assertEqual(classify_error(code, msg), expected)


class NormalizeSkuTest(unittest.TestCase):
    def test_alias_fields(self):
        raw = {
            "sku_id": 300, "sku_name": "内场A", "sale_price": 68000, "stock": 5,
            "static_limit": {"num": 2}, "sale_flag": {"display_name": "热卖"},
            "saleStart": 1700000000, "saleEnd": "2026-11-27 20:00:00",
        }
        sku = normalize_sku(raw, screen_id=200, screen_name="11-27 场")
        self.assertEqual(sku["id"], 300)
        self.assertEqual(sku["screen_id"], 200)
        self.assertEqual(sku["screen_name"], "11-27 场")
        self.assertEqual(sku["desc"], "内场A")
        self.assertEqual(sku["price"], 68000)
        self.assertEqual(sku["price_text"], "¥680.00")
        self.assertEqual(sku["stock"], 5)
        self.assertEqual(sku["limit"], 2)
        self.assertEqual(sku["sale_start"], 1700000000000)
        self.assertGreater(sku["sale_end"], 1_700_000_000_000)
        self.assertEqual(sku["sale_flag"], "热卖")

    def test_missing_stock_stays_none(self):
        sku = normalize_sku({"id": 1, "price": 100})
        self.assertIsNone(sku["stock"])
        self.assertEqual(sku["price_text"], "¥1.00")
        self.assertEqual(sku["screen_id"], 0)


class NormalizeProjectTest(unittest.TestCase):
    def test_tickets_nested_in_screens_and_dedup(self):
        data = {"project": {
            "id": 100, "name": "测试演出",
            "screen_list": [
                {"id": 200, "name": "11-27", "ticket_list": [
                    {"id": 300, "price": 68000, "num": 5},
                    {"id": 301, "price": 38000, "num": 0},
                ]},
            ],
            "sku_list": [{"id": 300, "price": 68000}, {"id": 302, "price": 98000}],
        }}
        norm = normalize_project(data)
        self.assertEqual(norm["project_id"], 100)
        self.assertEqual(norm["name"], "测试演出")
        self.assertEqual([s["id"] for s in norm["screens"]], [200])
        self.assertEqual([t["id"] for t in norm["screens"][0]["tickets"]], [300, 301])
        self.assertEqual([s["id"] for s in norm["skus"]], [300, 301, 302])
        self.assertEqual(norm["skus"][0]["screen_id"], 200)
        self.assertEqual(norm["skus"][2]["screen_id"], 0)

    def test_flat_payload_without_project_wrapper(self):
        norm = normalize_project({
            "id": 9, "name": "平铺",
            "screens": [{"id": 1, "name": "场", "skus": [{"id": 2}]}],
        })
        self.assertEqual(norm["project_id"], 9)
        self.assertEqual([t["id"] for t in norm["screens"][0]["tickets"]], [2])

    def test_non_dict_input_is_tolerated(self):
        norm = normalize_project(None)
        self.assertEqual(norm["skus"], [])
        self.assertEqual(norm["screens"], [])


class DeliverInfoTest(unittest.TestCase):
    def test_express_prefers_address_fields(self):
        info = build_deliver_info(
            {"deliver": "express", "addr_name": "收件人", "addr_tel": "13700000000",
             "addr_id": 5, "addr": "上海市", "addr_detail": "xx路1号"},
            {"name": "张三", "tel": "13800000001"},
        )
        self.assertEqual(info["name"], "收件人")
        self.assertEqual(info["tel"], "13700000000")
        self.assertEqual(info["addr_id"], 5)
        self.assertEqual(info["addr"], "上海市")
        self.assertEqual(info["addr_detail"], "xx路1号")

    def test_express_falls_back_to_first_buyer(self):
        info = build_deliver_info({"deliver": "express"},
                                  {"name": "张三", "tel": "13800000001"})
        self.assertEqual((info["name"], info["tel"]), ("张三", "13800000001"))

    def test_electronic_keeps_contact_and_clears_address(self):
        info = build_deliver_info({"deliver": "electronic", "addr_name": "收件人"},
                                  {"name": "张三", "tel": "13800000001"})
        self.assertEqual((info["name"], info["tel"]), ("收件人", "13800000001"))
        self.assertEqual((info["addr_id"], info["addr"], info["addr_detail"]), (0, "", ""))
