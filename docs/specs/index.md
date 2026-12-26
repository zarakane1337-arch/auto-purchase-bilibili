# 本轮修复票据索引

- 状态: SPEC-001～012 全部完成；本轮票据收口
- 日期: 2026-12-06
- 需求基线: [docs/requirements.md](../requirements.md)
- 架构说明: [docs/architecture.md](../architecture.md)
- 决策: [ADR 0005](../adr/0005-time-base-server-epoch.md)、[ADR 0006](../adr/0006-local-api-auth.md)
- 说明: 本索引只覆盖本轮 `SPEC-001`～`SPEC-012`；`docs/specs/0001-*` 是上一轮可测试性重构，继续保留，不与本轮编号混用。

## 票据列表

| ID | 标题 | 状态 | 优先级 | 依赖 | 覆盖需求 | 文件 |
|---|---|---|---|---|---|---|
| SPEC-001 | 停止后不再发起新下单 | done | P0 | — | FR-1、FR-10（停止响应）、FR-12 | [SPEC-001](SPEC-001-stop-no-new-orders.md) |
| SPEC-002 | 统一开抢时间基准为服务器 epoch | done | P0 | — | FR-2 | [SPEC-002](SPEC-002-server-epoch-time-base.md) |
| SPEC-003 | 并行预热并在开抢前截止 | done | P0 | —（建议在 SPEC-002 后） | FR-3 | [SPEC-003](SPEC-003-parallel-prewarm-deadline.md) |
| SPEC-004 | 一键登录可重复启动与正确取消 | done | P0 | — | FR-4 | [SPEC-004](SPEC-004-browser-login-reentrancy.md) |
| SPEC-005 | 本地 API Cookie 鉴权与跨站防护 | done | P0 | — | FR-5 | [SPEC-005](SPEC-005-local-api-auth.md) |
| SPEC-006 | 下单参数正确性与观演人查询收敛 | done | P0 | — | FR-6、FR-8 | [SPEC-006](SPEC-006-order-input-correctness.md) |
| SPEC-007 | 开抢窗口参数与配置校验 | done | P1 | SPEC-001、SPEC-002 | FR-7、FR-11 | [SPEC-007](SPEC-007-fire-window-config-validation.md) |
| SPEC-008 | 传输超时、keep-alive 与对时预算 | done | P1 | SPEC-002 | FR-9、FR-10（对时部分） | [SPEC-008](SPEC-008-transport-time-sync-reliability.md) |
| SPEC-009 | pay_url 白名单与前端安全渲染 | done | P2 | SPEC-006 | FR-13 | [SPEC-009](SPEC-009-pay-url-allowlist.md) |
| SPEC-010 | 版本号、静态路径回归与构建门禁 | done | P2 | SPEC-005 | FR-14、FR-15 | [SPEC-010](SPEC-010-release-hardening.md) |
| SPEC-011 | 日志轮转、脱敏与 parse payload 收敛 | done | P2 | SPEC-005 | FR-16 | [SPEC-011](SPEC-011-log-redaction-rotation.md) |
| SPEC-012 | 文档纠偏与发布说明 | done | P2 | SPEC-001～011 | FR-17 | [SPEC-012](SPEC-012-docs-release-notes.md) |

## 需求覆盖表

### 功能需求

| 需求 | 票据 | 说明 |
|---|---|---|
| FR-1 | SPEC-001 | 停止后不再发新请求、在途成功仍展示 |
| FR-2 | SPEC-002 | target_server_ms、offset 刷新、倒计时统一 |
| FR-3 | SPEC-003 | 并行预热、截止跳过、now 不阻塞 |
| FR-4 | SPEC-004 | 登录锁、取消状态 |
| FR-5 | SPEC-005 | Cookie/Host/Origin、health 匿名、静态路径 |
| FR-6 | SPEC-006 | 联系人 tel、手机号归一化、prepare token |
| FR-7 | SPEC-007 | fire_seconds/max_seconds 语义 |
| FR-8 | SPEC-006 | buyer list 单次拉取、错误不吞 |
| FR-9 | SPEC-008 | per-request timeout、GET 重试、POST 不重试 |
| FR-10 | SPEC-001 + SPEC-008 | 停止响应归 001；对时预算/重算归 008 |
| FR-11 | SPEC-007 | 配置 clamp、screen/sku、限购提示、邮寄隐藏 |
| FR-12 | SPEC-001 | single_order 串行文档与回归 |
| FR-13 | SPEC-009 | pay_url 白名单与前端渲染 |
| FR-14 | SPEC-010 | health 版本、静态路径回归 |
| FR-15 | SPEC-010 | 构建前测试、stage 冒烟、便携 zip 产出（ISCC 项已作废，见 ADR 0007） |
| FR-16 | SPEC-011 | 日志轮转/脱敏、parse raw 收敛 |
| FR-17 | SPEC-012 | README/GLOSSARY/CHANGELOG/ADR |

### 非功能需求

| 需求 | 覆盖方式 |
|---|---|
| NFR-1 零第三方依赖 | 所有票据的通用约束；SPEC-010 构建门禁不引入第三方工具 |
| NFR-2 Python 3.10+ | 所有票据的通用约束 |
| NFR-3 Windows/数据兼容 | SPEC-005（token 文件）、SPEC-010（构建布局） |
| NFR-4 本地优先/默认鉴权 | SPEC-005 |
| NFR-5 测试确定性 | SPEC-001～004 的测试方式；全量套件 |
| NFR-6 关键路径指标 | SPEC-001、SPEC-002、SPEC-003、SPEC-007、SPEC-008 |
| NFR-7 API 兼容 | SPEC-002、SPEC-006、SPEC-007、SPEC-009、SPEC-012 |
| NFR-8 可观测性 | SPEC-005、SPEC-011 |

## 依赖与实施顺序

```
Wave 1（无依赖）
  SPEC-001 停止语义
  SPEC-002 时间基准
  SPEC-004 登录锁
  SPEC-005 API 鉴权
  SPEC-006 下单参数

Wave 2
  SPEC-003 预热（建议 002 之后）
  SPEC-007 参数/校验（001、002 之后）
  SPEC-008 传输/对时（002 之后）
  SPEC-009 pay_url（006 之后）
  SPEC-010 发布加固（005 之后）
  SPEC-011 日志（005 之后）

Wave 3
  SPEC-012 文档与发布说明（全部之后）
```

依赖无环。SPEC-003 在形式上无硬依赖，但会与 SPEC-002 改同一段 `_run_timed`，建议排在 SPEC-002 之后以减少冲突。

## 暂不覆盖 / 延期

以下已在 `docs/requirements.md` 的“不包含”中明确，不单独开票：

- 真实账号/真实场次下单验证（独立发布前闸门）。
- 支付自动化、二维码登录、多账号、多任务、多票档蹲票。
- 任务结果持久化、`bili.py` 拆分、服务层组合根、`passport` 死代码清理。
- 邮寄地址功能（本轮隐藏邮寄选项）。
- `single_order` 的 prepare 并行/commit 串行改造；`pay` 移出下单锁。
- HTTPS、远程访问、`--no-auth`、token 加密/轮换 UI。
- 第三方依赖、提高最低 Python、迁移 `state.json`。

## 就绪检查

- [x] 每个 FR 都有票据覆盖，或明确列为延期/不做。
- [x] 没有无来源票据；每张票的 `source` 指向需求编号。
- [x] 依赖无循环；被依赖票据排在前面。
- [x] 每张票有范围、可测验收标准、依赖与验证方式。
- [x] 用户复核票据内容（Wave 1 已确认）。
- [x] SPEC-001 已完成并更新实现记录。
- [x] SPEC-002 已完成并更新实现记录。
- [x] SPEC-003 已完成并更新实现记录。
- [x] SPEC-004 已完成并更新实现记录。
- [x] SPEC-005 已完成并更新实现记录。
- [x] SPEC-006 已完成并更新实现记录。
- [x] SPEC-007 已完成并更新实现记录。
- [x] SPEC-008 已完成并更新实现记录。
- [x] SPEC-009 已完成并更新实现记录。
- [x] SPEC-010 已完成并更新实现记录。
- [x] SPEC-011 已完成并更新实现记录。
- [x] SPEC-012 已完成并更新实现记录。
- [x] SPEC-001～012 全部完成，本轮票据收口。
- [x] SPEC-009 的真实 pay_url 样本仍是非阻断项；当前按 `bilibili.com` 子域白名单并安全回落。

## 性能与稳定性优化票据（2026-12-26）

本组票据来源于 [performance-stability/requirements.md](../performance-stability/requirements.md)、[architecture.md](../performance-stability/architecture.md) 和 [decisions.md](../performance-stability/decisions.md)。编号从 SPEC-018 延续，旧票据不覆盖、不复用。

| ID | 标题 | 状态 | 优先级 | 依赖 | 覆盖需求 | 文件 |
|---|---|---|---|---|---|---|
| SPEC-018 | 建立启动、关键路径与资源基线 | done | P0 | — | FR-1、NFR-1、NFR-4 | [SPEC-018](SPEC-018-performance-baseline.md) |
| SPEC-019 | 将 WebUI 启动关键路径控制在一秒内 | draft | P0 | SPEC-018 | FR-2、FR-7、FR-8 | [SPEC-019](SPEC-019-startup-under-one-second.md) |
| SPEC-020 | 降低抢票关键路径延迟并保持时序兼容 | draft | P0 | SPEC-018 | FR-3、FR-8、NFR-1 | [SPEC-020](SPEC-020-critical-path-latency.md) |
| SPEC-021 | 实现任务停止后的有界收尾与资源释放 | draft | P0 | SPEC-018 | FR-4、FR-5、NFR-2、NFR-4 | [SPEC-021](SPEC-021-bounded-shutdown.md) |
| SPEC-022 | 统一网络故障分类、重试预算与安全恢复 | draft | P0 | SPEC-018、SPEC-021 | FR-6、NFR-2、NFR-3 | [SPEC-022](SPEC-022-network-recovery.md) |
| SPEC-023 | 完成三小时轮询稳定性与故障注入验证 | draft | P1 | SPEC-021、SPEC-022 | FR-5、FR-6、NFR-1、NFR-4 | [SPEC-023](SPEC-023-three-hour-soak.md) |
| SPEC-024 | 完成 Windows 11 发行包端到端验收 | draft | P1 | SPEC-019、021、022、023 | FR-7、FR-8、NFR-5 | [SPEC-024](SPEC-024-win11-package-acceptance.md) |

### 需求覆盖

| 需求 | 票据 |
|---|---|
| FR-1 | SPEC-018 |
| FR-2 | SPEC-019 |
| FR-3 | SPEC-020 |
| FR-4 | SPEC-021 |
| FR-5 | SPEC-021、SPEC-023 |
| FR-6 | SPEC-022、SPEC-023 |
| FR-7 | SPEC-019、SPEC-024 |
| FR-8 | SPEC-019、SPEC-020、SPEC-024 |
| NFR-1 | SPEC-018、SPEC-020、SPEC-023 |
| NFR-2 | SPEC-021、SPEC-022 |
| NFR-3 | SPEC-022 |
| NFR-4 | SPEC-018、SPEC-021、SPEC-023 |
| NFR-5 | SPEC-024 |

### 建议实施顺序

```text
Wave 1: SPEC-018
Wave 2: SPEC-019、SPEC-020、SPEC-021
Wave 3: SPEC-022
Wave 4: SPEC-023
Wave 5: SPEC-024
```

### 就绪状态说明

- SPEC-018 已完成且无前置依赖，状态为 `done`。
- SPEC-019～021 依赖基线，当前保持 `draft`，待 SPEC-018 完成后激活。
- SPEC-022 有“不可恢复响应异常的安全失败状态”未决问题，保持 `draft`。
- SPEC-023～024 依赖前置实现/验证，保持 `draft`。
