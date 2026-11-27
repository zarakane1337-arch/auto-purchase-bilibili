# T4 协议知识回迁 + 类型化下单结果

- 阻塞: T1, T2, T3
- 归属文件: core/bili.py, core/engine.py, tests/protocol/test_bili_submit.py, tests/engine/(改期望)
- 不碰: server.py、web/

## 目标
把 B 站要什么字段、什么错误码算风控 从引擎搬到客户端, 引擎只看类型化结果; 线格式与重构前逐字节等价。

## 接口
- bili.OrderSuccess(order_id, pay_url, pay_money)
- bili.OrderFailure(category, code, msg), category 属于 {risk, soldout, need_manual, auth, buyer, limit, closed, retry}
- BiliClient.submit_order(project_id, screen_id, sku_id, count, price, buyers, deliver_cfg, token, extra=None) -> OrderSuccess | OrderFailure
  内部完成 buyer_info/deliver_info 构造与 JSON 字符串化、顶层 buyer/tel、风控字段、clickPosition、
  timestamp=服务器时间+5000、errno=0 但无订单号的疑似风控判定、错误码→category、支付链接获取。
- 保留 create_order/prepare/pay 底层方法(submit_order 内部使用), Engine 不再直接调用。

## Engine 侧
删除 build_buyer_info/build_deliver_info/classify_error/order_pay_url 的 import 与使用, 不读 errno/pay_money/order_id 字段;
退避依据 OrderFailure.category(risk/retry 可重试, auth/buyer/limit/closed 致命), 曲线仍 1s→2s→4s→8s→10s 封顶。

## 验收
- 协议用例证明 submit_order 请求体与 T2 钉住的 golden 完全一致(字段集合、字符串化、+5000、风控字段)。
- 引擎用例全绿; core/engine.py 内 grep 不到 errno/pay_money/buyer_info/deliver_info/createV2/newRisk。
- 对外行为不变: 端点、事件、状态文案一致。
