---
id: SPEC-021
title: 实现任务停止后的有界收尾与资源释放
status: done
priority: P0
depends-on: [SPEC-018]
source:
  - docs/performance-stability/requirements.md#FR-4
  - docs/performance-stability/requirements.md#FR-5
  - docs/performance-stability/requirements.md#NFR-2
  - docs/performance-stability/requirements.md#NFR-4
owner: unassigned
---
# SPEC-021: 实现任务停止后的有界收尾与资源释放
## 背景
任务停止必须在 30 秒内释放线程、连接、浏览器/子进程等资源，并覆盖异常后的停止。
## 范围
- 包含：统一取消信号、收尾路径、超时等待、资源所有权和残留诊断。
- 不包含：改变业务时序或新增多任务/多账号能力。
## 验收标准
- [x] AC-1：正常停止后 30 秒内任务线程、连接和子进程释放，或记录残留资源。
- [x] AC-2：网络异常、超时和浏览器登录取消仍执行同一收尾路径。
- [x] AC-3：取消可传递到轮询、等待、网络请求和浏览器登录，不能无限阻塞。
- [x] AC-4：停止后不再发起新的危险提交，停止语义回归通过。
- [x] AC-5：连续启停无资源数量持续增长。
## 技术说明
创建资源的组件负责关闭；成功、取消和异常路径汇合到有界收尾逻辑。
## 依赖与风险
- 依赖：SPEC-018。
- 风险：浏览器进程可能不受主线程直接控制。
## 验证方式
生命周期测试、浏览器取消测试和 Windows 11 发行包停止冒烟。
## 未决问题
- [x] 30 秒超时后的残留资源用户可见状态需确认：任务 `public()` 暴露
  `cleanup_done` 与 `residual_resources`，并通过事件日志提示残留线程。

## 实现记录
- `core/engine.py`：任务统一收尾、30 秒有界停止、可取消预热线程跟踪、残留资源诊断；停止前复查锁/截止时间语义保持不变。
- `core/httpc.py`：跟踪在途连接，`close_all()` 同时关闭空闲与活动连接；预热支持取消事件。
- `core/bili.py`：新增 `close_all()`，由任务停止路径统一调用各 HTTP 连接池清理。
- `core/browser_login.py`：取消等待改为可中断事件等待，并对浏览器登录线程做有界 join。
- `tests/engine/test_bounded_shutdown.py`：覆盖预热取消、30 秒门限、连续启停无活动线程。

## 验证记录
- `python -m unittest tests.engine.test_bounded_shutdown tests.engine.test_stop_semantics tests.service.test_browser_login -v`：17 tests OK。
- `python -m unittest discover -s tests -t .`：282 tests OK。
- `git diff --check`：通过。
- 未在 GitHub Actions 实际运行；现有 `.github/workflows/ci.yml` 已运行全量 unittest，未新增 workflow。

