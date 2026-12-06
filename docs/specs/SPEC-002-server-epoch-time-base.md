---
id: SPEC-002
title: 统一开抢时间基准为服务器 epoch
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-2
  - docs/requirements.md#NFR-5
  - docs/requirements.md#NFR-6
  - docs/requirements.md#NFR-7
  - docs/adr/0005-time-base-server-epoch.md
owner: unassigned
---

# SPEC-002: 统一开抢时间基准为服务器 epoch

## 背景

前端把票档 `saleStart`（服务器 epoch）和用户手动输入的 `datetime-local`（本机墙钟）都塞进 `target_ms`，引擎统一按服务器 epoch 解释并 `to_local()` 减去 offset。自动填入的 `saleStart` 恰好正确，手动输入却整体偏移一个 `TimeSync.offset`；实测 offset=+2s 时提前 2 秒开抢。倒计时/进度又把服务器 `fire_at` 与本地 `Date.now()` 直接比较，和真实开抢时刻不一致。现有测试都用 offset=0，未覆盖。

## 范围

- 包含：
  - 前端新增 `target_server_ms`，记录目标值来源（手动/自动）。
  - 手动输入用 `localEpoch + offsetMs` 转换；自动填入的 `saleStart` 不加 offset。
  - 启动定时任务前刷新 `/api/ntp`；offset 超过 60 秒未更新时先刷新，失败则阻止启动。
  - 倒计时/进度使用 `serverNow = Date.now() + offsetMs`。
  - 引擎接受 `target_server_ms`（优先）和旧 `target_ms`（按服务器 epoch 兼容）。
  - 引擎启动校验改用服务器时间；等待前转换为本地 deadline，补对时后重算。
  - 补 offset=±2s 的回归用例。
- 不包含：
  - 改成服务器时间输入界面或双显示。
  - 改变 `TimeSync` 的秒边界算法。
  - 真实网络/账号验证。
  - 任务结果持久化。

## 验收标准

- [x] AC-1：假时钟 + `offset=+2s`，手动输入“本地 10 秒后”，第一次 `submit_order` 发生在目标本地时刻 ±100ms 内。
- [x] AC-2：`offset=-2s` 同样满足 AC-1。
- [x] AC-3：自动填入 `saleStart` 的场景不受 offset 转换影响，仍在 `saleStart` 触发。
- [x] AC-4：`target_server_ms` 与旧 `target_ms` 同时存在时，前者优先；只传旧字段仍能启动。
- [x] AC-5：`offsetMs` 超过 60 秒未更新时，前端在启动前调用 `/api/ntp`；刷新失败则阻止启动并提示。
- [x] AC-6：倒计时在引擎进入 `firing` 时归零（±200ms）；进度条不出现“倒计时还有 2 秒但已开抢”。
- [x] AC-7：目标早于服务器当前时间 60 秒以上时 `Engine.start` 返回明确错误；60 秒内允许立即开抢。
- [x] AC-8：README/界面不再出现“本机时区”与“服务器时间”自相矛盾；ADR 0005 已链接。

## 技术说明

- 前端可用 `dataset.targetSource = "manual" | "sale_start"` 或等价状态；`autofillTarget` 设置自动来源，用户输入/快捷按钮改为手动来源，解析新链接时重置。
- `collectCfg` 统一产出 `target_server_ms`；旧字段只在兼容路径使用。
- `Engine` 里建议提供 `target_server_ms` → 本地 deadline 的单一换算函数；`_sleep_until` 接受“服务器目标”或可重算的本地目标。
- `Task.public` 的 `fire_at` 保持服务器 epoch（timed），前端显示时用本地格式化；now/monitor 的现有语义保持不变。
- 需要同步修改 `web/app.js`、`web/index.html`、`core/engine.py` 与相关测试；ADR 0004 的冻结由 ADR 0005 修订。

## 依赖与风险

- 依赖：无。
- 风险：前端 offset 过期会导致手动时间偏差；AC-5 是硬要求。
- 风险：前后端必须作为同一个回滚单元；只回滚一端会重新引入偏移。
- 风险：`target_ms` 旧客户端的手动输入仍按旧语义（服务器 epoch），文档需说明。

## 验证方式

- 扩展 `tests/engine/test_engine_timing.py`：FakeClient/FakeTimeSync 设置 ±2s offset，断言第一次 `submit_order` 的假时钟时刻。
- 新增前端契约测试（可用静态检查或手工步骤）覆盖来源标记与倒计时公式。
- 运行全量 unittest；文档检查 README 与 ADR 0005。

## 实现记录

- 后端 `core/engine.py`：
  - `Engine.start` 接受 `target_server_ms`（优先）和旧 `target_ms`，归一化后写回 `target_ms` 兼容字段；
  - `Task.fire_at` 与 `_run_timed` 统一读服务器 epoch，等待前才 `to_local()`；
  - 新增 `_server_now_ms()`：本机时钟 + `TimeSync.offset`，启动校验使用服务器时基，60 秒内过去时间仍允许立即开抢；
  - now/monitor 保持原来的本机 `fire_at` 语义，并清掉调用方误传的 `target_server_ms`。
- 前端 `web/app.js`：
  - 用 `dataset.targetSource` 区分 `manual` / `sale_start`，自动填入同时保存原始 `targetServerMs`；
  - 手动输入和快捷按钮切到手动来源；解析新链接时重置来源；
  - `collectCfg` 只提交 `target_server_ms`：手动加 `offsetMs`，自动填入原样使用；
  - 倒计时/进度统一走 `serverNowMs() = Date.now() + offsetMs`；
  - 定时任务启动前调用 `ensureFreshTime()` 刷新 `/api/ntp`；用服务端 `age_s` 识别失败刷新，超过 60 秒且无新鲜 offset 时阻止启动。
- 文档：
  - README 时间基准段落改为“本机时间输入、内部服务器 epoch”，并链接 ADR 0005；
  - 覆盖页/倒计时提示同步更新。
- 测试：
  - 新增 `tests/engine/test_engine_time_base.py`：7 个用例覆盖 ±2s、saleStart、字段优先级、旧字段、60 秒校验；
  - 新增 `tests/service/test_web_time_contract.py`：11 个静态契约用例覆盖来源标记、`target_server_ms`、服务器时基倒计时、对时新鲜度和文档。
- 验证命令：
  - `python -m unittest tests.engine.test_engine_time_base -v` → 7 passed
  - `python -m unittest tests.service.test_web_time_contract -v` → 11 passed
  - `python -m unittest discover -s tests -t .` → 138 passed
  - `node --check web/app.js` → 通过
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。`/api/ntp` 刷新失败提示统一为“无法获取有效的服务器时间，请稍后重试”。
- 前端契约用静态检查覆盖（仓库无 JS 运行时、零第三方依赖）；真实浏览器行为仍需发布前手工冒烟。
