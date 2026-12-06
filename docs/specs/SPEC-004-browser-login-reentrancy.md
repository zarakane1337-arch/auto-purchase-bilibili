---
id: SPEC-004
title: 一键登录可重复启动与正确取消
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-4
  - docs/requirements.md#NFR-5
owner: unassigned
---

# SPEC-004: 一键登录可重复启动与正确取消

## 背景

`BrowserLogin` 使用非重入的 `threading.Lock`；`start()` 在持锁时调用 `status()`，而 `status()` 再次获取同一把锁。登录线程存活时第二次 `POST /api/login/browser` 会永久挂起（已用假线程复现）。此外 `cancel()` 设置 `idle` 后，`_run` 的异常处理可能把状态改回 `error`。

## 范围

- 包含：
  - 登录线程存活时重复 `start()` 返回当前状态，不阻塞。
  - `cancel()` 后状态保持 `idle`，`_run` 不得覆盖。
  - 取消后可再次启动。
  - 补并发启动/取消测试。
- 不包含：
  - 改造 CDP/WebSocket 协议。
  - 多浏览器并发登录。
  - 浏览器进程清理策略重写。
  - 登录超时时间调整。

## 验收标准

- [x] AC-1：用假线程设置 `is_alive() == True`，`start()` 在 100ms 内返回，不挂起。
- [x] AC-2：`cancel()` 后 `status()["state"] == "idle"`；线程退出后仍为 `idle`。
- [x] AC-3：`cancel()` 后再次 `start()` 能进入 `launching/waiting`。
- [x] AC-4：现有浏览器登录成功/失败/恢复旧 Cookie 的测试或行为不变。
- [x] AC-5：新增用例不启动真实浏览器、不访问网络。

## 技术说明

- 把 `_lock` 改为 `RLock`，或在 `start()` 中先释放锁再调用 `status()`；优先最小改动 + 清晰注释。
- `_run` 捕获异常时检查 `_stop.is_set()`：已取消则保持 `idle`，不要写 `error`。
- `cancel()` 与 `_launch` 的 `_proc` 读写加锁或使用局部变量，避免竞态。
- 不改 `_collect`、CDP 调用、Cookie 校验与恢复逻辑。

## 依赖与风险

- 依赖：无。
- 风险：`RLock` 会让 `status()` 在锁内可见，需确认没有其他长操作在锁内。
- 风险：取消与浏览器进程退出的时序；测试用假进程/假线程，不依赖真实 Chrome。

## 验证方式

- 新增 `tests/service/test_browser_login.py`（或 `tests/infra/`）：假 client/bus、假 `_thread`、假 `_launch`。
- 运行全量 unittest；手工检查一键登录仍能启动/取消（可选，不联网）。

## 实现记录

- `core/browser_login.py`：
  - `_lock` 改为 `RLock`，`start()` 在锁内调用 `status()` 不再自锁死。
  - 每轮登录创建独立 `stop` 事件并传给 `_run/_launch/_read_port/_pick_target/_finish`，取消后重启不会被旧的 `clear()` 复活。
  - 新增 `_set_state()` / `_set_proc()`：旧线程或已取消线程不能覆盖新状态、不能误杀新一轮浏览器进程。
  - `cancel()` 先在锁内切成 `idle`，再关闭进程；`_run` 捕获“已取消”时不写 `error`。
  - 浏览器进程关闭、登录超时、Cookie 校验失败等错误路径统一走 `_set_state()`，取消后保持 `idle`。
- 测试：
  - 新增 `tests/service/test_browser_login.py`：6 个用例覆盖重复启动、取消后迟到错误、取消后重启、旧线程不可覆盖、登录成功、校验失败恢复旧 Cookie、取消后跳过校验。
  - 全部使用假线程/假 `_launch`/假 client，不启动浏览器、不访问网络。
- 验证命令：
  - `python -m unittest tests.service.test_browser_login -v` → 6 passed
  - `python -m unittest discover -s tests -t .` → 154 passed
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。真实浏览器启动/取消未在本轮自动化中验证；发布前建议手工点一次「一键打开浏览器登录」冒烟。
