---
id: SPEC-009
title: pay_url 白名单与前端安全渲染
status: done
priority: P2
depends-on: [SPEC-006]
source:
  - docs/requirements.md#FR-13
  - docs/requirements.md#NFR-7
owner: unassigned
---

# SPEC-009: pay_url 白名单与前端安全渲染

## 背景

`submit_order` 会把 `pay` 接口返回的 `pay_url` 原样放进 `OrderSuccess`，前端再用 `innerHTML` 拼进 `href`。HTML 转义不能阻止 `javascript:` 等 scheme；如果接口返回（或被篡改）一个非预期 URL，点击会在本地 origin 执行脚本，而本应用持有控制类 API 权限。

## 范围

- 包含：
  - `BiliClient.submit_order` 对 `pay_url` 做白名单校验；不满足时回落到订单详情页链接。
  - 前端渲染前再次校验；不满足时只显示文本，不生成可点击 `href`。
  - 允许 `https://bilibili.com` 及其子域名；拒绝 `javascript:`、`data:`、`http:`、其他 host。
  - 补协议测试。
- 不包含：
  - 支付流程自动化、支付参数解析重构。
  - 真实支付链接样本采集。
  - 其他外链（头像、项目封面）的 host 白名单。

## 验收标准

- [x] AC-1：假服务端返回 `pay_url="javascript:alert(1)"`，`OrderSuccess.pay_url` 是订单详情页兜底链接。
- [x] AC-2：返回 `https://evil.example/` 同样回落。
- [x] AC-3：返回 `https://pay.bilibili.com/...` 保留。
- [x] AC-4：前端不再把未校验的 `pay_url` 直接放进 `href`；非法 URL 只显示文本。
- [x] AC-5：订单详情页兜底链接仍是 `https://show.bilibili.com/platform/orderDetail.html?orderId=...`。
- [x] AC-6：现有支付参数失败仍不影响订单成功状态的行为不变。

## 技术说明

- 在 `bili.py` 增加 `safe_pay_url(order_id, candidate)`：解析 URL，要求 `scheme == "https"`，host 等于 `bilibili.com` 或以 `.bilibili.com` 结尾；否则 `order_pay_url(order_id)`。
- `OrderSuccess` 构造前或构造时应用；保持 `pay_money`/`order_id` 不变。
- 前端增加 `safeHref(url)`：与后端同规则；`renderRun` 仅对合法 URL 设置 `href`，否则 `textContent`。
- 注意 `escapeHtml` 继续用于文本；不要用 `javascript:` 的 `href`。
- 真实 `pay_url` host 未采样；白名单过严时回落订单详情页仍可支付，属于安全默认。

## 依赖与风险

- 依赖：SPEC-006（`bili.py` 下单参数改动）。
- 风险：真实支付链接可能用非 `bilibili.com` 域名；回落订单详情页不影响支付，但需在 README 说明。
- 风险：前端没有 JS 测试框架；至少用静态检查/手工步骤验证，后端用单元测试覆盖。

## 验证方式

- 扩展 `tests/protocol/test_bili_submit.py`：非法/合法 `pay_url`。
- 前端手工检查：构造非法 URL 的假任务数据，确认不生成可点击链接。
- 全量 unittest。

## 实现记录

- `core/bili.py`：
  - 新增 `safe_pay_url(order_id, candidate)`：只接受 `https` 且 host 为 `bilibili.com` 或以 `.bilibili.com` 结尾；否则返回 `order_pay_url(order_id)`。
  - `submit_order` 构造 `OrderSuccess` 前统一过白名单，`order_id` / `pay_money` 不变。
- `web/app.js`：
  - 新增 `safeHref(url)`，与后端同规则（`URL` + `protocol === 'https:'` + host 白名单）。
  - `renderRun` 仅在 `safeHref(task.pay_url)` 非空时生成 `href`；非法链接只显示转义后的文本并提示“链接未通过校验，请到订单页支付”。
- 测试：
  - `tests/protocol/test_bili_submit.py` 新增 `PayUrlAllowlistTest`（`javascript:`、外部 host、`http:`、合法子域、兜底 URL 形状）；主线下单用例的支付链接改为 `pay.bilibili.com`。
  - `tests/service/test_web_pay_url.py` 静态契约：`safeHref` 规则、`renderRun` 不再直接拼未校验 `pay_url`、文本仍转义。
- README 补充“`pay_url` 白名单，非法链接回落订单详情页”。

## 验证命令与结果

- `python -m unittest tests.protocol.test_bili_submit tests.service.test_web_pay_url -v` → 18 passed
- `node --check web/app.js` → 通过
- 全量 unittest → 222 passed（本票完成后）

## 未决问题

- 真实 `pay_url` host 集合仍未采样；白名单过严时回落到订单详情页，属于安全默认。
