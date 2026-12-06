---
id: SPEC-006
title: 下单参数正确性与观演人查询收敛
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-6
  - docs/requirements.md#FR-8
  - docs/requirements.md#NFR-7
owner: unassigned
---

# SPEC-006: 下单参数正确性与观演人查询收敛

## 背景

`createV2` 顶层 `tel` 取第一位观演人的手机号，而联系人手机号只进入 `deliver_info`；第一位观演人没有手机号、仅填联系人号码时，顶层 `tel` 为空，可能触发 `209001 本项目需要联系人信息`。同时 `resolve_buyers` 对每位观演人都调用一次 `buyer_list`（6 人 = 6 次请求），且 `resolve_buyer` 把 `BiliError` 吞成空列表，登录失效会被误报成“实名信息不完整”。另外 prepare 没有返回 token 时仍会调用 createV2。

## 范围

- 包含：
  - 顶层 `tel` 使用 `deliver_info.tel`，无则回落第一位观演人。
  - `resolve_contact` 返回归一化手机号（去掉空格/横线）；打码仍拒绝。
  - `resolve_buyers` 只请求一次 `buyer/list`，结果传给每个 `resolve_buyer`。
  - `buyer_list` 的 `BiliError` 不吞，保留类别与文案。
  - prepare 成功但无 token 时不调用 createV2，返回 `OrderFailure("retry", ...)`。
  - 补协议线格式与请求次数测试。
- 不包含：
  - 观演人库批量写入、buyer/add。
  - 打码身份证匹配规则改动。
  - `pay` 结构或支付链接处理（归 SPEC-009）。
  - 真实账号验证。

## 验收标准

- [x] AC-1：第一位观演人 `tel` 为空、`addr_tel=138-0013-8000`；`deliver_info.tel` 与 createV2 顶层 `tel` 都是 `13800138000`。
- [x] AC-2：打码手机号（含 `*`）仍被拒绝，错误文案保持现有语义。
- [x] AC-3：3 位观演人时，假服务端 `buyer/list` 请求数为 1。
- [x] AC-4：`buyer/list` 返回 `-101` 时，任务失败信息包含登录失效/接口错误，而不是“实名信息不完整”。
- [x] AC-5：单个观演人找不到时，仍按现有规则报错/警告。
- [x] AC-6：prepare 返回 `{"errno":0,"data":{}}` 时，`createV2` 请求数为 0，返回 `OrderFailure.category == "retry"`。
- [x] AC-7：现有 `test_bili_submit.py` 的字段全集、字符串化、`+5000` 时间偏移、风控四键断言全绿。

## 技术说明

- `resolve_buyers` 先 `buyer_list(project_id)` 一次；`resolve_buyer(project_id, buyer, buyer_list=None)` 增加可选参数，保持旧调用兼容。
- 移除 `resolve_buyer` 里 `except BiliError: lst = []`；让错误上抛。若确实需要容错，只捕获“非认证/非网络”的特定情况，并在日志说明。
- `create_order` 使用 `deliver_info.get("tel") or first.get("tel") or ""`。
- `resolve_contact` 在返回前 `tel = tel.replace("-", "").replace(" ", "")`；校验仍用归一化值。
- `submit_order` 在 `prepare` 后检查 `token`；为空返回 `OrderFailure("retry", -1, "prepare 未返回 token")`。
- 注意 `build_deliver_info` 目前用 `buyer_info[0]`；确保传入的 buyer 含 name/tel，测试覆盖空 tel。

## 依赖与风险

- 依赖：无；与 SPEC-009 都改 `bili.py`，建议本票先合入。
- 风险：真实 buyer/list 在某些账号上可能返回打码值；本轮不改变 `nomask=1` 策略。
- 风险：`buyer_list` 失败时任务启动会直接失败，而不是继续用空信息；这是有意的诊断改进，需在错误文案中保留原始类别。

## 验证方式

- 扩展 `tests/protocol/test_bili_submit.py`：联系人 tel 覆盖、prepare 无 token、手机号归一化。
- 新增/扩展 `tests/protocol/test_bili_protocol.py`：buyer list 请求计数、-101 错误传播、3 位观演人。
- 全量 unittest。

## 实现记录

- `core/bili.py`：
  - `create_order` 顶层 `tel` 改为 `deliver_info.get("tel") or first.get("tel") or ""`，联系人手机号优先。
  - `resolve_contact` 在返回前统一去掉空格和横线，校验与返回值都使用归一化号码；打码值仍在归一化后拒绝。
  - `resolve_buyer(project_id, buyer, buyer_list=None)` 新增可选列表参数；不传时保持旧调用兼容。
  - `resolve_buyers` 先查一次 `buyer_list`，再把结果传给每位观演人；空列表不发起请求。
  - 移除 `resolve_buyer` 里吞 `BiliError` 的 `except`，登录失效等错误原样上抛。
  - `submit_order` 在 prepare 后校验 token，为空立即返回 `OrderFailure("retry", -1, "prepare 未返回 token")`，不调用 `create_order`。
- 测试：
  - `tests/protocol/test_bili_submit.py`：联系人 tel 覆盖空观演人 tel、打码手机号 buyer 失败、prepare 无 token 跳过 createV2。
  - `tests/protocol/test_bili_protocol.py`：3 位观演人仅 1 次 `buyer/list`、-101 错误传播、单个观演人缺身份仍按序号报错。
  - `tests/protocol/test_bili_normalize.py`：手机号归一化，更新旧的“保留分隔符”断言。
  - 新增 `tests/engine/test_buyer_lookup_failure.py`：任务失败信息为“接口错误：请先登录”，不是“实名信息不完整”。
- 验证命令：
  - `python -m unittest tests.protocol.test_bili_submit tests.protocol.test_bili_protocol tests.protocol.test_bili_normalize -v` → 76 passed
  - `python -m unittest tests.engine.test_buyer_lookup_failure -v` → 1 passed
  - `python -m unittest discover -s tests -t .` → 173 passed
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。真实账号的 `buyer/list` 仍可能返回打码值；本轮不改变 `nomask=1` 策略。
