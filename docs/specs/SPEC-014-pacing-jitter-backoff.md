---
id: SPEC-014
title: 请求节奏抖动与风控退避保持
status: done
priority: P2
depends-on: []
source:
  - docs/requirements/anti-detection.md#FR-3
  - docs/requirements/anti-detection.md#FR-4
  - docs/requirements/anti-detection.md#NFR-2
owner: unassigned
---

# SPEC-014: 请求节奏抖动与风控退避保持

## 背景

`core/engine.py` 现在：重试间隔下限 50ms、蹲票轮询恒定 800ms、全程无抖动；风控类别已有指数退避（1s→2s→4s→8s→10s 封顶）。「匀速 + 毫秒级齐发」是明显的机器特征。本票给重试/轮询/打点加随机抖动，同时保住退避不被回退成硬刷。

## 范围

- 包含：
  - 重试间隔、蹲票轮询间隔、预热/开抢打点引入随机抖动（建议 ±20%–40%，默认见需求 §10）。
  - 重试默认间隔提高（建议 200–500ms），下限仍维持 50ms。
  - 风控类别指数退避保持不变。
- 不包含：
  - 改变开抢时刻计算与对时算法。
  - 改变并发上限语义、`fire_seconds`/`max_seconds` 语义。
  - 传输层拟真（SPEC-013）。

## 验收标准

- [x] AC-1：同一配置下连续 N 次重试/轮询的间隔标准差 > 0，且落在配置区间内。
- [x] AC-2：相同参数运行两次，产生的时间序列不相同（证明不是匀速）。
- [x] AC-3：连续多次风控响应时，间隔单调增大且封顶 10s（扩展或复用退避用例）。
- [x] AC-4：现有 timing / 退避用例全绿。

## 技术说明

- 随机源做成可注入，假时钟下可对区间做确定性断言。
- 默认值放配置，并同步 README 参数表与前端提示。
- 抖动只作用于重试/轮询/预热打点；开抢瞬间只加极小抖动，避免错过窗口。

## 依赖与风险

- 依赖：无。建议排在 SPEC-013 之后，减少对 `_run_timed` 同类代码的冲突。
- 风险：抖动幅度过大可能错过开抢窗口或拖长退避；需用区间上限约束。
- 风险：把抖动画进开抢关键路径会破坏现有 ±100ms 时延指标（NFR-2），必须隔离。

## 验证方式

- `tests/engine` 新增间隔分布用例 + 退避序列用例。
- 全量 `python -m unittest discover -s tests -t .`。

## 实现记录

- `core/engine.py`：
  - 新增 `DEFAULT_JITTER = 0.3`、`DEFAULT_RETRY_MS = 250`、`MIN_RETRY_MS = 50`、`FIRE_JITTER_MAX_S = 0.05` 与 `Engine._jitter(seconds, ratio)` / `_fire_jitter(ratio)`（`ratio<=0` 原样返回或零偏移）；`Engine.__init__` 增加可选 `rng` 注入，测试可固定种子。
  - `start()` 读取 `cfg["jitter"]`，`clamp` 到 `[0, 0.9]`，默认 `DEFAULT_JITTER`。
  - 缺省 `retry_ms` 改为 250；低于 50ms 仍钳制并记 warn；实际重试等待在抖动后再钳到不低于 50ms。
  - `_run_monitor`：三处轮询 `self._sleep(task, interval)` 改为 `self._jitter(interval, ratio)`；启动日志标注抖动幅度。
  - `_fire`：普通重试延迟经 `_jitter` 后钳到 `MIN_RETRY_S` 以上；风控类别（`is_backoff`）保持确定性指数退避，不加抖动。
  - `core/bili.py` 的风控特征补入 `接口繁忙`、`超限`，这些文案归入 `risk` 并走指数退避。
  - `_run_timed`：预热提前量经 `_jitter`（默认 1.5s×±30%）；开抢目标加 ±`FIRE_JITTER_MAX_S × ratio` 的极小偏移（默认不超过 ±15ms，仍落在现有 ±100ms 精度契约内）。预热仍在名义目标前 100ms 截止；`jitter=0` 时预热与开抢均精确。
- `tests/engine/test_engine_timing.py`：把两处「精确间隔」断言（0.8 / 0.05）改为「落在 ±30% 区间」断言。
- 新增 `tests/engine/test_pacing_jitter.py`：重试抖动、轮询抖动、预热/开抢打点抖动、退避确定性（1/2/4/8/10）、`jitter=0` 精确、不同种子序列不同、默认 250ms、最坏抖动仍不低于 50ms。
- `web/index.html` / `web/app.js` / `README.md`：默认重试间隔改为 250ms，参数表补齐 `jitter`。

## 验证方式结果

- `python -m unittest tests.engine.test_pacing_jitter tests.protocol.test_click_position tests.protocol.test_header_profile` → 24 passed
- `python -m unittest discover -s tests -t .` → 249 passed（约 37s）

## 未决问题

- [x] 抖动幅度默认 ±30%（可配置），预热提前量同幅度；开抢瞬间限制在 ±15ms 默认预算内，并保留 ±100ms 精度契约。
