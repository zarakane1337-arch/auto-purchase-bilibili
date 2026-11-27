"""假客户端与真客户端的方法面契约：引擎点到的每个 cli.* 都得有人实现。

引擎是唯一的使用方，FakeClient 是唯一的替身。这里从引擎源码里取出它实际访问的
属性名（cli.x / self.client.x），逐个要求假客户端有——漏一个就会在用例里变成
AttributeError，而不是在发布时变成线上空白。
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.fake_client import FakeClient

ROOT = Path(__file__).resolve().parents[2]


def client_attribute_names() -> set:
    tree = ast.parse((ROOT / "core" / "engine.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        base = node.value
        if isinstance(base, ast.Name) and base.id in ("cli", "client"):
            names.add(node.attr)
    return names


class ClientSurfaceTest(unittest.TestCase):
    def test_fake_client_covers_every_attribute_the_engine_touches(self):
        names = client_attribute_names()
        self.assertIn("submit_order", names, "样例兜底：引擎必须通过类型化下单入口下单")
        fake = FakeClient()
        missing = sorted(n for n in names if not hasattr(fake, n))
        self.assertEqual(missing, [], "假客户端缺引擎用到的属性：%s" % missing)


if __name__ == "__main__":
    unittest.main()
