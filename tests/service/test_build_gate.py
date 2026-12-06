"""SPEC-010 构建门禁契约（静态检查；真实构建见 ticket 的手工验证）。"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_SRC = (ROOT / "build.ps1").read_text(encoding="utf-8")


class BuildGateTest(unittest.TestCase):
    def test_tests_run_before_archive(self):
        self.assertIn("-m unittest discover", BUILD_SRC)
        self.assertIn("unit tests failed", BUILD_SRC)
        self.assertLess(
            BUILD_SRC.index("-m unittest discover"),
            BUILD_SRC.index("CreateFromDirectory"),
            "测试门禁必须在打包之前",
        )

    def test_python_falls_back_to_py3(self):
        self.assertIn("Get-Command python", BUILD_SRC)
        self.assertIn("Get-Command py", BUILD_SRC)
        self.assertIn("@('-3')", BUILD_SRC)

    def test_stage_smoke_uses_bundled_runtime_and_checks_layout(self):
        self.assertIn("stage smoke", BUILD_SRC)
        self.assertIn("runtime\\python.exe", BUILD_SRC)
        self.assertIn("'core\\__init__.py'", BUILD_SRC)
        self.assertIn("'web\\index.html'", BUILD_SRC)
        self.assertIn("--help", BUILD_SRC)

    def test_skip_compile_still_runs_smoke(self):
        smoke = BUILD_SRC.index("stage smoke passed")
        skip = BUILD_SRC.index("skipped archive (-SkipCompile)")
        self.assertLess(smoke, skip, "-SkipCompile 必须在门禁与冒烟之后才返回")

    def test_no_installer_toolchain(self):
        """分发形态是便携 zip：构建脚本里不应再出现安装程序工具链。"""
        for token in ("ISCC", "Inno Setup", "winget", ".iss", ".isl"):
            self.assertNotIn(token, BUILD_SRC, "%s 不应再出现在 build.ps1 中" % token)
        self.assertIn("CreateFromDirectory", BUILD_SRC)


if __name__ == "__main__":
    unittest.main()
