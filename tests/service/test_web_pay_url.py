"""SPEC-009 前端支付链接渲染契约（静态检查，仓库无 JS 测试框架）。"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_SRC = (ROOT / "web" / "app.js").read_text(encoding="utf-8")


def js_function(name: str) -> str:
    match = re.search(r"\n  function %s\([^)]*\) \{" % re.escape(name), APP_SRC)
    if not match:
        raise AssertionError("app.js 里找不到函数 %s" % name)
    start = match.start()
    brace = APP_SRC.index(") {", start) + 2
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


class SafeHrefTest(unittest.TestCase):
    def test_safe_href_enforces_https_and_bilibili_hosts(self):
        body = js_function("safeHref")
        self.assertIn("u.protocol !== 'https:'", body)
        self.assertIn("host === 'bilibili.com'", body)
        self.assertIn("host.endsWith('.bilibili.com')", body)
        self.assertIn("return ''", body, "非法 URL 必须返回空串")

    def test_render_run_only_links_after_safe_href(self):
        body = js_function("renderRun")
        self.assertIn("safeHref(task.pay_url)", body)
        self.assertIn("escapeHtml(payHref)", body)
        self.assertNotIn('href="\' + escapeHtml(task.pay_url)', body,
                         "不得把未校验的 pay_url 直接放进 href")
        self.assertIn("链接未通过校验", body, "非法链接只显示文本并提示")

    def test_pay_url_text_still_escaped(self):
        body = js_function("renderRun")
        self.assertIn("escapeHtml(task.pay_url)", body)


if __name__ == "__main__":
    unittest.main()
