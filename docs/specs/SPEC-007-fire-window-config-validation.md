---
id: SPEC-007
title: 开抢窗口参数与配置校验
status: done
priority: P1
depends-on: [SPEC-001, SPEC-002]
source:
  - docs/requirements.md#FR-7
  - docs/requirements.md#FR-11
  - docs/requirements.md#NFR-6
  - docs/requirements.md#NFR-7
owner: unassigned
---

# SPEC-007: 开抢窗口参数与配置校验

## 背景

`max_seconds` 目前只在 monitor 模式生效；timed/now 实际使用的是 `fire_seconds`，但 UI 的“最长抢票 秒”映射到 `max_seconds`，用户调整它对 timed/now 没有效果。配置里 `retry_ms=0`、`lead_ms=0` 也会导致紧循环或在开抢点才预热。邮寄模式有选项但没有地址字段，实际会发空地址下单。

## 范围

- 包含：
  - `fire_seconds`：所有模式可配，表示开始下单后的最长尝试时长；默认 timed=300 / now=120 / monitor=60。
  - `max_seconds`：仅 monitor 使用，表示从任务开始起的总蹲票时长；默认 1800。
  - UI 新增“开抢阶段最长 秒”，映射 `fire_seconds`；“蹲票总时长 秒”仅 monitor 显示，映射 `max_seconds`。
  - `retry_ms` 最小 50ms；`fire_seconds` 最小 1；`max_seconds`（monitor）最小 10；`concurrency` 1–5。
  - `lead_ms=0` 按 SPEC-003 跳过预热。
  - `screen_id` 与 `sku.screen_id` 不一致时启动前拒绝。
  - 观演人数超过 `sku.limit` 时提示，但不硬失败。
  - 隐藏邮寄选项；`deliver=express` 请求返回明确“暂未开放”错误。
  - 旧 `max_seconds` 字段保留；timed/now 继续忽略它。
- 不包含：
  - 邮寄地址字段/地址列表接口。
  - prepare 并行/commit 串行改造。
  - 改变限购的服务端判定语义。
  - `single_order=false` 的 UI 暴露。

## 验收标准

- [x] AC-1：`now` 模式 `fire_seconds=1`，约 1s 后停止尝试，不会持续 120s。
- [x] AC-2：`timed` 模式 `max_seconds=10`、`fire_seconds=2`，开抢阶段约 2s 结束，10s 不生效。
- [x] AC-3：`monitor` 模式 `max_seconds=10`（下限），总蹲票约 10s 后结束；单轮仍受 `fire_seconds` 限制。
- [x] AC-4：UI 文案与映射一致；切换模式时输入值按模式默认值重置。
- [x] AC-5：`retry_ms=0` 被 clamp 到 50 并记录 warn；`lead_ms=0` 不调用 `show.prewarm`。
- [x] AC-6：`screen_id` 与 `sku.screen_id` 不一致时，`Engine.start` 前返回明确错误。
- [x] AC-7：观演人数超过 `sku.limit` 时出现 warn/UI 提示，但任务仍可启动。
- [x] AC-8：UI 无“纸质票（邮寄）”可选项；直接调 API 传 `deliver=express` 返回明确错误，且不发出 createV2。
- [x] AC-9：旧请求只传 `max_seconds` 时，timed/now 行为与修复前一致（忽略），monitor 仍作为总时长。

## 技术说明

- `Engine.start` 统一读取/校验 `fire_seconds` 与 `max_seconds`；`_fire` 使用 `fire_seconds`；`_run_monitor` 使用 `max_seconds` 作 deadline。
- UI 增加 `opt-fire`；`opt-max` 只在 monitor pane 显示。`switchMode` 设置默认值，`dataset.touched` 逻辑保留但按字段独立。
- `collectCfg` 发送 `fire_seconds`；`max_seconds` 仅 monitor 发送（或始终发送但 timed/now 忽略，二选一，测试固定）。
- `api_task_start` 或 `Engine.start` 拒绝 `deliver=express`；UI 移除 option。
- 限购提示只 warn，不阻断；`sku.limit` 为 0/缺失时不提示。
- 向后兼容：新字段增量；旧 `max_seconds` 保留。

## 依赖与风险

- 依赖：SPEC-001（`_fire` 停止/截止检查）、SPEC-002（时间基准与前端参数）。
- 风险：`max_seconds` 语义变化会让用户误以为 timed 也受它限制；UI 必须分模式标注。
- 风险：拒绝 express 是对旧 API 的行为收紧；需求已明确接受，需在 CHANGELOG 记录。
- 风险：`retry_ms` clamp 可能改变用户已有配置；启动日志必须提示。

## 验证方式

- 扩展 `tests/engine/test_engine_behavior.py` / `test_engine_timing.py`：fire/max 扫描；假时钟。
- 新增 `tests/service/test_task_config.py`：clamp、screen/sku 校验、express 拒绝。
- 前端手工/静态检查：输入映射、模式切换、邮寄隐藏。
- 全量 unittest。

## 实现记录

- `core/engine.py`：
  - `fire_seconds` 所有模式可配，最小 1s；`max_seconds` 默认 1800，仅 monitor 使用且最小 10s。
  - `retry_ms` 最小 50ms；`retry_ms`/`fire_seconds`/monitor `max_seconds` 被 clamp 时记录 warn。
  - `deliver=express` 在 `Engine.start` 直接抛“邮寄模式暂未开放”，不会创建任务或发出 createV2。
  - 新增 `sku_screen_id` 预校验：与 `screen_id` 不一致时启动前拒绝；引擎拉取票档后仍会复查，防止 API 绕过前端。
  - 观演人数超过 `sku.limit` 时记录 warn，但不阻止任务。
- `web/index.html` / `web/app.js`：
  - 新增“开抢阶段最长 秒”（`opt-fire`，所有模式可见）；
  - “蹲票总时长 秒”（`opt-max`）仅 monitor 显示，默认 1800；
  - 切换模式时按 `300/120/60` 重置 `fire_seconds`，并重置蹲票总时长；
  - 重试间隔最小 50ms；`max_seconds` 仅 monitor 提交；
  - 移除“纸质票（邮寄）”选项；`collectCfg` 增加场次/票档一致性与 `sku_screen_id` 提交。
- README 参数表更新为 `fire_seconds` / `max_seconds` 新语义，并标注邮寄暂未开放。
- 测试：
  - 新增 `tests/engine/test_fire_window_config.py`：10 个用例覆盖 now/timed/monitor 窗口、clamp+warn、场次票档、限购、express、旧 `max_seconds`。
  - 新增 `tests/service/test_web_config_contract.py`：9 个静态契约用例覆盖输入映射、模式重置、`max_seconds` 仅 monitor、移除邮寄选项。
- 验证命令：
  - `python -m unittest tests.engine.test_fire_window_config tests.service.test_web_config_contract -v` → 19 passed
  - `python -m unittest discover -s tests -t .` → 192 passed
  - `node --check web/app.js` → 通过
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。`max_seconds` 从任务开始计时沿用现状；直接调 API 不带 `sku_screen_id` 时，仍会在拉取票档后以任务失败形式拒绝。`lead_ms=0` 跳过预热的回归由 SPEC-003 的 `test_lead_ms_zero_skips_prewarm` 覆盖。
