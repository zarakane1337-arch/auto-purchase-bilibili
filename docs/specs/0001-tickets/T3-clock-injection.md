# T3 时钟与任务 ID 注入

- 阻塞: T1
- 归属文件: core/engine.py, tests/support/fake_clock.py, tests/engine/test_engine_timing.py
- 不碰: core/bili.py、server.py、web/

## 目标
把 Engine 的真实时间与随机 ID 抽成可注入依赖, 生产默认行为不变; 让 45s 重对时与粗睡→细睡→自旋的节奏可断言。

## 接口
Engine(client, bus, clock=None, id_factory=None):
- clock.now()->float 秒、clock.now_ms()->int 毫秒、clock.sleep(sec)、clock.monotonic()->float
- 默认实现 time.time / now_ms / time.sleep / time.monotonic
- Task.id 由 id_factory() 生成, 默认 uuid4 前 12 位
Engine 内所有 time.time()/time.sleep()/now_ms() 改走 clock; 假时钟下睡眠表现为被记录的 sleep 调用 + 前进时间, 不真实阻塞。

## 必须覆盖的断言
1. 剩余 30s 时出现一次粗睡(sleep 值 = min(remaining-5, 8), 即 8s), 睡醒后剩余落在 [remaining-8, remaining-5] 区间, 不是 0.01 级细睡。
2. 剩余 0.8s 时出现 0.01 级细睡, 细睡次数 >= 1。
3. 假时钟推进超过 45s 后 ts.sync 再次被调用(rounds=3)。
4. 假时钟下 timed 模式端到端真实耗时 < 1s, status 轨迹与 T1 一致。
5. 生产默认路径未破坏: T1 全部用例仍绿。

## 验收
- 全测试绿; 不引入第三方库; 不改协议字段; 生产等待时长边界值原样保留。
