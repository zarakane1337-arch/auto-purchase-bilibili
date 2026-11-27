"""T5 收敛契约：观演人归一化 / 联系人回落 / 风控类别 / 请求编码。

四条收敛项在这里钉死：
1. 任务观演人归一化只有一个实现 bili.normalize_task_buyers；
2. 联系人回落与校验只有一个实现 bili.resolve_contact（build_deliver_info 复用它）；
3. 风控类别清单只在 bili 定义，引擎不认识类别名，也不再持有失败文案关键词；
4. 下单请求编码在 BiliClient 构造期解析（参数 > 环境变量 > 默认 json）。

断言值取自收敛前的引擎/客户端行为（见 tests/engine、tests/protocol 里的特征化用例）
与 ADR 0001，不从被测实现反推。
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.bili as bili
from core.bili import (
    BiliClient,
    MAX_BUYERS,
    build_deliver_info,
    is_backoff,
    is_fatal,
    normalize_task_buyers,
    resolve_contact,
)
from core.engine import Engine
from core.store import Store
from tests.support.fake_client import FakeClient, RecordingBus

ROOT = Path(__file__).resolve().parents[2]
ENGINE_SRC = (ROOT / "core" / "engine.py").read_text(encoding="utf-8")

# 失败类别名与失败文案关键词属于协议知识，只允许住在 core/bili.py。
CATEGORY_NAMES = ("risk", "soldout", "need_manual", "auth", "buyer", "limit",
                  "closed", "retry")
RISK_KEYWORDS = ("-412", "900001", "80110374", "352", "service error", "拥堵",
                 "售罄", "已售完", "无票", "库存不足", "sold out",
                 "需要人工", "需人工", "人工处理", "风控验证", "滑块", "验证码")


def make_buyer(bid=None, name="张三", tel="13800138000",
               personal_id="110101199003071234") -> dict:
    out = {"name": name, "tel": tel, "personal_id": personal_id}
    if bid is not None:
        out["id"] = bid
    return out


class NormalizeTaskBuyersTest(unittest.TestCase):
    """票面第 1 条：dict 包 list、剔非 dict、回落 legacy、去重保序、上限、全空报错。"""

    def test_single_dict_is_wrapped_into_list(self):
        one = make_buyer(11)
        self.assertEqual(normalize_task_buyers(one), [one])

    def test_non_dict_entries_are_dropped(self):
        good = make_buyer(11)
        other = make_buyer(12, "李四", personal_id="110101199003070000")
        out = normalize_task_buyers([None, "x", 3, good, other, {}])
        self.assertEqual([b["id"] for b in out], [11, 12])

    def test_order_is_preserved(self):
        items = [make_buyer(3, "A", personal_id="P3"),
                 make_buyer(1, "B", personal_id="P1"),
                 make_buyer(2, "C", personal_id="P2")]
        self.assertEqual([b["id"] for b in normalize_task_buyers(items)], [3, 1, 2])

    def test_duplicate_id_is_deduped_across_types(self):
        first = make_buyer(11)
        again = make_buyer("11")
        out = normalize_task_buyers([first, again])
        self.assertEqual(len(out), 1)
        self.assertIs(out[0], first, "去重保留第一次出现的那条")

    def test_duplicate_personal_id_is_deduped(self):
        a = {"name": "张三", "personal_id": "110101199003071234"}
        b = {"name": "张三", "personal_id": " 110101199003071234 "}
        self.assertEqual(len(normalize_task_buyers([a, b])), 1)

    def test_same_person_with_two_ids_is_deduped(self):
        a = make_buyer(11, personal_id="P1")
        b = make_buyer(12, personal_id="P1")
        self.assertEqual(len(normalize_task_buyers([a, b])), 1)

    def test_missing_id_does_not_collapse_distinct_buyers(self):
        a = {"id": 0, "name": "A", "personal_id": "P1"}
        b = {"id": 0, "name": "B", "personal_id": "P2"}
        self.assertEqual(len(normalize_task_buyers([a, b])), 2)

    def test_empty_buyers_fall_back_to_legacy_buyer(self):
        legacy = make_buyer(11)
        for payload in ([], None, [None, "x"], {}, ("bad",)):
            with self.subTest(payload=payload):
                self.assertEqual(normalize_task_buyers(payload, legacy), [legacy])

    def test_legacy_buyer_is_ignored_when_buyers_present(self):
        chosen = make_buyer(12, "李四", personal_id="P2")
        legacy = make_buyer(11)
        self.assertEqual(normalize_task_buyers([chosen], legacy), [chosen])

    def test_all_empty_raises_actionable_message(self):
        for payload in ([], None, [None, "x"], {}, [{}]):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError) as ctx:
                    normalize_task_buyers(payload)
                self.assertIn("请至少选择一位观演人", str(ctx.exception))

    def test_more_than_max_buyers_is_rejected(self):
        items = [make_buyer(i, "B%d" % i, personal_id="P%d" % i)
                 for i in range(1, MAX_BUYERS + 2)]
        with self.assertRaises(ValueError) as ctx:
            normalize_task_buyers(items)
        self.assertIn("单订单最多 %d 位观演人" % MAX_BUYERS, str(ctx.exception))

    def test_exactly_max_buyers_passes(self):
        items = [make_buyer(i, "B%d" % i, personal_id="P%d" % i)
                 for i in range(1, MAX_BUYERS + 1)]
        self.assertEqual(len(normalize_task_buyers(items)), MAX_BUYERS)

    def test_limit_is_configurable(self):
        items = [make_buyer(i, "B%d" % i, personal_id="P%d" % i) for i in range(1, 4)]
        self.assertEqual(len(normalize_task_buyers(items, max_n=3)), 3)
        with self.assertRaises(ValueError) as ctx:
            normalize_task_buyers(items, max_n=2)
        self.assertIn("单订单最多 2 位观演人", str(ctx.exception))

    def test_duplicates_do_not_count_towards_the_limit(self):
        dup = make_buyer(1, personal_id="P1")
        self.assertEqual(len(normalize_task_buyers([dup] * (MAX_BUYERS + 3))), 1)

    def test_input_is_not_mutated(self):
        items = [make_buyer(1, personal_id="P1"), None]
        snapshot = list(items)
        normalize_task_buyers(items)
        self.assertEqual(items, snapshot)


class ResolveContactTest(unittest.TestCase):
    """票面第 3 条：收货人优先、空则回落第一位观演人、打码与 11 位校验统一 ValueError。"""

    def test_address_contact_wins(self):
        out = resolve_contact({"addr_name": "收件人", "addr_tel": "13700000000"},
                              [make_buyer(11)])
        self.assertEqual((out["name"], out["tel"]), ("收件人", "13700000000"))

    def test_blank_address_contact_falls_back_to_first_buyer(self):
        out = resolve_contact({"addr_name": "  ", "addr_tel": ""},
                              [make_buyer(11, "张三", "13800138000")])
        self.assertEqual((out["name"], out["tel"]), ("张三", "13800138000"))

    def test_missing_config_falls_back_to_first_buyer(self):
        out = resolve_contact(None, [make_buyer(11, "张三", "13800138000")])
        self.assertEqual((out["name"], out["tel"]), ("张三", "13800138000"))

    def test_whitespace_is_stripped(self):
        out = resolve_contact({"addr_name": " 李四 ", "addr_tel": " 13900000000 "},
                              [make_buyer(11)])
        self.assertEqual((out["name"], out["tel"]), ("李四", "13900000000"))

    def test_missing_name_is_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_contact({}, [{"name": "", "tel": "13800138000"}])
        self.assertIn("请填写联系人姓名", str(ctx.exception))

    def test_masked_phone_is_rejected_with_its_value(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_contact({}, [{"name": "张三", "tel": "138****0000"}])
        msg = str(ctx.exception)
        self.assertIn("打码", msg)
        self.assertIn("138****0000", msg)

    def test_short_phone_is_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_contact({}, [{"name": "张三", "tel": "1380013"}])
        msg = str(ctx.exception)
        self.assertIn("格式不对", msg)
        self.assertIn("需要 11 位手机号", msg)

    def test_empty_phone_is_reported_as_empty(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_contact({}, [{"name": "张三", "tel": ""}])
        self.assertIn("（需要 11 位手机号）", str(ctx.exception))
        self.assertIn("空", str(ctx.exception))

    def test_separators_in_phone_are_tolerated_and_kept_verbatim(self):
        out = resolve_contact({}, [{"name": "张三", "tel": "138-0013 8000"}])
        self.assertEqual(out["tel"], "138-0013 8000")


class DeliverInfoUsesResolveContactTest(unittest.TestCase):
    """票面第 3 条：build_deliver_info 不再自带一份回落。"""

    CFG = {"addr_name": "收件人", "addr_tel": "13700000000", "addr_id": 5,
           "addr": "上海市", "addr_detail": "某路 1 号"}

    def test_contact_matches_resolve_contact_for_both_modes(self):
        buyer = make_buyer(11, "张三", "13800138000")
        expected = resolve_contact(self.CFG, [buyer])
        for mode in ("express", "electronic"):
            with self.subTest(mode=mode):
                info = build_deliver_info(dict(self.CFG, deliver=mode), buyer)
                self.assertEqual((info["name"], info["tel"]),
                                 (expected["name"], expected["tel"]))

    def test_electronic_mode_clears_address_fields(self):
        info = build_deliver_info(dict(self.CFG, deliver="electronic"),
                                  make_buyer(11, "张三", "13800138000"))
        self.assertEqual((info["addr_id"], info["addr"], info["addr_detail"]),
                         (0, "", ""))

    def test_express_mode_keeps_address_fields(self):
        info = build_deliver_info(dict(self.CFG, deliver="express"),
                                  make_buyer(11, "张三", "13800138000"))
        self.assertEqual((info["addr_id"], info["addr"], info["addr_detail"]),
                         (5, "上海市", "某路 1 号"))

    def test_masked_phone_is_rejected_here_too(self):
        with self.assertRaises(ValueError):
            build_deliver_info({}, {"name": "张三", "tel": "138****0000"})


class CategoryOwnershipTest(unittest.TestCase):
    """票面第 2、4 条：类别清单与风控判定只在 bili，引擎不再自己列举。"""

    def test_fatal_categories_are_the_stop_now_ones(self):
        for category in ("auth", "buyer", "limit", "closed"):
            self.assertTrue(is_fatal(category), category)
        for category in ("risk", "soldout", "need_manual", "retry", "", None, "unknown"):
            self.assertFalse(is_fatal(category), category)

    def test_only_risk_backs_off(self):
        self.assertTrue(is_backoff("risk"))
        for category in ("soldout", "need_manual", "retry", "auth", "buyer",
                         "limit", "closed", None, "unknown"):
            self.assertFalse(is_backoff(category), category)

    def test_declared_categories_are_the_protocol_ones(self):
        self.assertEqual(set(bili.CATEGORIES), set(CATEGORY_NAMES))

    def test_engine_does_not_construct_typed_failures_by_literal(self):
        # 引擎只转发客户端给的类别，不自己写类别字面量。
        self.assertIsNone(re.search(r"OrderFailure\(\s*[\"']", ENGINE_SRC))
        self.assertIsNone(re.search(r"category\s*(==|!=|\bin\b)\s*[\"']", ENGINE_SRC))

    def test_engine_does_not_name_any_category(self):
        # "buyer" 是任务配置里的老字段名（cfg["buyer"]），只能以读配置的形式出现。
        for category in ("risk", "soldout", "need_manual", "auth", "limit",
                         "closed", "retry"):
            for quoted in ('"%s"' % category, "'%s'" % category):
                self.assertNotIn(quoted, ENGINE_SRC,
                                 "引擎不得再列举失败类别：%s" % quoted)
        for line in ENGINE_SRC.splitlines():
            if '"buyer"' in line or "'buyer'" in line:
                self.assertIn("cfg.get(", line,
                              "buyer 只能作为老配置字段被读取：%s" % line.strip())

    def test_engine_has_no_category_table(self):
        self.assertNotIn("FATAL_CATEGORIES", ENGINE_SRC)
        self.assertIsNone(re.search(r"\bCATEGORIES\b", ENGINE_SRC))

    def test_engine_has_no_failure_text_keywords(self):
        lowered = ENGINE_SRC.lower()
        for keyword in RISK_KEYWORDS:
            self.assertNotIn(keyword.lower(), lowered,
                             "失败文案关键词只属于 bili：%s" % keyword)


class EncodeResolutionTest(unittest.TestCase):
    """票面第 5 条：编码在构造期解析，参数 > 环境变量 > 默认 json。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(os.path.join(self._tmp.name, "state.json"))
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("BILI_ENCODE", None)

    def make(self, **kwargs) -> BiliClient:
        return BiliClient(self.store, None, **kwargs)

    def test_default_is_json(self):
        self.assertEqual(self.make().encode, "json")

    def test_environment_is_read_at_construction(self):
        with mock.patch.dict(os.environ, {"BILI_ENCODE": " Form "}):
            self.assertEqual(self.make().encode, "form")

    def test_explicit_argument_beats_environment(self):
        with mock.patch.dict(os.environ, {"BILI_ENCODE": "form"}):
            self.assertEqual(self.make(encode="json").encode, "json")

    def test_blank_argument_falls_back_to_environment(self):
        with mock.patch.dict(os.environ, {"BILI_ENCODE": "form"}):
            self.assertEqual(self.make(encode="  ").encode, "form")

    def test_resolution_happens_per_instance_not_at_import(self):
        with mock.patch.dict(os.environ, {"BILI_ENCODE": "form"}):
            first = self.make()
        with mock.patch.dict(os.environ, {"BILI_ENCODE": "jsonobj"}):
            second = self.make()
        self.assertEqual((first.encode, second.encode), ("form", "jsonobj"))

    def test_module_level_encode_is_gone(self):
        self.assertFalse(hasattr(bili, "ENCODE"),
                         "编码不得在 import 期固化")


class EngineNormalizationTest(unittest.TestCase):
    """票面第 1 条：engine.start 直接使用 bili.normalize_task_buyers。"""

    def cfg(self, **overrides) -> dict:
        cfg = {
            "mode": "now",
            "project_id": 1001,
            "screen_id": 2002,
            "sku_id": 3003,
            "buyers": [make_buyer()],
            "retry_ms": 50,
            "fire_seconds": 2,
        }
        cfg.update(overrides)
        return cfg

    def run_task(self, cfg: dict) -> tuple:
        bus = RecordingBus()
        client = FakeClient()
        engine = Engine(client, bus)
        task = engine.start(cfg)
        deadline = 0.0
        import time as _time
        deadline = _time.time() + 10.0
        while _time.time() < deadline and task.status not in ("success", "failed", "stopped"):
            _time.sleep(0.01)
        return client, bus, task

    def test_start_dedupes_buyers_before_resolving(self):
        dup = make_buyer()
        client, _bus, task = self.run_task(self.cfg(buyers=[dup, dict(dup)]))
        passed = client.calls_to("resolve_buyers")[0].args[1]
        self.assertEqual(len(passed), 1)
        self.assertEqual(client.calls_to("submit_order")[0].args[3], 1)

    def test_start_uses_legacy_buyer_when_buyers_empty(self):
        legacy = make_buyer()
        client, _bus, task = self.run_task(self.cfg(buyers=[], buyer=legacy))
        self.assertEqual(client.calls_to("resolve_buyers")[0].args[1], [legacy])

    def test_start_rejects_more_than_max_buyers(self):
        items = [make_buyer(i, "B%d" % i, personal_id="P%d" % i)
                 for i in range(1, MAX_BUYERS + 2)]
        bus = RecordingBus()
        engine = Engine(FakeClient(), bus)
        with self.assertRaises(ValueError) as ctx:
            engine.start(self.cfg(buyers=items))
        self.assertIn("单订单最多 %d 位观演人" % MAX_BUYERS, str(ctx.exception))

    def test_masked_contact_fails_the_task_with_the_same_message(self):
        _client, bus, task = self.run_task(
            self.cfg(buyers=[make_buyer(tel="138****0000")]))
        self.assertEqual(task.status, "failed")
        self.assertIn("联系人手机号是打码的", task.detail)

    def test_contact_line_is_logged_with_contact_and_encode(self):
        _client, bus, _task = self.run_task(self.cfg())
        self.assertTrue(any("联系人：张三 13800138000（请求编码 " in m
                            for m in bus.messages()), bus.messages())


if __name__ == "__main__":
    unittest.main()
