# 请求层拟真票据索引（v2：纯标准库）

- 状态: v2（2026-12-06）改为**纯标准库、不引第三方**。已完成：SPEC-014、SPEC-015、SPEC-017（done）；作废：SPEC-013、SPEC-016（superseded）。
- 需求基线: [docs/requirements/anti-detection.md](../requirements/anti-detection.md)（v2）
- 决策: [ADR 0009](../adr/0009-stdlib-only-accept-tls-gap.md)（维持零第三方、接受 TLS/HTTP2 短板）、ADR 0003（零第三方依赖）；[ADR 0008](../adr/0008-anti-detection-hardening.md) 已撤销。
- 说明: 本索引覆盖本轮 `SPEC-013`～`SPEC-017`；上一轮 `SPEC-001`～`SPEC-012` 见 [index.md](index.md)，更早的 `docs/specs/0001-*` 保留。

## 票据列表

| ID | 标题 | 状态 | 优先级 | 依赖 | 覆盖需求 | 文件 |
|---|---|---|---|---|---|---|
| SPEC-013 | 传输层拟真：Chrome TLS/HTTP2 与头部/版本对齐 | superseded | P1 | — | FR-1、FR-2（作废） | [SPEC-013](SPEC-013-transport-impersonation.md) |
| SPEC-014 | 请求节奏抖动与风控退避保持 | done | P2 | — | FR-3、FR-4、NFR-2 | [SPEC-014](SPEC-014-pacing-jitter-backoff.md) |
| SPEC-015 | 下单体拟真：clickPosition 随机化与浏览顺序 | done | P2 | — | FR-5、FR-6、NFR-4 | [SPEC-015](SPEC-015-order-fields-browse-order.md) |
| SPEC-016 | 便携包打包 curl_cffi | superseded | P1 | — | FR-7（作废） | [SPEC-016](SPEC-016-package-curl-cffi.md) |
| SPEC-017 | 请求头画像对齐（标准库可行子集） | done | P1 | — | FR-8、NFR-1/5 | [SPEC-017](SPEC-017-stdlib-header-profile.md) |

## 需求覆盖表

### 功能需求

| 需求 | 票据 | 说明 |
|---|---|---|
| FR-1 TLS/HTTP2 拟真 | 作废 | 标准库不可为（ADR 0009） |
| FR-2 头部/版本一致 | SPEC-017（原 FR-2 作废，由 FR-8 承接） | 标准库可发 sec-ch-* + 版本同源 |
| FR-3 节奏抖动 | SPEC-014 | 重试/轮询加抖动 |
| FR-4 退避保持 | SPEC-014 | 风控指数退避不退化 |
| FR-5 字段可信度 | SPEC-015 | clickPosition 随机化 |
| FR-6 浏览顺序 | SPEC-015 | detail → buyer/list → prepare |
| FR-7 打包 curl_cffi | 作废 | 已随第三方方案作废 |
| FR-8 头画像 | SPEC-017 | sec-ch-*/sec-fetch-*/Accept-Encoding + gzip 解码 |

### 非功能需求

| 需求 | 覆盖方式 |
|---|---|
| NFR-1 零第三方依赖 | 所有票据（ADR 0003 / 0009） |
| NFR-2 时延不退化 | SPEC-014（抖动隔离在非关键路径）、SPEC-017 |
| NFR-3 可重复验证 | 所有票据；假服务端 / 假时钟 / 假传输桩 |
| NFR-4 隐私不变 | SPEC-015、SPEC-017（不新增外传） |
| NFR-5 版本单一来源 | SPEC-017（UA / sec-ch-ua 同源） |
| NFR-6 明确短板 | ADR 0009（TLS/HTTP2 不可拟真，接受） |

## 依赖与实施顺序

全部可做票据均已完成，无未完成依赖：

```
已完成：SPEC-014、SPEC-015、SPEC-017
作废：  SPEC-013、SPEC-016（curl_cffi 方案，ADR 0009 撤销）
```

## 暂不覆盖 / 延期

以下在需求 §3「不包含」中已明确，不单独开票：

- TLS/HTTP2 指纹拟真（标准库不可为）。
- 声明 `br`/`zstd` 压缩（标准库解不了）。
- 账号池、多账号、IP/代理轮换、验证码打码平台、代抢/倒卖、批量注册。
- 整页行为轨迹模拟、真实浏览器自动化下单。
- 修改/绕过 B 站业务协议字段语义。
- 支付自动化、二维码登录、多任务/多票档并发。
- 「保证不被封号」的任何承诺。

## 就绪检查

- [x] 每个 FR 都有票据覆盖或明确作废/不做。
- [x] 没有无来源票据；每张票的 `source` 指向需求编号或 ADR。
- [x] 依赖无循环。
- [x] SPEC-014 完成并记录实现/验证结果。
- [x] SPEC-015 完成并记录实现/验证结果。
- [x] SPEC-017 完成并记录实现/验证结果。
- [x] SPEC-013、SPEC-016 标记 superseded，说明替代（SPEC-017 / 无）。
- [x] 全量测试 249 passed（基线 223 → 241 → 249）。
