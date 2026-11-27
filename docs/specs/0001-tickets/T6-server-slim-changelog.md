# T6 服务层瘦身 + 死参数 + CHANGELOG

- 阻塞: T5
- 归属文件: server.py, core/bili.py(仅删死参数), CHANGELOG.md
- 不碰: web/

## 目标
1. server.py 的 buyers 归一化改用 bili.normalize_task_buyers; api_task_start 整理(参数读取与校验顺序), 端点形状与返回体不变。
2. 删除 BiliClient 构造里从未使用的 bus 参数与调用点(测试夹具同步), 不留兼容层。
3. CHANGELOG 的 未发布/变更 补一条: 引擎可测试性重构(纯内部: 注入时钟与任务 ID、协议知识回迁客户端、归一化与风控收敛、测试网建立), 对外行为不变。

## 验收
- python -m unittest discover -s tests -t . 全绿。
- 端点集合与返回体字段不变(逐一核对路由表)。
- server.py 行数下降; CHANGELOG 有记录; 改动只落在上述三处。
