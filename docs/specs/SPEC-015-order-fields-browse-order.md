---
id: SPEC-015
title: 下单体拟真：clickPosition 随机化与浏览顺序
status: done
priority: P2
depends-on: []
source:
  - docs/requirements/anti-detection.md#FR-5
  - docs/requirements/anti-detection.md#FR-6
  - docs/requirements/anti-detection.md#NFR-4
owner: unassigned
---

# SPEC-015: 下单体拟真：clickPosition 随机化与浏览顺序

## 背景

`core/bili.py` 里 `_click_position` 把坐标写死为 `(1325, 885)`、`origin = now - 8000`；`create_order` 的 `timestamp` 固定偏移。这些静态伪造长期不变本身就是特征。另外下单链路要保证「先浏览再下单」的顺序，避免一上来直接命中下单接口。本票只改下单体里与可信度相关的字段与调用顺序。

## 范围

- 包含：
  - `clickPosition` 的 `x/y` 在合理屏幕范围内随机化（区间见需求 §10），`origin`/`now` 相对 `now` 的偏移保持在合理区间。
  - `newRisk`、`requestSource`、`timestamp` 语义保持不变；不伪造 B 站需要设备签名、我们无法正确生成的字段（缺失时按现状处理）。
  - 保持 `project/getV2` → `buyer/list` → `order/prepare` 的调用顺序。
- 不包含：
  - 修改 `createV2` / `pay` 的协议字段集合与序列化方式。
  - 传输层拟真（SPEC-013）。
  - 整页行为轨迹模拟。

## 验收标准

- [x] AC-1：连续多次构造订单体，`clickPosition.x/y` 有变化且落在预设区间。
- [x] AC-2：坐标恒落在 `[CLICK_X_MIN, CLICK_X_MAX] × [CLICK_Y_MIN, CLICK_Y_MAX]`；随机源可注入，同种子可复现、异种子不同。
- [x] AC-3：假服务端记录调用顺序，断言 `project/getV2` 与 `buyer/list` 在 `order/prepare` 之前出现。
- [x] AC-4：现有 protocol / order 相关用例全绿。

## 技术说明

- 随机源可注入，坐标区间集中定义为常量，便于测试与调整。
- 不改变 `buyer_info` / `deliver_info` 的 JSON 字符串化方式（避免 80110374 类网关错误回归）。
- 坐标区间建议按常见 1080p/2K 分辨率取，示例见需求 §10。

## 依赖与风险

- 依赖：无。
- 风险：随机化若与真实分辨率/窗口不符仍可能被识别；本票只降低「静态可识别度」，不承诺绕过风控。
- 风险：改字段构造逻辑可能影响订单体断言，需同步更新相关用例。

## 验证方式

- `tests/protocol` 新增 `clickPosition` 边界用例 + 调用顺序用例。
- 全量 `python -m unittest discover -s tests -t .`。

## 实现记录

- `core/bili.py`：
  - 新增 `CLICK_X_MIN/MAX`、`CLICK_Y_MIN/MAX` 常量（640/1920、360/1080）。
  - `BiliClient.__init__` 增加可选 `rng` 参数（缺省 `random.Random()`）；测试从构造入口注入固定种子。
  - `_click_position` 由 `@staticmethod` 改为实例方法：`x/y` 用 `self._rng.randint` 在区间内随机；`origin` / `now` 相对偏移**保持不变**（与既有协议契约一致）。
  - `create_order` 的 `newRisk` / `requestSource` / `timestamp` 等语义未改。
- 新增 `tests/protocol/test_click_position.py`：只通过公开构造参数注入随机源，经 `create_order` 组装真实请求体并断言坐标在区间内、`now=t-5000` / `origin=t-13000` 不变、同种子可复现且异种子不同。
- 新增 `tests/engine/test_browse_order.py`：断言 `project_normalized` → `resolve_buyers` → `submit_order` 的顺序（FR-6）。
- AC-2 调整说明：原 AC-2「区间缺省/非法值回退并记日志」在固定常量区间下不适用，改为「恒在区间 + 随机源可注入可复现」；若以后要可配置区间，另开票。

## 验证方式结果

- `python -m unittest tests.engine.test_pacing_jitter tests.protocol.test_click_position tests.protocol.test_header_profile` → 24 passed
- `python -m unittest discover -s tests -t .` → 249 passed（约 37s）
- 既有 `test_bili_submit` / `test_bili_protocol` 对 `clickPosition` 键集合、`now`/`origin` 偏移的断言保持通过。

## 未决问题

- [ ] 坐标区间按目标用户分辨率确定（示例 `x∈[640,1920]`、`y∈[360,1080]`）。
