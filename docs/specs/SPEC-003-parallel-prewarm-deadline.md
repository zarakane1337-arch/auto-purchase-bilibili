---
id: SPEC-003
title: 并行预热并在开抢前截止
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-3
  - docs/requirements.md#NFR-6
owner: unassigned
---

# SPEC-003: 并行预热并在开抢前截止

## 背景

`HostClient.prewarm` 串行建立 `concurrency * 3` 条连接，每条都发完整 GET 并读详情页；`_run_timed` 在 `fire - lead_ms`（默认 1.5s）才开始预热，网络稍慢就会跨过开抢时刻。`_run_now` 也是先串行预热再发第一单，等于在“立刻开抢”模式下主动增加延迟。需求要求并行预热、`fire-100ms` 截止、剩余不足 200ms 跳过，并让 now 模式不阻塞首单。

## 范围

- 包含：
  - `HostClient.prewarm` 支持并行、最大并发、截止时间、轻量请求。
  - `_run_timed` 在 `fire - lead_ms` 启动预热，`fire - 100ms` 截止；不足 200ms 跳过。
  - `_run_now` 先发第一单，预热在后台进行。
  - `lead_ms=0` 不预热。
  - 预热跳过/未完成写明确日志。
  - 补慢预热回归用例。
- 不包含：
  - 删除预热功能或改 TLS/连接池实现。
  - 调整 `pool_size`、DNS 缓存策略。
  - 真实网络性能测试。
  - 改变连接复用语义。

## 验收标准

- [x] AC-1：假 `prewarm` 每次耗时 5s、目标 2s 后，任务仍在目标 ±100ms 开抢，日志记录“预热跳过/未完成”。
- [x] AC-2：`now` 模式第一次 `submit_order` 发生在预热完成之前（事件握手验证）。
- [x] AC-3：`lead_ms=0` 时 `show.prewarm` 调用次数为 0。
- [x] AC-4：并行预热的同时连接数不超过 `concurrency * 3`。
- [x] AC-5：预热使用 HEAD 或小接口，不拉整页 HTML；失败只 warn，不影响开抢。
- [x] AC-6：现有连接复用、错误传播、超时测试仍全绿。

## 技术说明

- 给 `prewarm` 增加 `deadline`（本机 epoch）和 `max_parallel` 参数；用守护线程或受控线程池，未完成连接可关闭/丢弃。
- `_run_timed` 传入 `fire_local - 0.1`；启动前判断剩余时间，`< 0.2s` 直接跳过。
- `_run_now` 用后台线程预热；确保异常被捕获、不产生未处理线程异常。
- 轻量路径可用 `HEAD /` 或小体积 API；仍要完成 TLS 握手并保留 keep-alive 连接。
- 预热日志包含成功数/目标数/是否跳过；不打印 Cookie。

## 依赖与风险

- 依赖：无硬依赖；与 SPEC-002 都改 `_run_timed`，建议 SPEC-002 先合入以减少冲突。
- 风险：并行预热可能增加瞬时连接/CPU；必须限制并发并设截止。
- 风险：now 模式后台线程若持有共享连接池锁，可能影响首单；预热应尽量使用独立连接。
- 风险：提前关闭未完成连接可能触发异常日志；需静默处理。

## 验证方式

- 新增 `tests/engine/test_prewarm_deadline.py`（名称可调整）：FakeShow 记录调用、模拟慢预热；断言开抢时刻与调用次数。
- 扩展 `tests/protocol/test_transport.py`：并行预热并发上限、HEAD/小接口、错误不影响计数。
- 全量 unittest。

## 实现记录

- `core/httpc.py`：
  - `HostClient.prewarm(count, path="/", deadline=None, max_parallel=None)` 改为并行协调器；
  - 使用 `HEAD`，不再拉整页 HTML；
  - 守护线程 worker + 共享截止时间；到点设置取消标志并关闭在途连接；
  - 失败只影响成功计数，不向上抛；返回截止前成功预热条数。
- `core/engine.py`：
  - 定时模式在 `fire - lead_ms` 启动预热，传入 `deadline=fire_local - 0.1`、`max_parallel=concurrency*3`、`path="/"`；
  - `lead_ms=0` 或距开抢不足 200ms 时跳过预热并写日志；
  - 预热不足目标数时记录“截止前未完成或失败”，异常只 warn；
  - now 模式先启动后台守护线程预热，再立即 `_fire`，首单不等待预热完成。
- 测试：
  - 新增 `tests/engine/test_prewarm_deadline.py`：5 个用例覆盖慢预热、now 首单优先、lead=0、参数/截止点、异常降级；
  - 扩展 `tests/protocol/test_transport.py`：5 个用例覆盖 HEAD、并行上限、截止放弃、过期截止、连接失败；
  - `FakeShowServer` 支持 HEAD、响应延迟、活跃连接/在途请求统计；`FakeShow` 支持慢预热 hook 与事件门闩。
- 文档：README 预热说明更新为并行、HEAD、开抢前 100ms 截止、now 后台预热。
- 验证命令：
  - `python -m unittest tests.engine.test_prewarm_deadline -v` → 5 passed
  - `python -m unittest tests.protocol.test_transport -v` → 9 passed（含新增 5 个）
  - `python -m unittest discover -s tests -t .` → 148 passed
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。真实 `show.bilibili.com` 对 `HEAD /` 的响应未做线上验证；若服务端返回非 keep-alive，预热只影响成功计数，不影响开抢。发布前可用真实站点做一次手工检查。
