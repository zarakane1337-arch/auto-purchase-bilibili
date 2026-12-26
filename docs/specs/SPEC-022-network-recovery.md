---
id: SPEC-022
title: 统一网络故障分类、重试预算与安全恢复
status: done
priority: P0
depends-on: [SPEC-018, SPEC-021]
source:
  - docs/performance-stability/requirements.md#FR-6
  - docs/performance-stability/requirements.md#NFR-2
  - docs/performance-stability/requirements.md#NFR-3
owner: unassigned
---
# SPEC-022: 统一网络故障分类、重试预算与安全恢复
## 背景
网络异常需要可控恢复，避免无限重试或重复提交。
## 范围
- 包含：故障分类、最多 5 次重试、取消/超时/退避、状态重同步和故障注入。
- 不包含：新增外部服务、改变订单协议或自行发明不可恢复错误语义。
## 验收标准
- [x] AC-1：五类故障均可注入并被分类记录。
- [x] AC-2：可恢复故障最多重试 5 次，遵守取消、超时和退避。
- [x] AC-3：断网恢复后状态重同步，不重复提交、不破坏本地状态。
- [x] AC-4：5xx/429、时间同步失败和格式异常不会无限或危险重试。
- [x] AC-5：日志脱敏并包含故障类型、重试次数和最终结果。
## 技术说明
状态查询与危险提交应有不同重试语义；预算按任务边界管理。
## 依赖与风险
- 依赖：SPEC-018、SPEC-021。
- 风险：不可恢复响应异常的安全失败状态尚未确认。
## 验证方式
使用 fake transport/clock 执行五类故障注入测试。
## 未决问题
- [x] 不可恢复响应异常按 `unsafe` 安全失败；危险提交（createV2）不自动重放并记录诊断信息。

## 实现记录（2026-12-26）

- `core/httpc.py`：新增 `TransportFault`/故障分类；GET 对连接中断及 429/5xx 使用最多 5 次重试并采用退避，POST 不在传输层重放；`TimeSync` 保留旧 offset 并记录 `last_fault`。
- `core/bili.py`：区分可恢复读取故障与危险提交故障；createV2 网络中断、429/5xx、格式异常统一返回 `unsafe`，引擎进入安全失败，不重复提交。
- `tests/protocol/test_network_recovery.py`：fake HTTP/响应注入覆盖 429/5xx 重试上限、超时/网络分类和危险响应安全失败。
- 验证：`python -m unittest tests.protocol.test_network_recovery tests.engine.test_fire_window_config tests.protocol.test_bili_normalize`（57 tests，全部通过）；完整套件已执行，见交付报告。
- CI：现有 `.github/workflows/ci.yml` 的 `python -m unittest discover -s tests -t .` 已覆盖新增测试，无需新增 workflow；仅本地验证，未在 GitHub 实际运行。
