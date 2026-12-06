---
id: SPEC-010
title: 版本号、静态路径回归与构建门禁
status: done
priority: P2
depends-on: [SPEC-005]
source:
  - docs/requirements.md#FR-14
  - docs/requirements.md#FR-15
  - docs/requirements.md#NFR-3
owner: unassigned
---

# SPEC-010: 版本号、静态路径回归与构建门禁

## 背景

`server.py` 的 `/api/health` 把版本硬编码成 `1.0.0`，而 `build.ps1` 从 `core/__init__.py` 读取版本；升级后两者会不一致。`build.ps1` 也不在打包前跑测试，stage 缺少文件时要到运行时才发现。静态路径已在 SPEC-005 用 `commonpath` 修复，本票补回归并接上构建门禁。

## 范围

- 包含：
  - `/api/health` 的 `version` 来自 `core.__version__`。
  - 静态路径 `commonpath` 回归用例（实现依赖 SPEC-005）。
  - `build.ps1` 在 staging/编译前运行全量 unittest；失败终止。
  - staging 后用随附运行时做 `server.py --help` 或 `import server` 冒烟；失败终止。
  - `-SkipCompile` 仍执行测试与冒烟。
  - 构建日志输出测试/冒烟结果。
- 不包含：
  - 改安装目录、Inno Setup 结构、运行时版本。
  - 代码签名、自动更新。
  - 前端静态资源版本号/缓存策略。

## 验收标准

- [x] AC-1：修改 `core.__version__` 后，`/api/health` 返回新版本。
- [x] AC-2：`../web2/...`、编码变体与正常 `index.html`/`app.js`/`style.css` 的静态路径行为符合 SPEC-005。
- [x] AC-3：故意让一个测试失败时，`build.ps1` 在 ISCC 之前退出，退出码非 0。
- [x] AC-4：stage 缺少 `core/` 或 `web/` 时冒烟失败并终止。
- [x] AC-5：`-SkipCompile` 仍执行测试和 stage 冒烟。
- [x] AC-6：正常构建仍产出 `dist\auto-purchase-setup-<version>.exe`，版本与 `core.__version__` 一致。
- [x] AC-7：不引入第三方构建/测试工具。

## 技术说明

- `server.py` 导入 `from core import __version__`；health 使用它。注意打包时 `core/__init__.py` 已在 stage。
- `build.ps1` 在 stage 前调用 `python -m unittest discover -s tests -t .`（找不到 `python` 时用 `py -3` 作为回退，保持与 `run.bat` 一致）。
- stage 冒烟：`& (Join-Path $Stage 'runtime\python.exe') (Join-Path $Stage 'app\server.py') --help` 或等价导入；检查退出码。`server.py --help` 会导入模块并构造全局单例，但不启动服务；stage 的 `data` 为空，不会读真实数据。
- 不要 stage `tests/`；测试在源码树运行。
- 构建失败信息要指出是测试失败还是冒烟失败。

## 依赖与风险

- 依赖：SPEC-005（静态路径实现）。
- 风险：构建机可能没有 `python` 在 PATH；提供 `py -3` 回退。
- 风险：`server.py --help` 会构造 `Store`/`BrowserLogin` 全局对象；确保 stage 目录可读且不写真实 `data/`（stage 的 data 为空）。
- 风险：测试约 21s，构建变慢；这是有意的发布门禁。

## 验证方式

- 新增 `tests/service/test_health_version.py` 或扩展现有 service 测试。
- 手工/脚本：临时改坏一个测试，运行 `build.ps1 -SkipCompile`，确认非 0；恢复后正常运行。
- 全量 unittest + 构建一次安装包。

## 实现记录

- `server.py`：`import core`，`VERSION = core.__version__`；`api_health` 直接读 `core.__version__`，不再硬编码。
- `build.ps1`：
  - 版本读取后、编译器/运行时/staging 之前运行 `python -m unittest discover -s tests -t .`；优先 `python`，缺失时回退 `py -3`；非 0 直接 `throw`。
  - stage 后检查 `app\server.py`、`app\core\__init__.py`、`app\web\{index.html,app.js,style.css}`、`runtime\python.exe`，再用随附运行时执行 `server.py --help`；任一失败终止。
  - `-SkipCompile` 的返回移到测试与冒烟之后。
- 测试：
  - `tests/service/test_health_version.py`：patch `core.__version__` 后 health 返回新值；匿名字段集合；正常静态资源、根路径、编码穿越、缺失文件。
  - `tests/service/test_build_gate.py`：静态断言测试在 ISCC 之前、`py -3` 回退、stage 关键文件清单与冒烟、`-SkipCompile` 在冒烟之后返回。

## 验证命令与结果

- `python -m unittest tests.service.test_health_version tests.service.test_build_gate -v` → 10 passed
- AC-3：临时加入必失败用例后 `powershell -File build.ps1 -SkipCompile` → exit 1，日志为 `unit tests failed ... build aborted before staging/compile`，`build\stage` / `dist` 均未创建；探针已删除。
- AC-4：对 staged 副本删除 `app\web` 后，`$required` 检查报 `stage smoke failed: missing app\web\index.html`；`--help` 单独不会发现缺 web，因此保留显式文件检查。
- AC-5：`powershell -File build.ps1 -SkipCompile` → exit 0，`Ran 221 tests ... OK`，`stage smoke passed: server.py --help`。- AC-6：完整 `powershell -File build.ps1` → `dist\auto-purchase-setup-1.0.0.exe`（11.14 MB），版本与 `core.__version__` 一致。
- AC-7：只使用 PowerShell 与标准库 unittest。
- 最终全量 unittest → 222 passed。

## 后续变更（2026-12-06）：安装包 → 便携 zip

- 分发形态由 Inno Setup 安装包改为便携 zip（[ADR 0007](../adr/0007-portable-zip-distribution.md)）。
- AC-3 的「在 ISCC 之前退出」等价改为「在打 zip 之前退出」；AC-6 的 `dist\auto-purchase-setup-<version>.exe` 作废，改为 `dist\auto-purchase-<version>.zip`。
- stage 布局扁平化（`app\` 层取消），`_pth` 追加 `..`；冒烟后须清掉 `data\` 与 `__pycache__\` 再打包。
- `tests/service/test_build_gate.py` 新增断言：`build.ps1` 不得再出现 `ISCC` / `Inno Setup` / `winget` / `.iss` / `.isl`。
- 本票其余结论（版本号单一来源、静态路径 `commonpath` 回归、`-SkipCompile` 在门禁之后返回）继续有效。

## 未决问题

- 无阻断问题。AC-4 通过“stage 关键文件清单 + 随附运行时 --help”双重检查实现；实际构建每次都会重新 staging，因此用 staged 副本模拟缺文件。
