# SPEC-023 验证记录

## 实现

- `tools/soak_test.py`：标准库、进程内 fake polling service；支持正常轮询和
  `timeout`、`network`、`http_5xx_429`、`time_sync`、`malformed` 五类故障注入。
- 每次可恢复故障共享最多 `MAX_SAFE_RETRIES=5` 的预算；格式异常进入
  `safe_failed`，不重放危险操作。每个场景记录故障时间线、重试次数、轮询次数、
  线程/连接/进程/RSS/ Python 分配内存采样，并在场景结束关闭连接。
- `docs/performance-stability/soak-smoke-report.json` 和同名 `.jsonl` 是本次短时
  冒烟的报告与原始事件日志；不包含账号、Cookie、令牌或业务请求体。

## 本次实际验证

环境：Windows 11 `10.0.26300-SP0`，Python `3.14.2`。

```text
python -m unittest tests.performance.test_three_hour_soak -v
Ran 3 tests ... OK

python tools/soak_test.py --duration-hours 0.00002 --interval 0.001 \
  --sample-interval 0.002 --fault-duration 0.01 \
  --output docs/performance-stability/soak-smoke-report.json
exit status: 0; pass: true; six scenarios (normal + five faults)

python -m unittest discover -s tests -t .
Ran 288 tests in 59.621s ... OK

git diff --check
通过
```

## 验收状态

- AC-2：已由五类故障短时注入测试验证；所有可恢复路径重试次数不超过 5，
  `malformed` 进入安全失败。
- AC-3：已由采样和短时连续轮询验证线程、连接、进程和内存字段可记录，场景结束
  连接数回到 0；三小时趋势尚未取得长跑证据。
- AC-4：已由场景收尾和 SPEC-021 回归测试验证本地收尾路径；短时运行清理耗时低于
  30 秒。
- AC-5：环境、参数、故障时间线和原始 JSONL 已保存于上述文件。
- AC-1：**未完成**。本次没有等待真实三小时；必须在目标机器上执行下列固定命令，
  并将生成的报告作为 AC-1 的证据后才能把票据改为 `done`：

```powershell
python tools/soak_test.py `
  --duration-hours 3 `
  --interval 5 `
  --sample-interval 30 `
  --fault-duration 1 `
  --output docs/performance-stability/soak-report.json
```

因此 SPEC-023 当前保持 `in-progress`，没有把短时冒烟冒充三小时稳定性验收。
