---
id: SPEC-013
title: 传输层拟真：Chrome TLS/HTTP2 与头部/版本对齐
status: superseded
priority: P1
depends-on: []
source:
  - docs/requirements/anti-detection.md#FR-1
  - docs/requirements/anti-detection.md#FR-2
  - docs/requirements/anti-detection.md#NFR-1
  - docs/requirements/anti-detection.md#NFR-2
  - docs/requirements/anti-detection.md#NFR-5
  - docs/requirements/anti-detection.md#NFR-6
  - docs/adr/0008-anti-detection-hardening.md
owner: unassigned
---

# SPEC-013: 传输层拟真：Chrome TLS/HTTP2 与头部/版本对齐

> **已作废（v2，2026-12-06）**：改为纯标准库，`ssl`/`http.client` 无法伪造 Chrome TLS/HTTP2（见 ADR 0009）。标准库可行的头画像子集由 **SPEC-017** 承接。本票不再实现。

## 背景

`core/httpc.py` 当前用标准库 `http.client` + `ssl.create_default_context()`，TLS 是 OpenSSL 指纹、只有 HTTP/1.1，头部也缺 `sec-ch-*` 等 Chrome 必带项；而登录态是从真实 Chrome 抓的（`buvid_fp` 等），身份自相矛盾。ADR 0008 决定为降低「被判定为抢票机器人」的概率，在传输层引入 `curl_cffi` 做拟真。本票只做传输层与头部/版本一致性，不改下单协议字段、不改引擎节奏。

## 范围

- 包含：
  - 新增/改造传输层，基于 `curl_cffi`（`impersonate="chrome"`）覆盖 `show.bilibili.com`、`api.bilibili.com`、`passport.bilibili.com` 三个 host。
  - 保留现有语义：连接复用、服务器对时调用、超时、「GET 幂等重试一次 / POST 不重试」。
  - 补齐 Chrome 常见头部：`sec-ch-ua`、`sec-ch-ua-mobile`、`sec-ch-ua-platform`、`sec-fetch-site/mode/dest/user`、`Accept-Encoding: gzip, deflate, br, zstd`、`priority`（目标版本会发时）。
  - UA、`sec-ch-ua`、`impersonate` 由单一配置源派生、锁定同一 Chrome 版本；不一致时启动告警/拒绝。
  - 拟真层可开关；关闭后退回现有 `http.client` 路径。
- 不包含：
  - 引擎节奏抖动（SPEC-014）。
  - 下单体字段随机化与浏览顺序（SPEC-015）。
  - 便携包打包（SPEC-016）。
  - 修改任何下单/支付协议字段语义。

## 验收标准

- [ ] AC-1：`curl_cffi` 与目标 Chrome 对同一 host 请求的 JA3/JA4、ALPN=`h2`、头顺序差异为 0，或在文档化的允许清单内并记录原因。
- [ ] AC-2：假传输桩下，同样的 method/path/body/headers 经拟真层后仍可断言，行为与现状一致。
- [ ] AC-3：复跑现有传输用例，GET 幂等重试一次、POST 不重试、超时/keep-alive 语义保持。
- [ ] AC-4：UA 主版本号 == `sec-ch-ua` 主版本号 == `impersonate` 版本；不一致时启动告警/拒绝。
- [ ] AC-5：开关关闭时退回 `http.client` 路径，现有用例全绿。
- [ ] AC-6：抓包对比目标 Chrome 同版本对 `show.bilibili.com` 的请求头，必带项缺失为 0。

## 技术说明

- `curl_cffi` 的 `impersonate` 需固定到具体 Chrome 版本（与登录所用 Chrome 大版本对齐）。
- 三个 host 各自的 `HostClient` 替换底层传输，保持现有 `Resp`/错误类型接口不变。
- 版本号建议集中为 `core/httpc.py` 顶部常量或配置项，UA 与 `_headers` 从它派生，禁止多处硬编码。
- 遵循 ADR 0008：本票是对 ADR 0003 的「传输层局部放宽」，其余代码与测试仍只用标准库。

## 依赖与风险

- 依赖：ADR 0008；无其他票据。
- 风险：`curl_cffi` 模仿的版本与实际 Chrome 偏差会制造新的矛盾指纹；必须锁定版本并记录基线。
- 风险：开关引入双路径，两条都要有测试覆盖，避免只测一条。

## 验证方式

- 外部指纹检测点：分别抓 `curl_cffi` 与目标 Chrome 的 JA3/JA4、ALPN、头顺序，离线保存为基线快照。
- 扩展 `tests/protocol/test_transport.py` + 假传输桩，覆盖两条路径。
- 全量 `python -m unittest discover -s tests -t .`。

## 阻塞与解除条件（2026-12-06）

实施前预检发现三个硬阻塞，本票暂不进入实现：

1. **依赖未就绪**：`curl_cffi` 未安装，且当前运行时是 **Python 3.14.2**，是否有匹配 wheel 未知。需要先确认在项目/随附 runtime 上安装 `curl_cffi`（新增第三方依赖，按流程需你点头）。
2. **决策未落地**：ADR 0008 仍为 `提议(待评审)`；`docs/requirements/anti-detection.md` 仍为 `草案`。传输层「局部放宽 ADR 0003」需先被接受。
3. **验收不可在此验证**：AC-1（与真实 Chrome 的 JA3/JA4/ALPN/头顺序对比）与 AC-6（抓包对比）需要真实 Chrome + 指纹检测点，当前环境离线无法完成；若无法提供，需把口径降级为「传输层接缝 + mock 桩」并明确不声称通过。

**解除条件**：确认安装 `curl_cffi`（或指定替代客户端）→ 接受 ADR 0008 / 需求基线 → 指定目标 Chrome 版本 → 提供可跑真实指纹对比的环境，或同意降级验收口径。

## 未决问题

- [ ] 目标 Chrome 版本号取哪个（与使用者登录浏览器对齐）——影响 UA / `sec-ch-ua` / `impersonate` 一致性。
- [ ] 若 `curl_cffi` 无法在随附 runtime 运行（见 SPEC-016），回退纯 stdlib 时本票 AC-1/AC-6 的降级口径。
