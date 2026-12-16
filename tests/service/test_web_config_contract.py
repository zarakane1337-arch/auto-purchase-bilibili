"""SPEC-007 前端参数映射契约（静态检查，仓库无 JS 测试框架）。"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_SRC = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
INDEX_SRC = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


def js_function(name: str) -> str:
    match = re.search(r"\n  (?:async )?function %s\([^)]*\) \{" % re.escape(name), APP_SRC)
    if not match:
        raise AssertionError("app.js 里找不到函数 %s" % name)
    start = match.start()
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


class FireWindowUiTest(unittest.TestCase):
    def test_fire_seconds_input_is_always_visible(self):
        self.assertIn("开抢阶段最长 秒", INDEX_SRC)
        self.assertIn('id="opt-fire"', INDEX_SRC)

    def test_max_seconds_input_only_exists_for_monitor(self):
        self.assertIn(
            'class="monitor-only hidden">蹲票总时长 秒<input type="number" id="opt-max"',
            INDEX_SRC,
        )

    def test_mode_switch_resets_both_window_inputs(self):
        switch = js_function("switchMode")
        self.assertIn("FIRE_SECONDS_DEFAULTS[mode]", switch)
        self.assertIn("$('opt-fire').value", switch)
        self.assertIn("MONITOR_MAX_SECONDS_DEFAULT", switch)
        self.assertIn("$('opt-max').value", switch)

    def test_default_fire_seconds_match_modes(self):
        self.assertRegex(APP_SRC, r"FIRE_SECONDS_DEFAULTS\s*=\s*\{\s*timed:\s*300,\s*now:\s*120,\s*monitor:\s*60")


class CollectCfgContractTest(unittest.TestCase):
    def test_collect_cfg_sends_fire_seconds_for_all_modes(self):
        body = js_function("collectCfg")
        self.assertIn("fire_seconds: Math.max(1,", body)
        self.assertIn("retry_ms: Math.max(50,", body)

    def test_retry_default_is_raised_consistently(self):
        self.assertIn('id="opt-retry" min="50" max="2000" step="10" value="250"', INDEX_SRC)
        self.assertIn("retry_ms: Math.max(50, Number($('opt-retry').value) || 250)", js_function("collectCfg"))

    def test_max_seconds_is_only_sent_for_monitor(self):
        body = js_function("collectCfg")
        self.assertIn("if (STATE.mode === 'monitor')", body)
        self.assertIn("cfg.max_seconds = Math.max(10,", body)

    def test_screen_and_sku_mismatch_is_rejected_before_post(self):
        body = js_function("collectCfg")
        self.assertIn("skuScreen", body)
        self.assertIn("场次与票档不匹配", body)
        self.assertIn("sku_screen_id: skuScreen", body)

    def test_limit_hint_has_no_express_branch(self):
        body = js_function("updateLimitHint")
        self.assertIn("限购", body)
        self.assertNotIn("express", body)


class DeliveryUiTest(unittest.TestCase):
    def test_express_option_is_removed_from_ui(self):
        self.assertNotIn('value="express"', INDEX_SRC)
        self.assertNotIn("纸质票（邮寄）", INDEX_SRC)
        self.assertIn("邮寄模式暂未开放", INDEX_SRC)


if __name__ == "__main__":
    unittest.main()
