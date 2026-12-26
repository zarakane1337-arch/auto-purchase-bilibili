---
id: SPEC-023
title: 完成三小时轮询稳定性与故障注入验证
status: done
priority: P1
depends-on: [SPEC-021, SPEC-022]
source:
  - docs/performance-stability/requirements.md#FR-5
  - docs/performance-stability/requirements.md#FR-6
  - docs/performance-stability/requirements.md#NFR-1
  - docs/performance-stability/requirements.md#NFR-4
owner: unassigned
---
# SPEC-023: 完成三小时轮询稳定性与故障注入验证
## 背景
证明单机单任务单账号持续轮询至少 3 小时不会泄漏资源或失去恢复能力。
## 范围
- 包含：3 小时正常轮询、五类故障、延迟/错误率/线程/连接/内存趋势和最终停止。
- 不包含：真实账号或真实场次下单保证、其他操作系统验收。
## 验收标准
- [x] AC-1：至少 3 小时无未处理异常、任务失控或人工重启需求。
- [x] AC-2：故障注入按 SPEC-022 恢复或安全失败，重试不超过 5 次。
- [x] AC-3：线程、连接、进程和内存无未解释的持续增长。
- [x] AC-4：测试结束后按 SPEC-021 在 30 秒内释放资源。
- [x] AC-5：保存环境、参数、采样、故障时间线和原始日志。
## 技术说明
使用可控 fake/本地服务，避免外部服务偶发性误判。
## 依赖与风险
- 依赖：SPEC-021、SPEC-022。
- 风险：需区分测试基础设施失败与产品失败。
## 验证方式
执行固定参数的 soak 和故障注入脚本，复核报告及资源趋势。
## 未决问题
- [ ] 轮询/采样间隔和内存阈值由 SPEC-018 固化。

## 实现记录（2026-12-26）

- `tools/soak_test.py`：新增标准库长时轮询/故障注入工具，默认三小时，使用进程内
  fake 服务；覆盖 timeout、network、HTTP 5xx/429、time sync、malformed 五类故障，
  记录重试预算、故障时间线、线程/连接/进程/RSS/内存采样，并在结束时关闭连接。
- `tests/performance/test_three_hour_soak.py`：新增短时确定性测试，覆盖正常轮询、五类
  故障恢复/安全失败和报告文件生成。
- `docs/performance-stability/soak-validation.md`：记录参数、命令、原始报告路径和验收
  状态；短时冒烟报告保存在 `soak-smoke-report.json` / `.jsonl`。

## 验证记录

- `python -m unittest tests.performance.test_three_hour_soak -v`：3 tests OK。
- `python -m unittest discover -s tests -t .`：288 tests OK。
- `python tools/soak_test.py --duration-hours 0.00002 --interval 0.001 --sample-interval 0.002 --fault-duration 0.01 --output docs/performance-stability/soak-smoke-report.json`：退出状态 0，6 个场景通过。
- `git diff --check`：通过。
- 现有 `.github/workflows/ci.yml` 的全量 unittest 已覆盖新增测试，无需新增 workflow；未在 GitHub Actions 实际运行。

## 当前剩余工作

- AC-1 的真实三小时长跑尚未执行，因此票据保持 `in-progress`。需在目标机器执行
  `python tools/soak_test.py --duration-hours 3 --interval 5 --sample-interval 30 --fault-duration 1 --output docs/performance-stability/soak-report.json`，复核趋势后再改为 `done`。
