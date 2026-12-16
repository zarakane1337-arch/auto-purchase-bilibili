# 请求层拟真（降低被识别为抢票机器人）· 需求

- 状态: 草案（待评审）
- 日期: 2026-12-06
- 相关: [ADR 0009](adr/0009-stdlib-only-accept-tls-gap.md)（维持零第三方、接受 TLS/HTTP2 短板）、ADR 0003（零第三方依赖）、`GLOSSARY.md`
- 说明: 本文是「请求层拟真、降低被识别为抢票机器人」的需求与验收基线，**仅覆盖个人自用范围**，不含实现代码与 spec 票据。

## 0. 版本变更（v2，2026-12-06）

需求背景不变（降低被判定为抢票机器人的概率），但**技术边界改为纯 Python 标准库、不引第三方**（撤回 v1 的 `curl_cffi` 方案，见 ADR 0009）。因此：

- **FR-1（TLS/HTTP2 拟真）、FR-2（curl_cffi 版本一致）、FR-7（打包 curl_cffi）全部作废**：`ssl`+`http.client` 无法伪造 Chrome 的 JA3/JA4，也无法说 HTTP/2，标准库做不到。
- **保留并已完成**：FR-3（节奏抖动）、FR-4（退避保持）、FR-5（clickPosition 随机化）、FR-6（浏览顺序）。
- **新增 FR-8**：标准库能做的请求头画像对齐（`sec-ch-ua`/`sec-fetch-*`/`Accept-Encoding` + gzip/deflate 解码）。
- 验收口径仍是「清单制逐项消除」，但清单里移除 TLS/HTTP2 项，明确列为「标准库不可为、接受」。

## 1. 背景与目标

当前工具在「被判定为机器人」这件事上有明显破绽，按影响从大到小：

1. **TLS/HTTP 指纹**：`core/httpc.py` 用标准库 `http.client` + `ssl.create_default_context()`，ClientHello 是 OpenSSL 指纹、只有 HTTP/1.1；而登录态来自真实 Chrome（`buvid_fp` 等）。
2. **头部自相矛盾**：`DEFAULT_UA` 冒充 Chrome，却没有 `sec-ch-ua`、`sec-ch-ua-platform`、`sec-fetch-*`、`Accept-Encoding`（不解压）等 Chrome 必带头。
3. **行为节奏机器化**：并发开抢、重试下限 50ms、蹲票恒定 800ms 轮询，且全程没有抖动。
4. **风控字段写死**：`clickPosition` 固定为 `(1325,885)`，`timestamp` 固定偏移，长期不可信。

本轮目标：在**不换架构（继续 HTTP 重放）**的前提下，做请求层被动拟真与节奏控制，把上述已知 bot 特征逐项消除。定位纯个人自用（自己账号，自己与身边少量朋友的实名票），不追求「宏观不封号」这种不可控指标。

### 成功标准

- 采用**清单制**：每个 FR 对应一个已知 bot 特征，且都有可重复、不依赖真实账号的验证方法。
- 拟真层可开关；关闭后退回现有 `http.client` 路径，行为与现状一致。
- 抢票关键路径时延不因拟真而退化（见 NFR-2）。
- 各阶段结束，现有测试全部通过；新增拟真相关用例通过。

## 2. 用户与场景

- **个人使用者（唯一场景）**：Windows 上双击启动，用自己的账号登录，给自己与身边少量朋友的实名观演人买票；关心「别把自己账号玩封」，接受「没有 100% 稳过」。
- **维护者**：在本地用假服务端 / 假传输桩 / 指纹基线快照验证拟真，不需要真实场次。

## 3. 范围

### 包含

- 请求头画像对齐：`sec-ch-ua`/`sec-ch-ua-mobile`/`sec-ch-ua-platform`/`sec-fetch-*`/`Accept-Encoding`（gzip, deflate）与 gzip/deflate 解码（FR-8）。
- 请求节奏抖动与退避收紧（FR-3、FR-4）。
- 风控字段可信度（`clickPosition` 随机化等，FR-5）。
- 下单前正常浏览顺序保持（FR-6）。

### 不包含

- TLS/HTTP2 指纹拟真（FR-1、FR-2）：标准库 `ssl`/`http.client` 做不到，明确接受。
- 打包 `curl_cffi`（FR-7）：已随第三方方案一起作废。
- 声明 `br`/`zstd` 压缩：标准库解不了，故 `Accept-Encoding` 只声明 `gzip, deflate`。
- 账号池、多账号、IP/代理轮换、验证码打码平台、代抢/倒卖、批量注册。
- 整页行为轨迹模拟（鼠标移动序列、随机浏览路径等）。
- 切换到真实浏览器自动化下单。
- 修改或绕过 B 站业务协议字段语义（`newRisk`/`requestSource`/`clickPosition`/`token` 等保持现状，本轮只讨论可信度与随机化）。
- 支付自动化、二维码登录、多任务/多票档并发等既有非目标。
- 「保证不被封号」的任何承诺。

## 4. 术语

- **拟真层**：包在传输之上、把请求做得更像真实 Chrome 的一层（TLS/HTTP2/头部/节奏）；可开关。
- **被动拟真**：只改请求本身的静态/低频特征，不模拟用户交互轨迹。
- **指纹基线**：一组「拟真前 / 拟真后 / 目标 Chrome」的 JA3/JA4、ALPN、头顺序对比记录，作为回归依据。
- **impersonate 版本**：`curl_cffi` 模仿的 Chrome 版本号；须与 UA、`sec-ch-ua` 主版本一致。

## 5. 功能需求

### FR-1 传输层 TLS/HTTP2 拟真（v2 作废：标准库不可为）

**需求**

- 面向 `show.bilibili.com`、`api.bilibili.com`、`passport.bilibili.com` 的请求经 `curl_cffi`（`impersonate="chrome"`，锁定版本）发出，获得 Chrome 的 TLS（JA3/JA4）、ALPN=`h2` 与头顺序。
- 保留现有语义：连接复用、服务器对时、超时、以及「POST 不自动重试 / GET 幂等重试一次」的规则不变。

**验收标准**

- 用外部指纹检测点分别抓 `curl_cffi` 与目标 Chrome 版本对同一 host 的请求，JA3/JA4、ALPN、头顺序差异为 0，或在文档化的允许清单内并记录原因。
- 假传输桩下，调用路径与现状一致：同样的方法/路径/体/头映射经拟真层后仍能断言。

### FR-2 头部集合与版本一致性（v2 由 FR-8 取代）

**需求**

- 补齐 Chrome 常见头部：`sec-ch-ua`、`sec-ch-ua-mobile`、`sec-ch-ua-platform`、`sec-fetch-site`、`sec-fetch-mode`、`sec-fetch-dest`、`sec-fetch-user`、`Accept-Encoding: gzip, deflate, br, zstd`、`priority`（如目标版本会发）。
- UA、`sec-ch-ua`、`impersonate` 由**单一配置源**派生同一 Chrome 版本，禁止各写各的。

**验收标准**

- 抓包对比目标 Chrome 同版本对 `show.bilibili.com` 的请求头，缺失必带项为 0。
- 断言 UA 中的主版本号 == `sec-ch-ua` 主版本号 == `impersonate` 版本，三者不一致时启动告警/拒绝。

### FR-3 请求节奏抖动

**需求**

- 重试间隔、蹲票轮询间隔、预热/开抢打点均引入随机抖动（建议 ±20%–40%，默认值见 §10）。
- 重试间隔下限维持 50ms，但默认值提高，避免默认就跑在机器化节奏上。

**验收标准**

- 统计同一配置下连续 N 次重试/轮询的间隔，标准差 > 0 且落在配置区间内。
- 相同参数运行两次，产生的时间序列不相同（可重复验证「不是匀速」）。

### FR-4 风控退避不退化

**需求**

- 「前方拥堵 / 接口繁忙 / 超限」等风控类别继续按指数退避（现有 1s→2s→4s→8s→10s 上限），拟真改造不得把它回退成硬刷。

**验收标准**

- 现有退避用例保持通过。
- 新增「连续多次风控响应」序列用例，断言间隔单调增大且封顶 10s。

### FR-5 风控字段可信度

**需求**

- `clickPosition` 的 `x/y` 在合理屏幕范围内随机化（不再写死 `1325,885`），`origin`/`now` 相对 `now` 的偏移保持在合理区间。
- `newRisk`、`requestSource`、`timestamp` 相对 `now` 的偏移保持现状语义，不伪造 B 站需要设备签名、我们无法正确生成的字段（缺失时按现状处理）。

**验收标准**

- 连续多次构造订单体，`clickPosition.x/y` 有变化且落在预设区间。
- 单测覆盖随机化的上下边界与非法值回退。

### FR-6 下单前正常浏览预热

**需求**

- 开抢前保持「拉 detail → 拉 `buyer/list` → 再 `prepare`」的顺序与节奏，避免一上来直接命中下单接口。

**验收标准**

- 假服务端记录调用顺序，断言 `project/getV2` 与 `buyer/list` 在 `order/prepare` 之前出现。

### FR-7 便携包支持 curl_cffi（v2 作废）

**需求**

- `build.ps1` 能产出包含 `curl_cffi` 二进制依赖的便携 zip，目标机仍免安装、双击可用。

**验收标准**

- 在干净 Windows 上解压运行冒烟通过。
- 随附 runtime 内 `python -c "import curl_cffi"` 成功；`run.bat` 启动后端到端跑通一次解析（不要求真实成单）。

### FR-8 请求头画像对齐（标准库可行子集）

**需求**

- 所有请求补齐浏览器常见头：`sec-ch-ua`、`sec-ch-ua-mobile`、`sec-ch-ua-platform`、`sec-fetch-site`、`sec-fetch-mode`、`sec-fetch-dest`、`Accept-Encoding: gzip, deflate`。
- UA 与 `sec-ch-ua` 的 Chrome 主版本由**单一常量**派生、保持一致。
- 响应带 `Content-Encoding: gzip` / `deflate` 时用标准库解码；**不声明 `br`/`zstd`**（标准库解不了）。

**验收标准**

- [ ] AC-1：本地桩记录到的请求包含上述头，且 `sec-ch-ua` 里的 Chrome 主版本 == UA 里的 Chrome 主版本。
- [ ] AC-2：`Accept-Encoding` 值包含 `gzip` 与 `deflate`，不含 `br`/`zstd`。
- [ ] AC-3：对 `Content-Encoding: gzip` 的响应，`Resp.json()` 能正确解析（`_decode_body` 单测）。
- [ ] AC-4：现有全部用例保持通过。

## 6. 非功能需求

- **NFR-1 零第三方依赖**：维持 ADR 0003；不引入 curl_cffi 等任何第三方库（见 ADR 0009）。
- **NFR-2 时延不退化**：头部画像/解码不得显著增加下单关键路径时延；开抢时刻偏差、预热截止等现有指标不劣化。
- **NFR-3 可重复验证**：每个 FR 的验收都可不联网、不读真实 Cookie、不写真实 `data/`。
- **NFR-4 隐私不变**：不新增数据外传；Cookie、观演人仍存本地 `data/`，不上传。
- **NFR-5 版本单一来源**：UA / `sec-ch-ua` 的 Chrome 版本由单一常量派生。
- **NFR-6 明确短板**：TLS/HTTP2 指纹不可拟真，是本轮接受的残余风险；不做「不被封」承诺。

## 7. 数据、权限与隐私

| 数据 | 位置 | 处理 |
|---|---|---|
| Cookie / 登录态 | `data/state.json` | 保持不变；明文现状；不提交 Git；不打印完整值 |
| 账号/观演人 | 内存 + `state.json` roster | 保持不变；不新增外传 |
| 浏览器 profile | `data/browser-profile` | 不变；拟真不读取其中隐私 |
| 指纹基线 | 仓库内文档/快照 | 仅存 JA3/JA4/头顺序等公开特征，不含 Cookie/凭证 |

## 8. 里程碑与交付

| 阶段 | 内容 | 完成条件 |
|---|---|---|
| P1（已完成） | FR-3、FR-4、FR-5、FR-6 | 节奏/退避/字段/顺序用例通过 + 全量测试绿 |
| P2（本轮） | FR-8（标准库头画像） | 头画像/解码用例通过 + 全量测试绿 |

每阶段独立提交、可单独回滚；每阶段结束跑全量测试并更新 CHANGELOG。FR-1/2/7 已作废，不再排期。

## 9. 风险与依赖

- **TLS/HTTP2 指纹不可拟真（核心短板）**：标准库 `ssl`/`http.client` 的 JA3/JA4 与 HTTP/1.1 与 Chrome 不同，若风控按 TLS 指纹判定，本工具无法规避。
- **身份时间错配**：`buvid_fp` 是真实 Chrome 生成，头画像与 TLS 仍不一致时可能被判分；只能降低头部维度的差异。
- **拟真 ≠ 不被封**：账号行为（同号高频、给大量不同观演人下单）仍是风控主因。
- **头部画像收益有限**：只是「少一个明显 bot 特征」，不能改变 TLS 层。
- **合规**：个人自用仍可能违反 bilibili 用户协议；封号/订单异常风险由使用者自负（见根目录 `LICENSE.txt`）。

## 10. 待确认与假设

**假设（推进文档采用的默认，需评审确认）**
- 假设 A：沿用现有 `data/` 存储与 `127.0.0.1` 回环，不新增数据外传。
- 假设 B：维持纯 stdlib，不引入第三方（ADR 0009）；接受 TLS/HTTP2 指纹不可拟真。
- 假设 C：只加拟真+节奏层，不改下单协议字段语义。

**建议默认值（待确认）**
- 抖动幅度：±30%（已实现，可配 jitter 覆盖）。
- Chrome 版本常量：`131.0.0.0`（UA 与 `sec-ch-ua` 同源）。
- `Accept-Encoding` 只声明 `gzip, deflate`。
- `clickPosition`：`x∈[640,1920]`、`y∈[360,1080]`（示例区间，需按实际分辨率定）。
- 目标 host 集合：`show.bilibili.com`、`api.bilibili.com`、`passport.bilibili.com`。

**待确认问题**
- B 站是否因「真 Chrome `buvid_fp` vs OpenSSL TLS」错配而额外判分（需实测，非阻断）。
- 头画像对真实风控的实际收益（无真实环境，暂无法量化）。

## 11. 追踪关系

| 需求 | 主要代码位置 | 计划验证 |
|---|---|---|
| FR-1 | —（v2 作废） | — |
| FR-2 | —（v2 由 FR-8 取代） | — |
| FR-3 | `core/engine.py` | 间隔分布统计用例 |
| FR-4 | `core/engine.py` | 退避序列用例 |
| FR-5 | `core/bili.py` | `clickPosition` 随机化边界用例 |
| FR-6 | `core/bili.py`、`core/engine.py` | 调用顺序用例 |
| FR-7 | —（v2 作废） | — |
| FR-8 | `core/httpc.py` | 头画像断言 + gzip 解码用例 |
