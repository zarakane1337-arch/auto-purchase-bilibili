---
id: SPEC-012
title: 文档纠偏与发布说明
status: done
priority: P2
depends-on: [SPEC-001, SPEC-002, SPEC-003, SPEC-004, SPEC-005, SPEC-006, SPEC-007, SPEC-008, SPEC-009, SPEC-010, SPEC-011]
source:
  - docs/requirements.md#FR-17
  - docs/requirements.md#NFR-7
owner: unassigned
---

# SPEC-012: 文档纠偏与发布说明

## 背景

本轮修改了时间基准、API 鉴权、参数语义、邮寄限制、日志与构建流程。README、GLOSSARY、CHANGELOG 和 ADR 必须同步，否则用户会遇到“文档说本机时区、代码按服务器时间”“curl 突然 403”“并发线程数没有并行下单”等困惑。

## 范围

- 包含：
  - README：时间基准、HTTP 接口表、`fire_seconds`/`max_seconds`、`single_order`/`concurrency`、邮寄限制、API Cookie 与 `data/api-token` 用法（curl + PowerShell）。
  - GLOSSARY：观演人身份证 `nomask=1` 的实际行为；新增 target_server_ms/fire_seconds/api token 术语（如未在需求文档定义）。
  - CHANGELOG：按 P0/P1/P2 记录行为修复、API 增量、安全变更、已知限制。
  - ADR 0005/0006 链接与 ADR 0004 修订说明。
  - 需求/架构文档状态从“待评审”更新为“已确认”（如用户复核通过）。
- 不包含：
  - 新增架构决策（如有，另开 ADR）。
  - 用户手册/视频/截图。
  - 修改代码、测试或安装包。

## 验收标准

- [x] AC-1：README 不再出现“本机时区”与“服务器时间”自相矛盾；明确“用户输入本机时间，内部转服务器 epoch”。
- [x] AC-2：HTTP 接口表包含 `/api/diagnose`、`/api/probe`、`/api/health`、`/api/session`、`/api/events` 等全部现有端点。
- [x] AC-3：README 说明 `concurrency` 在 `single_order=true` 时不会并行下单；说明 `single_order=false` 的风险（如保留）。
- [x] AC-4：README 说明 `fire_seconds` 与 `max_seconds` 的映射和默认值；邮寄模式暂未开放。
- [x] AC-5：README 给出脚本读取 `data/api-token` 并带 `ap_session` Cookie 的示例；说明 health 匿名但无账号信息。
- [x] AC-6：GLOSSARY 与代码一致（身份证 nomask、术语）。
- [x] AC-7：CHANGELOG 有本轮 P0/P1/P2 条目，含行为变化与已知限制。
- [x] AC-8：ADR 0004 的修订关系在 0005/0006/架构文档中可追踪。
- [x] AC-9：文档链接无死链；需求编号引用存在。

## 技术说明

- 以 `docs/requirements.md` 和 `docs/architecture.md` 为事实源；不要引入未实现的行为。
- API 示例用本机 8765 端口；Windows PowerShell 的 `Invoke-WebRequest`/`curl.exe` 写法都给一个最小示例。
- 不打印完整 token；示例用 `$(Get-Content data/api-token)` 或 `$(cat data/api-token)`。
- 更新 `docs/requirements.md` 状态前，先确认用户已复核通过；否则保持“待评审”。
- 不覆盖已有 ADR 正文；只在 0005/0006 和架构文档中说明对 0004 的修订。

## 依赖与风险

- 依赖：SPEC-001～SPEC-011 的实现与最终行为。
- 风险：文档写在实现前会与最终行为漂移；本票应在功能票完成后执行，或最后统一复核。
- 风险：README 示例中的 token/Cookie 命令在 Windows 上因引号/换行不同；给 PowerShell 和 cmd 两种写法。

## 验证方式

- 文档走查清单：时间、API、并发、参数、邮寄、鉴权、术语、CHANGELOG。
- 本地链接检查（相对路径存在）。
- 与 `core/__init__.py` 版本、`server.py` 路由表、`web/index.html` 文案对照。

## 实现记录

- `README.md`：
  - 时间基准段保留“本机输入、内部服务器 epoch”，明确手动输入加 offset、`saleStart` 原样、60 秒内对时；
  - HTTP 接口表补齐 `/api/diagnose`、`/api/probe`，并标注 `/api/parse` 已剥离 `raw`；
  - 参数表已有 `fire_seconds` / `max_seconds`、`single_order` 串行说明、邮寄暂未开放；
  - 补充 `pay_url` 白名单与订单详情页回落；补充 `app.log` 2MB 轮转与手机号打码。
- `GLOSSARY.md`：
  - 观演人库条目与新增的 `nomask=1` 条目统一为“接口返回完整证件号，页面展示才打码”，消除前后矛盾；
  - 新增 `target_server_ms`、`fire_seconds / max_seconds`、`API token (ap_session)` 三个术语。
- `CHANGELOG.md`：在 `[未发布]` 下新增“抢票链路正确性与本地 API 加固（2026-12-06）”，按 P0 / P1 / P2 与已知限制记录行为变化。
- `README.md` 补充：`data/app.log` / `app.log.1` 的文件结构说明；`cmd.exe` 读取 token 的最小示例。
- `docs/architecture.md`：把“现状”里过时的“补对时不重算 deadline”改为本轮已实现的行为；文件头继续标注 ADR 0004 由 0005/0006 修订。
- 未修改 ADR 0004 正文；0005 第 30 行、0006 第 33 行与架构文档均可追踪修订关系。
- 需求/架构状态在本轮开始前已是“已确认”，未再改动。

## 验证命令与结果

- 文档走查：README（时间/API/并发/参数/邮寄/鉴权）、GLOSSARY（nomask/术语）、CHANGELOG（P0/P1/P2/限制）、ADR 0004→0005/0006/架构。
- 本地链接检查脚本扫描 `README.md`、`GLOSSARY.md`、`CHANGELOG.md` 与全部 `docs/**/*.md`：31 个文件，0 个坏相对链接。
- 与代码对照：`server.py` 路由表 18 个端点全部在 README 表中；`core/__init__.py` 版本与构建产物版本一致；`web/index.html` 无邮寄选项。
- 全量 unittest → 222 passed。

## 未决问题

- 真实 `pay_url` host 集合仍未采样；若平台使用非 `bilibili.com` 域名，会回落订单详情页（安全默认，不影响支付）。
