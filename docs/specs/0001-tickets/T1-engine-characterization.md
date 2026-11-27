# T1 引擎特征化测试(假客户端 + 真实时钟小窗口)

- 阻塞: 无
- 归属文件: tests/support/fake_client.py, tests/engine/test_engine_behavior.py
- 不碰: core/ 与 server.py 一行不改; web/ 不动

## 目标
用假客户端把 Engine 现有行为钉绿,作为后续所有重构的安全网。本票只加测试,不改生产代码。

## 必须实现的假客户端
tests/support/fake_client.py 的 FakeClient 提供 Engine 实际调用的全部入口:
is_logged_in(); ts(含 sync(rounds=6)->offset、rtt、to_local(float)->float); project_normalized(pid);
find_sku(norm, sku_id); resolve_buyers(pid, buyers); prepare(...)->dict(带 token);
create_order(...)->dict; pay(pid, order_id, pay_money)->dict; stock_of(pid, sku_id)->(stock, sku);
show.prewarm(n, path=...)->int。
行为可编程: 按调用序号返回成功/错误码/无订单号, 并记录每次调用的参数与时间。

## 必须覆盖的行为
1. now 模式成功: create_order 返回 {errno:0, data:{order_id}}; 断言 status=success、order_id、pay_url 非空、attempts>=1、pay 被调用。
2. timed 模式: target_ms=now+1500 左右; 断言 status 轨迹 preparing→waiting→firing→success, 且 show.prewarm 被调用过。
3. monitor 模式: stock_of 前两次 (0, sku)、第三次 (5, sku); 断言最终 success 且轮询次数>=2。
4. errno=0 但无订单号: 不得判成功(现状记 last_error 继续重试); 断言最终 failed 且 last_error 含 无订单号。
5. 单订单模式: single_order=True + concurrency=2 时 create_order 只发生一次。
6. 取消: 启动后立刻 stop; 断言不再有新的 create_order 且最终 status=stopped。
7. 风控退避: 连续 -412 时相邻两次 create_order 间隔单调不减且至少 1.0s(只断言两次, 总时长<6s)。
8. 配置校验: 缺 screen_id / 缺 sku_id / buyers 为空 各抛 ValueError; 有任务在跑时再 start 抛 RuntimeError。

## 验收
- python -m unittest discover -s tests -t . 全绿, 引擎用例总耗时 < 30s。
- 不联网、不依赖真实账号、不写 data/、单条 sleep 不超过 6s。
- 只断言外部可观察行为(状态、事件、调用参数), 不断言私有方法与内部顺序。

## 备注
事件断言自建 RecordingBus 收集 bus.publish 的 dict。SKU/project 用最小字典, Engine 只读少数字段。
