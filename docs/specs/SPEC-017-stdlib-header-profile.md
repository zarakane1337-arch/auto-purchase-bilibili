---
id: SPEC-017
title: 请求头画像对齐（标准库可行子集）
status: done
priority: P1
depends-on: []
source:
  - docs/requirements/anti-detection.md#FR-8
  - docs/requirements/anti-detection.md#NFR-1
  - docs/requirements/anti-detection.md#NFR-5
  - docs/adr/0009-stdlib-only-accept-tls-gap.md
owner: unassigned
---

# SPEC-017: 请求头画像对齐（标准库可行子集）

> 承接已作废的 SPEC-013：TLS/HTTP2 拟真标准库做不到，这里只做**纯 stdlib 能做的请求头画像**。

## 背景

`core/httpc.py` 用标准库 `http.client`，当前请求头只有 `UA/Accept/Accept-Language/Connection`，UA 冒充 Chrome 却没有 `sec-ch-ua`、`sec-fetch-*`、`Accept-Encoding`——「UA 说是 Chrome、头部却没有 Chrome 的配套头」本身就是明显 bot 特征。TLS/HTTP2 改不了（ADR 0009），但头部画像能补齐，且不引入第三方。

## 范围

- 包含：
  - 请求头补齐 `sec-ch-ua`、`sec-ch-ua-mobile`、`sec-ch-ua-platform`、`sec-fetch-site`、`sec-fetch-mode`、`sec-fetch-dest`、`Accept-Encoding: gzip, deflate`。
  - UA 与 `sec-ch-ua` 的 Chrome 主版本由**单一常量**派生、保持一致。
  - 响应 `Content-Encoding: gzip`/`deflate` 时用标准库（`gzip`/`zlib`）解码。
  - 预热 `HEAD` 与普通请求共用同一套默认头。
- 不包含：
  - TLS/HTTP2 指纹（ADR 0009，标准库不可为）。
  - 声明 `br`/`zstd`（标准库解不了）。
  - 改业务协议字段语义。

## 验收标准

- [x] AC-1：本地桩记录到的请求包含 `sec-ch-ua`、`sec-ch-ua-platform`、`sec-fetch-*`、`Accept-Encoding`；`sec-ch-ua` 的 Chrome 主版本 == UA 里的 Chrome 主版本。
- [x] AC-2：`Accept-Encoding` 含 `gzip` 与 `deflate`，不含 `br`/`zstd`。
- [x] AC-3：`_decode_body(gzip.compress(x), "gzip") == x`；`deflate` 同理；无 `Content-Encoding` 原样返回。
- [x] AC-4：现有全部用例保持通过。

## 技术说明

- `core/httpc.py` 新增 `CHROME_VERSION` / `CHROME_MAJOR` / `SEC_CH_UA` / `DEFAULT_BROWSER_HEADERS`，`DEFAULT_UA` 由版本常量派生。
- `request()` 与 `prewarm()` 用同一套默认头 + `Connection: keep-alive`。
- `request()` 读到响应后按 `Content-Encoding` 调 `_decode_body`；`import gzip, zlib`。
- `bili._headers` 不覆盖 `sec-ch-*`，故经其发出的请求自动携带。

## 依赖与风险

- 依赖：ADR 0009（纯 stdlib）。
- 风险：`http.client` 无法完全复刻 Chrome 的头顺序/大小写/HTTP2；只能「少一个明显特征」。
- 风险：若真实服务端因 `Accept-Encoding` 返回 gzip，解码必须正确，否则 `json()` 失败；已加单测与容错（解压失败回退原始字节）。
- 风险：`deflate` 可能是 raw deflate，已尝试 `zlib` 与 `-MAX_WBITS` 两种。

## 验证方式

- 本地桩抓头断言：`sec-ch-ua`/`accept-encoding`/`sec-fetch-*` 存在、版本一致。
- `_decode_body` 单测：gzip/deflate/无编码。
- 全量 `python -m unittest discover -s tests -t .`。

## 实现记录

- `core/httpc.py`：
  - 新增 `CHROME_VERSION="131.0.0.0"`、`CHROME_MAJOR`、`SEC_CH_UA`、`DEFAULT_BROWSER_HEADERS`；`DEFAULT_UA` 由版本常量派生。
  - `request()` 与 `prewarm()` 经 `_default_browser_headers()` 取得同一套默认头（含 `Connection: keep-alive`），避免两处重复拼装。
  - `request()` 读完响应后按 `Content-Encoding` 调 `_decode_body`；`gzip` 捕获坏头、校验错误、`EOFError` 与 zlib 错误；`deflate` 用 `decompressobj` 兼容 zlib 头与 raw 并检查 `eof`，截断或失败回退原始字节。
  - `import gzip, zlib`；零第三方依赖。
- 新增 `tests/protocol/test_header_profile.py`：头存在/版本一致、`Accept-Encoding` 只 gzip+deflate、prewarm HEAD 带头、bili `_headers` 不覆盖 sec-ch、`_decode_body` 的各有效/无效/截断分支。

## 验证方式结果

- `python -m unittest tests.engine.test_pacing_jitter tests.protocol.test_click_position tests.protocol.test_header_profile` → 24 passed
- `python -m unittest discover -s tests -t .` → 249 passed（约 37s）
- 局限：`http.client` 无法复刻 Chrome 的头顺序/大小写/HTTP2；TLS 指纹仍是 OpenSSL（ADR 0009），本票只补头部维度。

## 未决问题

- [ ] 头顺序/大小写无法完全对齐 Chrome（标准库限制，接受）。
