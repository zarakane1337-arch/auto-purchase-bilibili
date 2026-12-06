"""SPEC-002 前端时间基准契约（静态检查）。

仓库没有 JS 运行时，也不引入第三方依赖（NFR-1/NFR-5）。这里用源码契约
钉住几个不能再回退的点：目标值来源、`target_server_ms`、服务器时基倒计时、
启动前对时新鲜度，以及文档不再自相矛盾。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_SRC = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
INDEX_SRC = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
README_SRC = (ROOT / "README.md").read_text(encoding="utf-8")


def js_function(name: str) -> str:
    """按花括号配对截出顶层函数体；找不到直接失败，避免测试静默空转。"""
    match = re.search(
        r"\n  (?:async )?function %s\([^)]*\) \{" % re.escape(name), APP_SRC
    )
    if not match:
        raise AssertionError("app.js 里找不到函数 %s" % name)
    start = match.start()
    # 从参数列表之后的 ") {" 定位函数体；syncTime 的默认参数里也有花括号。
    brace = APP_SRC.index(") {", match.start()) + 2
    depth = 0
    for i in range(brace, len(APP_SRC)):
        char = APP_SRC[i]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return APP_SRC[start:i + 1]
    raise AssertionError("函数 %s 的花括号没有闭合" % name)


class TargetSourceContractTest(unittest.TestCase):
    def test_autofill_marks_sale_start_and_keeps_the_original_server_epoch(self):
        body = js_function("autofillTarget")
        self.assertIn("input.dataset.targetSource = 'sale_start'", body)
        self.assertIn("input.dataset.targetServerMs = String(sku.sale_start)", body)
        self.assertNotIn("+ offsetMs", body, "saleStart 本身是服务器 epoch，不能再加 offset")

    def test_manual_input_and_quick_buttons_switch_to_manual_source(self):
        body = js_function("markTargetManual")
        self.assertIn("input.dataset.targetSource = 'manual'", body)
        self.assertIn("delete input.dataset.targetServerMs", body)

        boot = js_function("boot")
        self.assertIn("addEventListener('input', markTargetManual)", boot)
        self.assertIn("markTargetManual();", boot, "快捷时间按钮也必须切到手动来源")

    def test_parsing_a_new_link_resets_the_old_source(self):
        body = js_function("doParse")
        self.assertIn("resetTargetSource()", body)
        reset = js_function("resetTargetSource")
        for key in ("touched", "targetSource", "targetServerMs"):
            self.assertIn("delete input.dataset.%s" % key, reset)


class TargetServerFieldTest(unittest.TestCase):
    def test_collect_cfg_submits_target_server_ms(self):
        body = js_function("collectCfg")
        self.assertIn("cfg.target_server_ms = targetServerMs", body)
        self.assertIn("localMs + STATE.offsetMs", body, "手动输入必须加 offset 才是服务器 epoch")
        self.assertNotIn("cfg.target_ms =", body, "新前端只提交服务器 epoch 字段")

    def test_source_decides_whether_offset_is_added(self):
        body = js_function("collectCfg")
        self.assertIn("input.dataset.targetSource === 'sale_start'", body)
        self.assertIn("Number(input.dataset.targetServerMs)", body)
        self.assertIn("来源异常", body, "来源标记缺失时不能猜")


class CountdownContractTest(unittest.TestCase):
    def test_server_now_is_the_single_countdown_base(self):
        self.assertIn("return Date.now() + STATE.offsetMs", js_function("serverNowMs"))
        tick = js_function("tick")
        self.assertIn("serverNowMs()", tick)
        self.assertNotIn("t.fire_at - Date.now()", tick, "不得拿服务器 fire_at 直接减本地时间")
        self.assertIn("t.created_at + STATE.offsetMs", tick, "进度起点也要换算到服务器时基")

    def test_firing_status_wins_over_a_stale_countdown(self):
        tick = js_function("tick")
        firing = tick.index("t.status === 'firing'")
        remain = tick.index("serverNowMs()")
        self.assertLess(firing, remain, "firing 分支必须先于倒计时计算")
        self.assertIn("cd.textContent = '开抢中'", tick)
        self.assertIn("bar.style.width = '100%'", tick)
        self.assertIn("setInterval(tick, 100)", js_function("boot"), "100ms 刷新满足 ±200ms")


class FreshOffsetContractTest(unittest.TestCase):
    def test_fresh_threshold_is_60_seconds(self):
        self.assertIn("const OFFSET_FRESH_MS = 60000", APP_SRC)

    def test_timed_start_refreshes_ntp_and_blocks_when_no_fresh_offset(self):
        start = js_function("startTask")
        self.assertIn("STATE.mode === 'timed'", start)
        self.assertIn("await ensureFreshTime()", start)
        self.assertIn("toast(e.message, 'err')", start)

        ensure = js_function("ensureFreshTime")
        self.assertIn("await syncTime({ throwOnError: true })", ensure)
        self.assertIn("offsetIsFresh()", ensure)
        self.assertIn("throw new Error", ensure, "刷新失败且没有新鲜 offset 时必须阻止启动")

        sync = js_function("syncTime")
        self.assertIn("api('/api/ntp')", sync)
        self.assertIn("s.age_s", sync, "用服务端 age_s 识别「HTTP 200 但本次对时失败」")


class TimeBaseDocsTest(unittest.TestCase):
    def test_readme_explains_local_input_and_adr_link(self):
        self.assertIn("docs/adr/0005-time-base-server-epoch.md", README_SRC)
        self.assertIn("本机时间输入", README_SRC)
        self.assertIn("服务器 epoch", README_SRC)
        self.assertNotIn(
            "时间基准是**服务器时间**，不是你的系统时钟",
            README_SRC,
            "旧文案会让用户以为要直接按服务器时间输入",
        )
        self.assertIn("60 秒内的有效对时", README_SRC)

    def test_ui_labels_do_not_contradict_each_other(self):
        self.assertIn("本机时间", INDEX_SRC)
        self.assertIn("服务器 epoch", INDEX_SRC)


if __name__ == "__main__":
    unittest.main()
