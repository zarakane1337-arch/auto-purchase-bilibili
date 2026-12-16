---
id: SPEC-016
title: 便携包打包 curl_cffi
status: superseded
priority: P1
depends-on: [SPEC-013]
source:
  - docs/requirements/anti-detection.md#FR-7
owner: unassigned
---

# SPEC-016: 便携包打包 curl_cffi

> **已作废（v2，2026-12-06）**：不再引入 `curl_cffi`，维持纯 stdlib 与现有便携打包（见 ADR 0009）。本票不再实现。

## 背景

发行形态是「便携 zip + Python embeddable runtime，解压即用、卸载删目录」。引入 `curl_cffi`（含二进制 wheel、平台相关 DLL 依赖）后，`build.ps1` 必须能把依赖塞进随附 runtime，目标机仍免安装 Python。这是整条拟真链路能否落地的前提，风险独立，单独成票。

## 范围

- 包含：
  - `build.ps1` 支持把 `curl_cffi` 及其二进制依赖打进便携包。
  - 随附 runtime 内可 `import curl_cffi`。
  - 冒烟：干净 Windows 解压运行，解析链路端到端跑通（不要求真实成单）。
- 不包含：
  - 拟真实现本身（SPEC-013）。
  - 引入安装器或改变「解压即用/删除即卸载」的发行模型（除非本票证实不可行，另开票并回写 ADR）。

## 验收标准

- [ ] AC-1：在干净 Windows 上解压运行冒烟通过。
- [ ] AC-2：随附 runtime 内 `python -c "import curl_cffi"` 成功。
- [ ] AC-3：`run.bat` 启动并完成至少一次「解析详情页」的端到端流程。

## 技术说明

- 主要难点是把二进制 wheel 装进 Python embeddable runtime；若 `pip` 不便，可 vendoring wheel 内容到 `runtime/` 对应目录。
- 注意 Windows DLL 依赖（libcurl/boringssl 相关）随包，确保目标机无额外 VC 运行时也能加载。
- 保持「解压即用、卸载删除目录」与 `data/` 隔离策略不变。

## 依赖与风险

- 依赖：SPEC-013（需要 `curl_cffi` 作为运行时依赖）。**现状（2026-12-06）：SPEC-013 为 blocked，本票暂不可开始。**
- 依赖：需先确认 `curl_cffi` 能在 Python 3.14 embeddable runtime 上安装/加载（见「未决问题」），否则本票与 SPEC-013 都需回退纯 stdlib 方案。
- 风险：Python embeddable 与 `curl_cffi` 的 ABI/平台匹配；Windows DLL 加载失败；包体积明显增大。
- 风险：若证实不可行，回退「纯 stdlib + 头部/节奏」，需回到 SPEC-013 调整范围并记录 ADR。

## 验证方式

- 构建脚本产出 zip → 干净机解压实跑冒烟。
- 检查 zip 内容包含 `curl_cffi` 及其依赖。
- `python -c "import curl_cffi"` 在随附 runtime 内验证。

## 未决问题

- [ ] Python embeddable runtime 安装/加载 `curl_cffi` 的具体方式（pip 进 runtime vs vendoring wheel）——本票核心任务。
- [ ] 若 `curl_cffi` 与所用 Python 版本无匹配 wheel，是否允许降级 Python 版本或改用其他客户端。
