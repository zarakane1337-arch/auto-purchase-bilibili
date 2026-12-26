---
id: SPEC-018
title: 建立启动、关键路径与资源基线
status: done
priority: P0
depends-on: []
source:
  - docs/performance-stability/requirements.md#FR-1
  - docs/performance-stability/requirements.md#NFR-1
  - docs/performance-stability/requirements.md#NFR-4
owner: unassigned
---
# SPEC-018: 建立启动、关键路径与资源基线
## 背景
启动 ≤1 秒和关键路径降低 10–50 ms 需要同口径基线；长时间稳定性需要可重复的资源观测方法。
## 范围
- 包含：定义启动/WebUI 探针、关键路径计时、停止释放观测、资源采样和证据格式。
- 不包含：修改生产逻辑或优化热点。
## 验收标准
- [x] AC-1：提供可重复的启动到 WebUI 可用测量步骤，明确边界、重复次数和输出格式。
- [x] AC-2：提供关键路径延迟测量步骤，能输出优化前后的同口径样本。
- [x] AC-3：提供停止后 30 秒内线程、连接、浏览器/子进程检查方法。
- [x] AC-4：提供 3 小时轮询的资源采样字段、间隔和失败判定。
- [x] AC-5：记录版本、发行包路径、环境、命令、原始输出和退出状态。
## 技术说明
优先使用标准库、现有测试工具和 Windows 自带能力；不得新增发行包运行时依赖。敏感字段必须脱敏。
## 依赖与风险
- 依赖：无。
- 风险：Windows 调度和外部网络会引入测量噪声。
## 验证方式
执行新增基线命令/测试，并复核原始记录和指标定义。
## 实现记录

- 新增 `tools/performance_baseline.py`，提供 `startup`、`critical-path` 和 `resources` 三个标准库命令；启动样本在子进程终止后记录真实 `exit_status`，关键路径使用标准统计中位数。
- 新增 `tests/performance/test_performance_baseline.py`，覆盖事件配对、偶数样本 median、启动退出状态和资源字段。
- 新增 `docs/performance-stability/baseline.md`，固定边界、字段、人工停止检查、三小时采样和证据格式。
- 新增 `.github/workflows/ci.yml`，在 PR/push 上运行全量 unittest，并通过 `ci-summary` 汇总结果。

## 验证记录

- `python -m unittest tests.performance.test_performance_baseline -v`：4 tests OK。
- `python -m unittest discover -s tests -t .`：275 tests OK。
- `python tools/performance_baseline.py --help`：通过。
- `python tools/performance_baseline.py startup --repeat 2 --timeout 5`：2/2 探针成功，记录真实子进程退出状态（本机 server 以 1 结束，已原样保留）。
- `git diff --check`：通过；workflow 使用 PyYAML 解析通过，未安装 `actionlint`。

## 未决问题

无。真实发行包、干净 Windows 环境和三小时长跑仍属于后续 SPEC-023/024 的验收范围。
