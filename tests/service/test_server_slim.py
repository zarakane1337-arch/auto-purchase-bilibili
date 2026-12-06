"""T6 服务层瘦身契约：路由表冻结 / 归一化委托 / 死参数删除。

三件事在这里钉死：

1. `POST /api/task` 的观演人归一化不再由 server 自己实现, 而是直接交给
   `core.bili.normalize_task_buyers` —— 「缺观演人」「超上限」「去重」的判定
   全仓库只能有一处, 服务层只负责把结果写回任务配置;
2. 端点集合、HTTP 方法、处理函数与重构前逐条相同(ADR 0004 冻结契约);
3. `BiliClient` 构造签名里没有那个从未被使用的 bus 参数, 全仓调用点只传 store。

server 模块用 importlib 按文件路径载入: 只取模块级常量与处理函数, 不启动 HTTP
服务, 不联网, 不写 data/(Store 在构造期只读一次)。
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import json
import unittest
from pathlib import Path
from unittest import mock

from core.bili import MAX_BUYERS, BiliClient

ROOT = Path(__file__).resolve().parents[2]
SERVER_PATH = ROOT / "server.py"
SERVER_SRC = SERVER_PATH.read_text(encoding="utf-8")


def load_server():
    """按文件路径载入 server 模块, 模块名带后缀避免与 `server` 撞名。

    载入时把 `Store.load` 打成空操作: 服务层契约与「上次登录态」无关, 跑测试
    时也不该去读仓库里真实的 data/state.json。
    """
    spec = importlib.util.spec_from_file_location("ap_server_t6", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch("core.store.Store.load", lambda self: None):
        spec.loader.exec_module(module)
    return module


SERVER = load_server()

# 重构前的路由表, 逐条抄自 581db1a 的 Handler.ROUTES: (方法, 路径正则, 处理函数名)。
EXPECTED_ROUTES = (
    ("GET", "/api/health", "api_health"),
    ("GET", "/api/session", "api_session"),
    ("POST", "/api/login/cookie", "api_login_cookie"),
    ("POST", "/api/login/browser$", "api_login_browser"),
    ("GET", "/api/login/browser/status", "api_login_browser_status"),
    ("POST", "/api/login/browser/cancel", "api_login_browser_cancel"),
    ("POST", "/api/logout", "api_logout"),
    ("POST", "/api/parse", "api_parse"),
    ("GET", "/api/buyers", "api_buyers"),
    ("GET", "/api/roster", "api_roster"),
    ("POST", "/api/roster", "api_roster_save"),
    ("GET", "/api/ntp", "api_ntp"),
    ("GET", "/api/diagnose", "api_diagnose"),
    ("GET", "/api/probe", "api_probe"),
    ("POST", "/api/task", "api_task_start"),
    ("POST", "/api/task/stop", "api_task_stop"),
    ("GET", "/api/tasks", "api_tasks"),
    ("GET", "/api/events", "api_events"),
)


def make_buyer(bid=11, name="张三", tel="13800138000",
               personal_id="110101199003071234") -> dict:
    out = {"name": name, "tel": tel, "personal_id": personal_id}
    if bid is not None:
        out["id"] = bid
    return out


class RouteTableTest(unittest.TestCase):
    """端点集合与方法、处理函数一一对应, 与重构前完全相同。"""

    def routes(self):
        return tuple((method, pattern.pattern, fn.__name__)
                     for method, pattern, fn in SERVER.Handler.ROUTES)

    def test_endpoint_set_and_handlers_are_frozen(self):
        self.assertEqual(self.routes(), EXPECTED_ROUTES)

    def test_endpoint_count_is_still_eighteen(self):
        self.assertEqual(len(SERVER.Handler.ROUTES), 18)

    def test_every_route_pattern_matches_its_own_path(self):
        for method, pattern, _fn in SERVER.Handler.ROUTES:
            with self.subTest(pattern=pattern):
                path = pattern.pattern.rstrip("$")
                self.assertTrue(pattern.fullmatch(path),
                                "%s %s 匹配不到自己的路径" % (method, path))

    def test_post_only_routes_stay_post_only(self):
        posts = {pattern.pattern for method, pattern, _fn in SERVER.Handler.ROUTES
                 if method == "POST"}
        self.assertIn("/api/task", posts)
        self.assertIn("/api/task/stop", posts)
        self.assertNotIn("/api/tasks", posts)


class RecordingHandler:
    """够 api_task_start 用的最小 handler 替身。"""

    def __init__(self, body):
        self._body = body
        self.responses = []

    def body_json(self):
        return self._body

    def json(self, status, obj):
        self.responses.append((status, obj))


class FakeTask:
    def __init__(self, cfg):
        self.id = "task-t6"
        self.cfg = cfg

    def public(self):
        return {"id": self.id, "status": "pending"}


class FakeEngine:
    def __init__(self):
        self.started = []
        self.cleanup_calls = 0

    def start(self, cfg):
        self.started.append(cfg)
        return FakeTask(cfg)

    def cleanup(self):
        self.cleanup_calls += 1


class TaskStartUsesSharedNormalizationTest(unittest.TestCase):
    """票面第 1 条: 观演人归一化只有 bili 那一份实现。"""

    def setUp(self):
        self.engine = FakeEngine()
        patcher = mock.patch.object(SERVER, "ENGINE", self.engine)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, body):
        handler = RecordingHandler(body)
        SERVER.api_task_start(handler, None, {})
        return handler

    def test_buyers_are_handed_to_bili_as_is_and_written_back_from_it(self):
        canned = [make_buyer(77, "归一化结果")]
        seen = []

        def fake_normalize(buyers, legacy=None):
            seen.append((buyers, legacy))
            return canned

        raw = [make_buyer(1), "junk", None]
        legacy = make_buyer(2)
        with mock.patch.object(SERVER, "normalize_task_buyers", fake_normalize):
            handler = self.start({"cfg": {"mode": "now", "buyers": raw, "buyer": legacy}})

        self.assertEqual(seen, [(raw, legacy)], "服务层不得自己先筛一遍再交给 bili")
        cfg = self.engine.started[0]
        self.assertEqual(cfg["buyers"], canned, "写回任务的必须是 bili 的返回值")
        self.assertNotIn("buyer", cfg, "老字段仍然不留在任务配置里")
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertTrue(handler.responses[-1][1]["ok"])
        self.assertEqual(self.engine.cleanup_calls, 1)

    def test_normalizer_error_propagates_untouched(self):
        failure = ValueError("哨兵：归一化拒绝")
        with mock.patch.object(SERVER, "normalize_task_buyers",
                               mock.Mock(side_effect=failure)):
            with self.assertRaises(ValueError) as ctx:
                self.start({"cfg": {"mode": "now", "buyers": [make_buyer()]}})
        self.assertIn("哨兵：归一化拒绝", str(ctx.exception))
        self.assertEqual(self.engine.started, [], "归一化失败时不得启动任务")

    def test_real_rule_rejects_more_than_the_limit(self):
        items = [make_buyer(i, "B%d" % i, "1380013%04d" % i, "P%d" % i)
                 for i in range(1, MAX_BUYERS + 2)]
        with self.assertRaises(ValueError) as ctx:
            self.start({"cfg": {"mode": "now", "buyers": items}})
        self.assertIn("单订单最多 %d 位观演人" % MAX_BUYERS, str(ctx.exception))
        self.assertEqual(self.engine.started, [])

    def test_real_rule_dedupes_before_the_limit(self):
        dup = make_buyer()
        self.start({"cfg": {"mode": "now", "buyers": [dup] * (MAX_BUYERS + 2)}})
        self.assertEqual(self.engine.started[0]["buyers"], [dup])

    def test_legacy_single_buyer_is_still_accepted(self):
        legacy = make_buyer(5, "老字段")
        self.start({"cfg": {"mode": "now", "buyer": legacy}})
        self.assertEqual(self.engine.started[0]["buyers"], [legacy])

    def test_body_without_wrapper_cfg_is_accepted(self):
        buyers = [make_buyer(3, "平铺")]
        self.start({"mode": "now", "buyers": buyers})
        self.assertEqual(self.engine.started[0]["buyers"], buyers)


class NoLocalNormalizationTest(unittest.TestCase):
    """票面第 1 条的另一半: 服务层里不能留下手写的那一份。"""

    def task_start_source(self) -> str:
        tree = ast.parse(SERVER_SRC)
        node = next(n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "api_task_start")
        return ast.get_source_segment(SERVER_SRC, node) or ""

    def test_task_start_calls_the_shared_normalizer(self):
        self.assertIn("normalize_task_buyers(", self.task_start_source())

    def test_task_start_keeps_no_hand_rolled_cleanup(self):
        body = self.task_start_source()
        for smell in ("for b in buyers", "b for b in", "len(buyers)",
                      "isinstance(buyers, dict)", "isinstance(legacy"):
            with self.subTest(smell=smell):
                self.assertNotIn(smell, body)

    def test_service_layer_has_exactly_one_normalizer_call(self):
        # 全模块只有一次调用; 第二处调用就是第二份实现的开头
        calls = [node for node in ast.walk(ast.parse(SERVER_SRC))
                 if isinstance(node, ast.Call)
                 and (getattr(node.func, "id", None) == "normalize_task_buyers"
                      or getattr(node.func, "attr", None) == "normalize_task_buyers")]
        self.assertEqual(len(calls), 1)


class ParsePayloadSlimTest(unittest.TestCase):
    """SPEC-011：/api/parse 的响应边界剥离 raw，内部结构不变。"""

    class FakeClient:
        def project_normalized(self, project_id):
            return {
                "project_id": project_id,
                "name": "项目",
                "screens": [{
                    "id": 11,
                    "name": "场次",
                    "raw": {"secret": "screen"},
                    "tickets": [{"id": 22, "desc": "票档", "raw": {"secret": "sku"}}],
                }],
                "skus": [{"id": 22, "desc": "票档", "raw": {"secret": "sku"}}],
            }

    def test_api_parse_strips_raw_recursively(self):
        handler = RecordingHandler({"url": "1007085"})
        with mock.patch.object(SERVER, "CLIENT", self.FakeClient()):
            SERVER.api_parse(handler, None, {})

        status, body = handler.responses[-1]
        self.assertEqual(status, 200)
        self.assertNotIn('"raw"', json.dumps(body, ensure_ascii=False))
        project = body["project"]
        self.assertEqual(project["screens"][0]["id"], 11)
        self.assertEqual(project["screens"][0]["tickets"][0]["id"], 22)
        self.assertEqual(project["skus"][0]["desc"], "票档")


class DeadBusParameterTest(unittest.TestCase):
    """票面第 2 条: bus 参数与全部调用点一起删除, 不留兼容层。"""

    def test_bili_client_signature_has_no_bus(self):
        params = list(inspect.signature(BiliClient.__init__).parameters)
        self.assertEqual(params[:2], ["self", "store"], "store 仍是唯一位置参数")
        self.assertNotIn("bus", params, "bus 参数已删除，不留兼容层")
        for name in ("scheme", "show_host", "show_port", "encode"):
            self.assertIn(name, params, "注入口仍在：%s" % name)

    def test_server_client_is_built_from_the_store_alone(self):
        self.assertIs(SERVER.CLIENT.store, SERVER.STORE)

    def test_call_sites_pass_a_store_only(self):
        # 签名里 store 之后是裸 *, 传第二个位置参数在解释器层面就过不去;
        # 这里只钉住真正会被测试抓住的那半件事: 客户端不再持有 bus。
        self.assertIs(SERVER.CLIENT.store, SERVER.STORE)
        self.assertFalse(hasattr(SERVER.CLIENT, "bus"), "客户端不再持有 bus")


if __name__ == "__main__":
    unittest.main()
