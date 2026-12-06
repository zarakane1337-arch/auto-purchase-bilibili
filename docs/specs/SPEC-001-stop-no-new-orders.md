---
id: SPEC-001
title: 停止后不再发起新下单
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-1
  - docs/requirements.md#FR-10
  - docs/requirements.md#FR-12
  - docs/requirements.md#NFR-5
  - docs/requirements.md#NFR-6
owner: unassigned
---

# SPEC-001: 停止后不再发起新下单

## 背景

`core/engine.py` 的 worker 在获得 `order_lock` 后只检查 `winner` 和 `fatal`，没有检查 `stop_flag` 与 deadline。用户在第一个请求在途时点“停止”，排队等锁的 worker 仍会在锁释放后发出第二次 `submit_order`；实测 `concurrency=2` 时计数从 1 变成 2，最终状态却是 `stopped`。另外，粗睡、风控退避和蹲票轮询在睡眠期间不检查停止标志，停止最多要等 8–10 秒才生效。FR-12 要求保留 `single_order` 串行现状，并把这个语义写进文档。

## 范围

- 包含：
  - `_fire` 的 worker 在锁内检查停止标志与 deadline。
  - 停止后不再发起新的 `submit_order`；在途请求允许自然返回。
  - 在途成功仍按 `success` 收尾并保留订单号/支付链接。
  - 粗睡、退避、蹲票轮询改为可中断等待，停止 200ms 内生效。
  - 补 `single_order` / `concurrency` 的文档说明与回归测试。
- 不包含：
  - 把 `prepare` 并行化、把 `commit` 串行化的结构改造。
  - 强制断开在途 HTTP 连接。
  - `pay` 移出 `submit_order`（保留现状，接受 success 展示可能延迟）。
  - 任务持久化、多任务并发。

## 验收标准

- [x] AC-1：`concurrency=2`、`single_order=true`，第一个 `submit_order` 被阻塞时调用 `stop`，放行后 `submit_order` 调用次数仍为 1，任务终态为 `stopped`。
- [x] AC-2：同一场景下让在途请求在 `stop` 后返回 `OrderSuccess`，任务终态为 `success`，订单号与支付链接保留。
- [x] AC-3：worker 等待 `order_lock` 跨过本轮 deadline 后，不再发出 `submit_order`。
- [x] AC-4：8 秒粗睡或 10 秒风控退避期间调用 `stop`，任务在 200ms 内进入 `stopped`。
- [x] AC-5：README/UI 不再暗示 `single_order=true` 时会“多线程同时 createV2”；明确 `concurrency` 在默认模式下不会并行下单。
- [x] AC-6：新增用例不依赖真实 sleep 放大窗口，使用假时钟或事件握手。

## 技术说明

- `blocked` 判定至少包含：`winner.is_set()`、`fatal.is_set()`、`task.stop_flag.is_set()`、`self.clock.now() > deadline`。
- 在 `order_lock.acquire()` 之后、`submit_order` 之前重新判定；不要在释放锁后才置 winner。
- 为 Clock 增加可中断等待能力，或在生产路径使用 `stop_flag.wait(timeout)` 分片；假时钟记录等待并推进虚拟时间。
- 保留 `single_order` 默认 `true`；`single_order=false` 不在 UI 暴露，文档标注可能产生多张订单。
- 现有 `tests/engine/test_single_order_race.py`、`test_engine_behavior.py` 的停止用例作为回归基础。

## 依赖与风险

- 依赖：无。
- 风险：改变 sleep 方式可能影响秒边界等待测试；必须保持粗睡→细睡→自旋的时序断言。
- 风险：在途成功与 stopped 的优先级必须明确为“成功优先”，避免用户看不到已生成的订单。

## 验证方式

- 新增 `tests/engine/test_stop_semantics.py`（名称可调整）覆盖 AC-1～AC-4。
- 运行 `python -m unittest discover -s tests -t .`，现有全部用例全绿。
- 文档检查：README 参数表与 `single_order` 说明。

## 实现记录

- 修改 `core/engine.py`：
  - `SystemClock.sleep` 接受可选 `stop_event`，用 `Event.wait` 代替 `time.sleep`；
  - 新增 `Engine._sleep`，粗睡/细睡/退避/蹲票轮询统一走可中断等待；
  - `_fire` 在获得 `order_lock` 后复查 `winner/fatal/stop_flag/deadline`；
  - 新增可选 `order_lock_factory`，仅用于确定性测试排队 worker。
- 修改 `tests/support/fake_clock.py`：`sleep` 增加可选 `stop_event` 参数，保持与生产时钟签名一致。
- 新增 `tests/engine/test_stop_semantics.py`：6 个用例覆盖 AC-1～AC-4、AC-6。
- 修改 `README.md` 与 `web/index.html`：明确 `single_order=true` 时 `submit_order` 串行，`concurrency` 不会并行 createV2。
- 验证命令：
  - `python -m unittest tests.engine.test_stop_semantics -v` → 6 passed
  - `python -m unittest discover -s tests -t .` → 120 passed（含新增 6 个）
- 未创建提交/PR；工作区改动待用户决定是否提交。

## 未决问题

- 无阻断问题。
