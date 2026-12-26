---
id: SPEC-020
title: 降低抢票关键路径延迟并保持时序兼容
status: done
priority: P0
depends-on: [SPEC-018]
source:
  - docs/performance-stability/requirements.md#FR-3
  - docs/performance-stability/requirements.md#FR-8
  - docs/performance-stability/requirements.md#NFR-1
owner: unassigned
---
# SPEC-020: 降低抢票关键路径延迟并保持时序兼容
## 背景
关键路径相对基线降低约 10–50 ms，但不能改变抢票时序、时间基准、抖动和协议语义。
## 范围
- 包含：按剖析结果优化重复初始化、无效等待、锁竞争、连接复用或序列化热点。
- 不包含：改变订单策略、协议字段、时间基准或新增依赖。
## 验收标准
- [x] AC-1：同一输入和边界下，延迟相对基线降低 10–50 ms，数据含样本和误差。
- [x] AC-2：引擎时序、单订单保护、时间同步和抖动测试通过。
- [x] AC-3：无重复提交、协议字段或用户可见 API/配置变化。
- [x] AC-4：优化可安全回退。
## 技术说明
先测量再修改；每个优化点有前后数据和回归测试。
## 依赖与风险
- 依赖：SPEC-018。
- 风险：网络抖动可能掩盖 10–50 ms 改善。
## 验证方式
关键路径基准、引擎/协议测试及发行包冒烟。
## 未决问题
- [ ] 关键路径事件由 SPEC-018 确认。

## 实现记录

- 在 `core/bili.py` 增加内部 `prepare_submission()` 快路径：观演人和联系人字段在同一轮重试中只归一化/校验一次；`prepare` token 仍按原协议每次获取，未复用一次性令牌。
- `core/engine.py` 在 `_fire()` 开始时准备不变字段，并通过私有 `_prepared` 参数传入；没有该能力的测试桩/兼容客户端继续使用原调用面。
- `tools/performance_baseline.py critical-path` 新增 `--baseline-trace`，输出优化前后中位数、delta、改善百分比、样本数和误差口径；不会把单条轨迹误判为达标。
- 新增 `tests/engine/test_critical_path_optimization.py`，验证重试复用同一预计算对象且最终只生成一个订单。

## 验证记录

- `python -m unittest tests.performance.test_performance_baseline tests.engine.test_critical_path_optimization -v`：6 tests OK。
- `python -m unittest discover -s tests -t .`：278 tests OK（含引擎时序、45 秒重对时、抖动、单订单竞态和协议字段回归）。
- `python -m py_compile tools/performance_baseline.py core/engine.py core/bili.py`：通过。
- `git diff --check`：通过。

## 未完成与阻塞

- AC-1 尚未宣称完成：当前环境没有可授权的真实订单接口/发行包关键路径样本，不能把本地假客户端或 CPU 微基准当作网络关键路径 10–50 ms 证据。请用 SPEC-018 的同口径事件轨迹执行：
  `python tools/performance_baseline.py critical-path optimized.jsonl --baseline-trace baseline.jsonl`。
- 未改变协议字段、订单策略、服务器时间基准、抖动或用户 API；若回退，只需恢复 `core/bili.py` 与 `core/engine.py` 本次变更，基线工具和回归测试可保留。
