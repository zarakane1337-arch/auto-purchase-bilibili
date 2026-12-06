---
id: SPEC-008
title: 传输超时、keep-alive 与对时预算
status: done
priority: P1
depends-on: [SPEC-002]
source:
  - docs/requirements.md#FR-9
  - docs/requirements.md#FR-10
  - docs/requirements.md#NFR-6
owner: unassigned
---

# SPEC-008: 传输超时、keep-alive 与对时预算

## 背景

`HostClient.request` 的 per-request timeout 只修改 `conn.timeout`，在池化连接上不会改变 socket 超时；实测 0.2s 超时请求一个延迟 1s 的接口花了 1.00s。池中空闲连接被服务端关闭后，第一次 GET 会失败，没有安全重试。`TimeSync.sync` 串行 6 轮、每轮 5s 超时，最坏 30s 才返回；等待期间补对时只更新 offset，不重算本地 deadline。停止响应归 SPEC-001，本票只处理传输与对时。

## 范围

- 包含：
  - per-request timeout 真正下传到 socket，并在归还连接前恢复默认。
  - 池化连接 GET 遇到 `RemoteDisconnected`/`BrokenPipe`/`ConnectionReset` 时安全重试一次。
  - POST 不在传输层自动重试。
  - `TimeSync.sync` 总预算 8s；超时用已有 offset 返回。
  - offset 新鲜（`age <= 60s`）时任务启动可复用，不必强制 6 轮。
  - 等待期间补对时改变 offset 时，重算本地开抢 deadline。
  - 补本地桩测试。
- 不包含：
  - 改变秒边界 offset 算法或 RTT 统计。
  - 并行 NTP 探测（可后续优化）。
  - 停止响应/可中断 sleep（SPEC-001）。
  - 真实站点网络验证。

## 验收标准

- [x] AC-1：池化连接上，服务端延迟 1s、请求 timeout=0.2s，请求在 0.5s 内抛错。
- [x] AC-2：超时后下一次正常请求成功，池中不残留坏连接。
- [x] AC-3：服务端在第一次 GET 后关闭连接，第二次 GET 自动重试并成功；服务端收到 2 次请求。
- [x] AC-4：POST 遇到连接关闭只发 1 次，不在传输层自动重试。
- [x] AC-5：假探针全部慢 5s 时，`sync` 在 8s 内返回。
- [x] AC-6：假时钟等待 60s，期间 offset 变化，第一次 `submit_order` 仍落在新的目标本地时刻 ±100ms。
- [x] AC-7：对时失败时保留旧 offset；不抛异常打断任务启动。
- [x] AC-8：现有 keep-alive、错误传播、超时、对时用例全绿。

## 技术说明

- `request` 获取连接后：`if timeout is not None and conn.sock: conn.sock.settimeout(timeout)`；`finally` 中恢复 `self.timeout`（或丢弃连接）。
- 重试只包裹 `conn.request/getresponse` 的连接级异常；GET 且未收到响应时重试一次；POST 直接抛出/返回失败。
- `prewarm` 并行属于 SPEC-003；本票只保证 `request` 语义。
- `TimeSync.sync` 增加 `deadline` 参数/常量；每轮检查剩余时间；总超时后返回旧 offset。
- `Engine._run` 可在 `ts.age() <= 60` 时跳过 6 轮（或只跑 1 轮）；`_sleep_until` 接受服务器目标并在每轮用 `to_local` 重算。
- 保持 `TimeSync.offset` 读侧无锁的现状；写入仍在 `_lock` 内。

## 依赖与风险

- 依赖：SPEC-002（服务器 target 与 resync 重算）。
- 风险：重试可能让服务端收到重复 GET；只允许幂等 GET，POST 禁止。
- 风险：socket timeout 恢复不当会污染池；必须在 `finally` 恢复。
- 风险：减少对时轮数可能降低精度；AC-6/现有 RTT 断言必须保持。

## 验证方式

- 扩展 `tests/protocol/test_transport.py`：池化 timeout、GET 重试、POST 不重试。
- 扩展 `tests/protocol/test_time_sync.py`：总预算、旧 offset 保留、新鲜复用。
- 扩展 `tests/engine/test_engine_timing.py`：resync 后 deadline 重算。
- 全量 unittest。

## 实现记录

- `core/httpc.py`：
  - 新增 `_apply_timeout` / `_restore_timeout`：per-request timeout 直接 `conn.sock.settimeout()`，归还连接前恢复 `self.timeout`，短超时不会泄漏给下一个请求。
  - `request` 对 GET 的连接级异常（`RemoteDisconnected`/`BrokenPipeError`/`ConnectionResetError`/Windows `ConnectionAbortedError`）在未拿到响应时重连重试一次；POST 的 `attempts=1`，永不在传输层重试。
  - `TimeSync.sync(rounds, budget=None)` 使用单调时钟的 8s 总预算（`SYNC_BUDGET_S`），每轮超时取 `min(5s, 剩余预算)`；预算耗尽保留旧 offset 返回。
  - 新增 `TimeSync.is_fresh()` 与 `SYNC_FRESH_S=60`。
- `core/engine.py`：
  - 启动对时：`_startup_sync_rounds` 在 `age() <= 60s` 时只做 1 轮轻校准，否则 6 轮；没有 `age()` 的假实现保持 6 轮。
  - `_sleep_until` 改为接收服务器 epoch，每轮用 `to_local` 重算本机 deadline；每 45s（`RESYNC_INTERVAL_S`）补一次 3 轮对时，且只睡到最近的补对时检查点，避免一觉越过新 deadline。
  - 预热等待与开抢等待都传入服务器目标；预热截止前用新 offset 重算 `fire_local`。
- 测试支撑：
  - `tests/support/fake_show_server.py` 新增 `close_after_response`（响应后静默断链，用于模拟池中死连接），并静音客户端断开导致的 `ConnectionError`，避免测试输出噪声。
- 新增/扩展测试：
  - `tests/protocol/test_transport.py`：`PerRequestTimeoutTest`、`GetRetryTest`（GET 重试、POST 不重试）。
  - `tests/protocol/test_time_sync.py`：`SyncBudgetTest`（8s 预算 + 旧 offset）、`FreshnessTest`（60s 阈值）。
  - `tests/engine/test_sync_reuse.py`：新鲜 offset 只 1 轮、过期 offset 6 轮。
  - `tests/engine/test_resync_deadline.py`：等待中 offset 变化后首次 `submit_order` 落在新目标 ±100ms；稳定 offset 不改变原目标。

## 验证方式结果

- `python -m unittest tests.protocol.test_transport tests.protocol.test_time_sync tests.engine.test_sync_reuse tests.engine.test_resync_deadline -v` → 22 passed
- `python -m unittest discover -s tests -t .` → 201 passed（约 31s）
- `git diff --check` → 通过（仅 CRLF/LF 提示）
- 未执行真实站点网络验证（票据明确不包含）。

## 未决问题

- 无阻断问题。Windows 上服务端静默断链表现为 `ConnectionAbortedError`（WinError 10053），已与票据列出的三类异常一起纳入重试范围；POSIX 下仍以 `RemoteDisconnected`/`BrokenPipe`/`ConnectionReset` 为主。
- `sync` 的 8s 预算依赖底层 client 尊重传入 timeout；真实 `HostClient` 已通过 socket 超时保证，假探针测试也按该语义实现。
