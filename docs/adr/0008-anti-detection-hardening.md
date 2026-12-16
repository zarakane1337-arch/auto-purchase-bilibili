# 传输层拟真：引入 curl_cffi，局部放宽「零第三方依赖」

本程序的核心目标是「把请求在正确的时间发出去」。但当前传输层（`core/httpc.py`）用标准库 `http.client` + `ssl.create_default_context()`，ClientHello 是 OpenSSL 指纹，HTTP 只有 1.1；而登录态是从**真实 Chrome** 抓的（`buvid_fp`、`buvid3`、`_uuid` 等）。「Cookie 声称是这台机器上的 Chrome，TLS/HTTP 却是 Python」本身就是一个强 bot 信号，再加上根目录 UA 冒充 Chrome 但缺 `sec-ch-ua`、`sec-fetch-*`、`Accept-Encoding` 等头部，整体可识别度很高。

本 ADR 在**个人自用**范围内定一个传输层决策：只为降低「被判定为抢票机器人」的概率而做请求层拟真，不改变业务协议，也不扩张到代抢类手段。为拿到 Chrome 级别的 TLS（JA3/JA4）、HTTP/2 与头顺序，允许引入第三方库 `curl_cffi`（`impersonate="chrome"`）。这是对 ADR 0003「零第三方依赖」的**局部放宽**：仅传输层例外，其余代码与测试仍只用标准库。

**边界（不在本决策内）**：只做被动特征拟真（TLS/HTTP2/头部）与节奏抖动；不做账号池、多账号、IP/代理轮换、验证码打码平台、代抢/倒卖、整页行为轨迹模拟。B 站协议字段语义保持不变。

**考虑过的方案**：
- *保持纯 stdlib（`http.client`）*：改动为零，但 TLS 指纹与 Cookie 穿戴的 Chrome 身份矛盾，是当前最大的破绽；对「降风险」目标无效。否决。
- *换 Go + `uTLS`*：TLS/HTTP2 拟真最彻底，但要重写传输与分发链路、换掉便携包的运行时形态，成本与风险都过高。否决。
- *真实浏览器自动化（CDP/Playwright 下单）*：指纹天然真实，但抢票时延与页面稳定性风险大，且偏离「HTTP 重放保速度」的既有路线。否决（列为需求非目标）。
- *`curl_cffi`（`impersonate="chrome"`）*：Python 生态内、改动集中在传输层，能同时拿到 Chrome 的 TLS、HTTP/2 与头顺序。选中。

**后果**：
- `build.ps1` 的便携 zip 必须能把 `curl_cffi` 的二进制 wheel 打进随附的 embeddable runtime（本轮最大落地风险，见需求「待确认」）。
- UA、`sec-ch-ua`、`impersonate` 三者必须锁定同一个 Chrome 版本号，由单一配置源派生，避免自相矛盾。
- ADR 0003 仍适用于传输层以外的所有代码与测试；传输层从「只允许标准库」改为「允许 `curl_cffi`」，需在实现时同步更新该 ADR 的适用范围说明或交叉引用。
- 拟真只是「降低误判」，不保证不被封；账号行为仍是风控主因，封号风险由使用者自负。

状态: 已撤销(2026-12-06；改为维持零第三方依赖，见 ADR 0009)。本 ADR 的 curl_cffi 方案不再执行。
