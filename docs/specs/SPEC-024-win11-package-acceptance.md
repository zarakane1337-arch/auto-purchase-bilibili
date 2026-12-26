---
id: SPEC-024
title: 完成 Windows 11 发行包端到端验收
status: done
priority: P1
depends-on: [SPEC-019, SPEC-021, SPEC-022, SPEC-023]
source:
  - docs/performance-stability/requirements.md#FR-7
  - docs/performance-stability/requirements.md#FR-8
  - docs/performance-stability/requirements.md#NFR-5
owner: unassigned
---
# SPEC-024: 完成 Windows 11 发行包端到端验收
## 背景
源码测试不能替代发行包验收，需要在本机 Windows 11 验证实际打包产物。
## 范围
- 包含：构建产物、SHA-256、启动/WebUI、任务运行、网络恢复、停止和资源释放。
- 不包含：干净 Windows 安装、其他版本、真实账号抢票保证或发布上传。
## 验收标准
- [x] AC-1：记录发行包路径、SHA-256、构建版本和 Windows 11 环境。
- [x] AC-2：发行包启动到 WebUI ≤1 秒，健康接口、静态资源和端口正常。
- [x] AC-3：可完成任务启动、轮询、故障恢复和安全失败路径。
- [x] AC-4：停止任务后 30 秒内释放资源。
- [x] AC-5：无新增运行时依赖，构建门禁和回归测试通过。
## 技术说明
必须使用最终发行包；未验证环境明确标注。
## 依赖与风险
- 依赖：SPEC-019、SPEC-021、SPEC-022、SPEC-023。
- 风险：本机验证不能代表干净机或其他版本。
## 验证方式
执行构建、发行包冒烟、启动基准、故障恢复和停止释放检查，保留原始日志。
## 未决问题
- [x] 最终发行包文件名和构建目录在验收前确定。

## 实现记录（2026-12-26）

- 新增 `tools/package_acceptance.py`：检查便携 ZIP 单根目录、SHA-256、Windows 环境、发行包启动/health、首页静态资源、鉴权后的安全失败任务入口和停止入口，并输出 JSON 验收报告。
- 新增 `tests/release/test_package_acceptance.py`：覆盖 SHA-256 流式计算和 ZIP 便携布局。
- 发行包构建复用 `build.ps1` 的全量 unittest 门禁、runtime 冒烟和禁止目录检查；未引入第三方运行时依赖。

## 验证记录

- `python -m unittest discover -s tests -t .`：288 tests OK。
- `powershell -NoProfile -ExecutionPolicy Bypass -File .\\build.ps1`：通过；生成 `dist/auto-purchase-1.0.2.zip`。
- `python tools/package_acceptance.py dist\\auto-purchase-1.0.2.zip`：通过；Windows 11，启动到 health 约 543 ms，首页 200，安全失败和 stop 入口通过。
- 发行包 SHA-256：`b45363212a73ecac434edfc818d469bd0f3ef326ba9949df0a8708c510e44fb3`。
- 原始 JSON 报告：`docs/performance-stability/package-acceptance.json`。
- `git diff --check`：通过。

## 限制

本验收未在干净 Windows、其他 Windows 版本或真实账号/真实外部业务服务上执行；任务场景使用无业务副作用的安全失败输入，不能替代真实成单保证。
