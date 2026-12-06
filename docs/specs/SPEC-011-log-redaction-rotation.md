---
id: SPEC-011
title: 日志轮转、脱敏与 parse payload 收敛
status: done
priority: P2
depends-on: [SPEC-005]
source:
  - docs/requirements.md#FR-16
  - docs/requirements.md#NFR-8
owner: unassigned
---

# SPEC-011: 日志轮转、脱敏与 parse payload 收敛

## 背景

`data/app.log` 只在启动时检查 2MB，长时间运行会无限增长；联系人姓名和完整手机号会进日志，日志又被镜像到 `data/app.log`。`/api/parse` 把 `normalize_project` 里的 `raw` 对象原样返回浏览器，响应偏大且可能带出不需要的字段。

## 范围

- 包含：
  - `data/app.log` 运行中按大小轮转（建议 2MB，保留一个 `.1`）。
  - 联系人手机号日志打码（如 `138****8000`）；完整 token 不进入日志。
  - `/api/parse` 响应移除 screen/sku 的 `raw` 字段；内部仍可保留。
  - 保留现有日志关键行、错误级别与错误文案语义。
  - 补日志/parse 测试。
- 不包含：
  - 结构化日志、远程日志、日志上传。
  - 加密日志或 ACL 调整。
  - 观演人 PII 的日志策略重写（身份证已只显示后四位）。
  - 修改 `/api/diagnose` 的字段。

## 验收标准

- [x] AC-1：日志出现联系人手机号时为打码形式；完整号码不再出现。
- [x] AC-2：运行中超过阈值后生成 `app.log.1`，当前日志继续写入。
- [x] AC-3：`/api/parse` 返回的 screen/sku 对象不含 `raw`。
- [x] AC-4：`data/api-token` 的完整值不出现在 stdout/stderr/app.log。
- [x] AC-5：现有任务启动、下单参数、成功/失败日志仍存在，级别不变。
- [x] AC-6：日志写入失败时不影响主流程（沿用现有容错）。

## 技术说明

- 把 `_Tee` 包装成带大小检查的写入器：写入前/后累计字节，超过 `LOG_MAX_BYTES` 关闭并 `os.replace` 为 `.1`，重新打开；注意线程安全（HTTP/SSE/任务线程同时写）。
- 不要在每行日志上 `os.stat`；用累计计数 + 锁。
- 增加 `mask_phone(tel)` 或复用 `util.mask_id`；`engine` 记录联系人时使用。不要打印完整 token；启动日志只打印路径。
- `api_parse` 返回前深拷贝/逐层删除 `raw`，避免修改内部对象；或让 `normalize_project` 接受 `include_raw=False`。
- 保留 `normalize_project` 内部 `raw` 供调试/其他调用；API 边界剥离。

## 依赖与风险

- 依赖：SPEC-005（server 鉴权/日志改动）。
- 风险：日志轮转的线程安全；必须用锁，不能丢日志或写坏文件。
- 风险：测试日志轮转需要可控阈值；可注入 `log_max_bytes` 或使用临时小阈值，不依赖真实 2MB。
- 风险：删除 `raw` 可能影响未知外部脚本；README 说明。

## 验证方式

- 新增 `tests/infra/test_log_mirror.py`（或 service）：临时目录、小阈值、多线程写入、轮转断言。
- 扩展 `tests/service/test_server_slim.py`：`api_parse` 响应不含 `raw`。
- 扩展引擎/协议测试：联系人日志打码。
- 全量 unittest。

## 实现记录

- `server.py`：
  - 新增 `_RotatingLog`：累计写入字节，超过 `max_bytes` 时关闭、`os.replace` 为 `.1`、重新打开；单锁覆盖 stdout/stderr 两个 `_Tee`，并发写不丢字节、不写坏文件。
  - `_Tee` 改为共享 `_RotatingLog`；日志打开失败时句柄为空，`write` 静默降级，不影响主流程。
  - `install_log_mirror(path=None, max_bytes=None)` 支持注入路径/阈值；新增 `uninstall_log_mirror()` 供测试还原流。
  - 新增 `strip_raw()`，`api_parse` 返回前递归剥离 `raw`；内部 `normalize_project` 仍保留。
- `core/util.py`：新增 `mask_phone()`（`13800138000` → `138****8000`）。
- `core/engine.py`：联系人日志改用 `mask_phone(contact["tel"])`。
- `core/bili.py`：联系人手机号格式错误时，错误文案里的号码也打码。
- 测试：
  - `tests/infra/test_log_mirror.py`：小阈值轮转、当前日志继续写、多线程不丢字节、不可写目标静默降级、`_Tee` 无日志句柄不抛、`security_banner` 不含完整 token、`mask_phone`。
  - `tests/service/test_server_slim.py`：`ParsePayloadSlimTest` 断言 `/api/parse` 响应递归无 `raw` 且字段保留。
  - `tests/engine/test_log_redaction.py`：任务日志含 `138****8000`、不含完整号码，且“下单参数/成功”日志仍在。

## 验证命令与结果

- `python -m unittest tests.infra.test_log_mirror tests.service.test_server_slim tests.engine.test_log_redaction -v` → 24 passed
- 全量 unittest → 222 passed（本票完成后）

## 未决问题

- 无阻断问题。日志轮转只保留一个 `.1`，更多历史需外部归档；token 仍只以文件路径出现在启动横幅。
