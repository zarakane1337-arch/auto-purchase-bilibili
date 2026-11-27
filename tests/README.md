# 测试

纯标准库, 零第三方依赖(见 docs/adr/0003)。

    python -m unittest discover -s tests -t .

- support/ 假客户端、假时钟、假服务端夹具
- engine/ 引擎行为(时序、退避、取消、胜者、单订单锁)
- protocol/ 客户端线格式(字段形状、字符串化、时间偏移、错误码分类)
- service/ 服务层契约(路由表冻结、任务启动委托归一化、死参数删除)

只断言外部可观察行为; 不联网、不写 data/、不依赖执行顺序。
