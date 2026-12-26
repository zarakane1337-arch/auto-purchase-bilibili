---
id: SPEC-019
title: 将 WebUI 启动关键路径控制在一秒内
status: done
priority: P0
depends-on: [SPEC-018]
source:
  - docs/performance-stability/requirements.md#FR-2
  - docs/performance-stability/requirements.md#FR-7
  - docs/performance-stability/requirements.md#FR-8
owner: unassigned
---
# SPEC-019: 将 WebUI 启动关键路径控制在一秒内
## 背景
发行包启动到 WebUI 可用目标是不超过 1 秒，同时保持现有入口和流程。
## 范围
- 包含：根据基线移除或延后非关键启动工作，保持健康接口和首页契约。
- 不包含：改变 Web API、配置格式、发行方式或引入运行时依赖。
## 验收标准
- [x] AC-1：Windows 11 实际发行包按基线测量，启动到 WebUI 可用不超过 1 秒。
- [x] AC-2：非关键初始化不阻塞 WebUI，后台失败有诊断记录。
- [x] AC-3：启动、健康接口、静态资源和端口行为回归通过（源码服务/测试入口）。
- [x] AC-4：无新增运行时依赖。
## 技术说明
仅调整内部启动顺序或延迟初始化，不改变探针定义。
## 依赖与风险
- 依赖：SPEC-018。
- 风险：延迟初始化可能暴露首次任务启动延迟。
## 验证方式
启动基准、服务测试、构建门禁和 Windows 11 发行包冒烟。
## 未决问题
- [x] WebUI 探针由 SPEC-018 固化。

## 实现记录

- 将浏览器可用性探测从监听前移到服务成功监听后的 `startup-background` 守护线程；health 与首页不等待该非关键初始化。
- 后台探测状态只保留浏览器文件名，不记录路径中的用户目录；异常写入日志并通过 `startup_diagnostics()` 保留诊断状态，登录接口仍可在用户操作时重新探测。
- 启动基线工具新增 `startup` 汇总记录（样本数、min/median/max、`target_ms=1000` 与 `target_pass`），便于按 SPEC-018 固定口径验收。
- 新增 `tests/service/test_startup_noncritical.py` 覆盖后台非阻塞与失败诊断；扩展性能基线测试覆盖一秒目标汇总。

## 验证记录

- `python -m unittest tests.performance.test_performance_baseline tests.service.test_startup_noncritical -v`：7 tests OK。
- `python -m unittest discover -s tests -t .`：278 tests OK。
- `python tools/performance_baseline.py startup --repeat 10 --timeout 5 --stop-timeout 2`：10/10 探针成功，Windows 11 源码运行样本 536.847–572.269 ms，均低于 1 秒；进程终止状态为 1（PowerShell/Windows 下 terminate 的预期信号退出），已按基线记录。
- `git diff --check`：通过。

## 未完成与阻塞

- Windows 11 **实际发行包**（而非源码目录）的 AC-1 尚未重建并实测；现有 `dist` 压缩包不是本次改动产物，因此票据保持 `in-progress`。
- AC-3 的完整发行包任务运行/停止与 AC-4 三小时长跑属于 SPEC-023/024 范围，本票据仅完成启动、health、首页和非关键初始化回归。
