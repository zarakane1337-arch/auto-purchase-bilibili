# 性能与运行稳定性基线（SPEC-018）

本文件固定测量口径；它只建立基线，不宣称已经达到后续 SPEC-019～024 的目标。
工具只使用 Python 标准库和 Windows 自带 `PowerShell`/`netstat`，不增加发行包运行时依赖。

## 1. 统一证据格式

源码根目录执行命令，保存原始 stdout/stderr 和退出状态。建议：

```powershell
$out = "docs/performance-stability/runs/$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory $out | Out-Null
python tools/performance_baseline.py startup --repeat 10 *> "$out/startup.jsonl"
"exit=$LASTEXITCODE" | Add-Content "$out/startup.exit"
```

每份 JSONL 第一条 `metadata` 记录源码 `git_commit`、Python、平台和工作目录；后续记录包含
`definition`、`sample`、`summary` 或 `error`。交付时另附：源码版本、发行包绝对路径及 SHA-256、
Windows 版本、CPU/内存、电源模式、屏幕缩放、网络条件、实际命令、原始输出和退出状态。
Cookie、令牌、订单号、完整 URL 查询参数等敏感字段不得写入证据。

## 2. 启动到 WebUI 可用（AC-1）

边界固定为子进程创建前的 `perf_counter_ns()` 到同一进程依次返回：匿名 `GET /api/health` 为
200，且 `GET /` 为 200 并读取完响应头/最多 64 KiB。它不等待浏览器窗口、登录、外部网络或业务
接口。每次使用独立随机端口，探针超时 5 秒；默认重复 10 次，记录每次 `elapsed_ms`、两个 HTTP
状态码、`ok` 和子进程终止后的 `exit_status`。要测发行包，把 `--command` 指向包内启动命令，命令中的 `{port}` 会替换为
随机端口：

```powershell
python tools/performance_baseline.py startup --repeat 10 `
  --command .\runtime\python.exe .\server.py --port {port} --no-browser
```

## 3. 关键路径（AC-2）

生产代码或测试夹具输出 JSONL 事件，每行至少包含 `event` 和 `monotonic_ns`。固定起止事件为
`critical.start`/`critical.end`（必须代表同一业务尝试，不能把日志打印时间当事件时间）：

```json
{"event":"critical.start","monotonic_ns":123000000000}
{"event":"critical.end","monotonic_ns":123012345678}
```

运行 `python tools/performance_baseline.py critical-path trace.jsonl`，得到每个样本和
`min_ms`/`median_ms`/`max_ms`；其中 `median_ms` 使用标准统计中位数（偶数样本取中间两值的平均）。优化前后必须使用同一输入、同一事件边界、同样本量，并在报告中
注明均值/中位数、离散程度、丢样本和环境噪声；本工具不把任何延迟目标自动判为通过。

## 4. 停止后 30 秒资源检查（AC-3）

停止请求发出后立即记录时间，并每 1 秒重复以下检查，直到 30 秒或全部为零：

```powershell
Get-Process -Id <PID> -ErrorAction SilentlyContinue |
  Select-Object Id,ProcessName,Threads,Handles,WorkingSet64
netstat -ano | Select-String "\s<PID>\s*$"
Get-CimInstance Win32_Process | Where-Object ParentProcessId -eq <PID> |
  Select-Object ProcessId,Name,ParentProcessId
```

同时保存 `/api/tasks`（按现有授权方式）最后状态和服务 stderr。正常停止、异常恢复后停止各做
一次；30 秒仍存在的线程、TCP 连接、子进程或句柄必须逐项记录，不能用“进程退出”替代检查。

## 5. 三小时资源采样（AC-4）

任务 PID 启动后执行：

```powershell
python tools/performance_baseline.py resources <PID> --interval 30 --duration 10800 *> soak.jsonl
```

每 30 秒输出 UTC 时间、PID、`threads`、`connections`、`rss_bytes`、`handles`。Windows 下字段
来自 `Get-Process` 与 `netstat -ano`；字段不可得时记为 `null`，不得伪造为零。失败判定：未处理
异常、任务状态失控；任一资源持续单调增长且无业务解释；采样中断；或恢复后必须人工重启。
报告至少给出首/末值、最大值、样本数、缺失样本和失败原因。该命令默认 3 小时，不能以短跑结果
替代 3 小时验收。

## 6. 可复核性检查

先运行 `python tools/performance_baseline.py --help` 和下面的离线测试；测试只验证输出 schema、
事件配对和字段定义，不访问真实外部服务：

```powershell
python -m unittest tests.performance.test_performance_baseline -v
```

目标环境是 Windows 11 发行包；当前源码/本机探针通过不等于干净 Windows、真实外部服务或 GitHub
CI 已验证。
