# SPEC-018 验证记录

- 时间：2026-12-26 UTC
- 源码版本：`e595811604c080d2829a9a4d72cd13c3d621ce66`
- 环境：Windows 11 `10.0.26300-SP0`，Python `3.14.2`
- 发行包路径/SHA-256：未执行发行包验收（由 SPEC-024 负责，明确标记为未验证）

## 实际命令

`python tools/performance_baseline.py startup --repeat 2 --timeout 5`，退出状态 `0`；两次探针均返回 health/page `200`，耗时 `590.739 ms`、`556.455 ms`。

`python -m unittest tests.performance.test_performance_baseline -v`，4 tests 全部通过，退出状态 `0`。

`python -m unittest discover -s tests -t .`，275 tests 全部通过，退出状态 `0`。

`python tools/performance_baseline.py --help` 与 `git diff --check` 均通过。

输出为 JSONL，包含 metadata、definition、sample/error 记录；本次输出未写入 Cookie、令牌或业务参数。源码启动样本不能替代发行包、干净 Windows、真实外部网络或三小时长跑验收。
