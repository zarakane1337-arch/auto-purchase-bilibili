# 抢票链路正确性与本地 API 加固 · 架构

- 状态: 已确认(2026-12-06)
- 日期: 2026-12-06
- 相关: [需求](requirements.md)、[ADR 0005](adr/0005-time-base-server-epoch.md)、[ADR 0006](adr/0006-local-api-auth.md)、ADR 0001/0003/0004
- 说明: 本文描述现状架构、本轮目标架构、接口变更与测试策略；不含实现代码。

## 1. 现状架构

```
浏览器 (web/index.html + app.js, 原生 JS + EventSource)
        │  HTTP JSON / SSE
server.py  ThreadingHTTPServer + 手写路由 + 全局单例
   ├── Engine (core/engine.py)
   │     └── BiliClient (core/bili.py)
   │           └── HostClient / TimeSync (core/httpc.py)
   ├── BrowserLogin (core/browser_login.py) ── WebSocket/CDP (core/ws.py)
   ├── Store (core/store.py) ── data/state.json
   └── EventBus (core/util.py) ── SSE 日志/状态
build.ps1 + Python 3.14 embeddable  →  dist\auto-purchase-<version>.zip
tests/ 假客户端、假时钟、假 HTTP 服务端 + unittest
```

| 层 | 位置 | 职责 |
|---|---|---|
| Web UI | `web/` | 配置、观演人选择、倒计时、日志；只通过 `/api/*` 和 SSE 与后端交互 |
| HTTP/SSE | `server.py` | 路由、登录态、解析、任务启动/停止、事件推送、静态文件、日志镜像 |
| 调度 | `core/engine.py` | 任务生命周期、三种模式、精确等待、并发 worker、winner/单订单锁 |
| 协议 | `core/bili.py` | 链接解析、字段归一化、观演人/联系人、prepare→createV2→pay、错误分类、类型化结果 |
| 传输 | `core/httpc.py` | keep-alive 连接池、预热、基于 `Date` 头的服务器时间校准 |
| 登录 | `core/browser_login.py`、`core/ws.py` | 拉起 Chrome/Edge，通过 CDP 抓 Cookie |
| 基础设施 | `core/store.py`、`core/util.py` | JSON 原子持久化、事件总线、时间格式化/脱敏 |
| 分发 | `build.ps1`、`runtime\` | 随附 Python 运行时、便携 zip（解压即用，不安装） |

### 关键事实

- `server.py` 在导入期构造 `BUS/STORE/CLIENT/ENGINE/BROWSER` 全局单例；测试通过 patch 这些名字隔离。
- `Engine` 只认 `OrderSuccess/OrderFailure` 与失败类别；协议细节在 `BiliClient`。
- `single_order=true` 时 `order_lock` 包住整个 `submit_order`，包括 `prepare` 和 `pay`；`concurrency` 实际上被串行化。
- `max_seconds` 只被 `_run_monitor` 使用；`timed/now` 使用的是 `fire_seconds`。
- `TimeSync.offset` 是“服务器 epoch - 本地 epoch”；本轮已改为等待期间每 45s 补对时并用 `to_local` 重算 deadline（见 2.1 / 2.4），不再是“只用于请求时间戳、deadline 只算一次”。

## 2. 目标架构

### 2.1 时间流：本机输入，服务器 epoch 内部计算

```
用户输入本机时间 T
      │  web/app.js: T_epoch + offsetMs
      ▼
target_server_ms  ──►  Engine
                         │  target_local = target_server - offset
                         │  resync 后重新计算 target_local
                         ▼
                    _sleep_until(target_local)
                         │
                         ▼
                    _fire（服务器时间戳 + 本地等待）
```

- `web/app.js` 维护 `STATE.offsetMs`，倒计时使用 `serverNow = Date.now() + offsetMs`。
- 启动定时任务前刷新一次 `/api/ntp`；`offsetMs` 超过 60 秒未更新时不得直接提交手动时间，刷新失败则阻止启动。
- `Engine` 内部只处理服务器 epoch；等待时转换为本地时钟。
- 自动填入的 `saleStart` 是服务器 epoch，前端不再加 offset；手动输入才加。
- API 新增 `target_server_ms`；旧 `target_ms` 继续按服务器 epoch 解释。

### 2.2 本地 API 鉴权

```
启动
 ├─ 读取/生成 data/api-token
 ├─ 打印 token 文件路径（不打印完整 token）
 └─ 首次打开页面（GET / 或静态 HTML）时 Set-Cookie
      ap_session（SameSite=Strict, HttpOnly, Path=/）

请求 /api/*
 ├─ GET /api/health         → 匿名，只返回 ok/version/server_time
 ├─ Host 不在允许列表       → 403
 ├─ Origin 存在且不在允许列表 → 403
 ├─ Cookie 不匹配           → 403
 ├─ POST 非 application/json → 415
 └─ 通过 → 原 handler
```

- 静态资源不需要 Cookie；`web/` 路径用 `commonpath` 限制。
- 不提供无鉴权开关；脚本读取 `data/api-token` 后带 `Cookie: ap_session=...`。
- `GET /api/health` 保持匿名是为了探活；账号信息改由带 Cookie 的 `/api/session` 返回。

调用示例（Windows PowerShell；`data/api-token` 是本机秘密，不要打印完整值）：

```powershell
$token = (Get-Content data/api-token -Raw).Trim()

# GET
Invoke-RestMethod -Uri http://127.0.0.1:8765/api/session `
  -Headers @{ Cookie = "ap_session=$token" }

# POST（必须是 application/json，否则 415；缺/错 Cookie 返回 403）
Invoke-RestMethod -Uri http://127.0.0.1:8765/api/task/stop -Method Post `
  -ContentType 'application/json' -Body '{"id":"任务ID"}' `
  -Headers @{ Cookie = "ap_session=$token" }

# curl.exe 等价写法
curl.exe -H "Cookie: ap_session=$token" http://127.0.0.1:8765/api/session
```

### 2.3 关键路径：预热、取消、单订单

```
timed:
  sync ──► project/buyers/contact ──► wait until fire-lead
                                      │
                                      ├─ 剩余 < 200ms → 跳过预热
                                      └─ 否则并行预热，fire-100ms 截止
                                      ▼
                                    wait until fire
                                      ▼
                                    fire
now:
  sync ──► project/buyers/contact ──► 后台预热
                                      ▼
                                    立即 fire（不等待预热）
monitor:
  sync ──► 轮询库存 ──► 有票 → fire（单轮 fire_seconds）
                        └─ 无票 → sleep monitor_ms（可被 stop 打断）
```

取消语义：

- `stop_flag` 置位后，worker 在进入 `submit_order` 前必须检查；等待 `order_lock` 的 worker 获得锁后也检查。
- 已经在途的 `submit_order` 不强制断开；成功则按成功收尾，失败则按 stopped 收尾。
- 粗睡、退避、蹲票轮询改为可中断等待，停止 200ms 内生效。

`single_order` 保持现状：

- 默认 `true`，整个 `submit_order` 串行；不改造 prepare/commit。
- 文档明确 `concurrency` 在默认模式下不会并行下单。
- `single_order=false` 仍保留，但不在 UI 暴露；文档标注“可能产生多张订单”。

### 2.4 HTTP 传输

- `HostClient.request` 获取连接后，按请求设置 socket timeout，并在归还前恢复默认值。
- 池化连接第一次 GET 遇到 `RemoteDisconnected/BrokenPipe/ConnectionReset` 时，丢弃连接并安全重试一次；POST 不自动重试。
- `prewarm` 改为并行协调器：限制并发数、共享截止时间、使用轻量请求、未完成连接可放弃。
- `TimeSync.sync` 增加总预算（8s）；offset 新鲜时可复用；探针失败保留旧 offset。

## 3. 组件变更

### 3.1 `web/app.js`、`web/index.html`

- 时间：
  - 手动输入 → `target_server_ms = localEpoch + STATE.offsetMs`；
  - 自动填入 `saleStart` → 直接使用；
  - 倒计时/进度使用 `serverNow`；
  - 解析新链接时重置 `target-time.dataset.touched`。
- 参数：
  - 新增“开抢阶段最长 秒” `fire_seconds`；
  - “蹲票总时长 秒” `max_seconds` 仅 monitor 显示；
  - 隐藏“纸质票（邮寄）”选项。
- 安全：
  - `pay_url` 渲染前校验 `https` + `bilibili.com` 后缀；
  - 继续使用 `textContent`/`escapeHtml`，不引入 `innerHTML` 拼接未校验 URL。

### 3.2 `server.py`

- 启动时初始化 token、Cookie、Host/Origin 允许列表。
- 在 `_dispatch` 前增加鉴权/内容类型检查；`/api/health` 例外。
- `api_health` 版本改为 `core.__version__`；匿名响应移除 `user`/`logged_in`。
- `static` 改为 `commonpath` 校验。
- 日志镜像改为运行中按大小轮转；日志手机号打码。
- `/api/parse` 返回前剥离 `raw`。
- `deliver=express` 返回明确“暂未开放”错误。

### 3.3 `core/engine.py`

- `start`：接受 `target_server_ms`（兼容 `target_ms`）；校验服务器时间；配置 clamp。
- `_run_timed`：使用服务器 target；预热交给协调器；等待可中断。
- `_run_now`：先 fire，预热后台进行。
- `_run_monitor`：`max_seconds` 总时长；单轮 `fire_seconds`；轮询可中断。
- `_sleep_until`：接受服务器 target 或可重算的本地 target；补对时后重算；粗睡可被 stop 打断。
- `_fire`：锁内检查 stop/deadline；`fire_seconds` 生效；退避可中断；保持 winner/单订单语义。
- `Task.public`：保持现有字段；如需精确进度，可增量增加 `created_at_server`（可选，不强制）。

### 3.4 `core/bili.py`

- `resolve_buyers`：一次 `buyer_list`，传给每个 `resolve_buyer`；错误不吞。
- `resolve_contact`：返回归一化手机号（去空格/横线），打码仍拒绝。
- `create_order`：顶层 `tel` 使用 `deliver_info.tel`，回落 buyer。
- `submit_order`：prepare 无 token 时返回 `OrderFailure("retry", ...)`。
- `pay_url`：只接受 `https://` + `bilibili.com` 及其子域名，否则回落到订单详情页。
- `passport` 死代码本轮不处理，保留现状（见“不包含”）。

### 3.5 `core/httpc.py`

- `request`：timeout 真正下传到 socket，并在归还前恢复；GET 连接级错误安全重试一次。
- `prewarm`：并行、截止、轻量路径；返回成功数；支持 `deadline` 参数。
- `TimeSync.sync`：总预算；可选跳过/减少轮数；保持 offset 计算与 RTT 统计不变。

### 3.6 `core/browser_login.py`

- `_lock` 改 `RLock` 或避免嵌套 `status()`。
- `cancel()` 后 `_run` 不得把 `idle` 覆盖成 `error`；检查 `_stop`。
- 其他 CDP 流程不变。

### 3.7 `build.ps1`

- 在 staging 前运行全量 unittest；失败终止。
- staging 为**扁平便携布局**：`run.bat`、`server.py`、`core\`、`web\`、`docs\`、`LICENSE.txt`、`runtime\` 同在实例根，`_pth` 追加 `..` 指回实例根。
- staging 后用 `build/stage/runtime/python.exe` 跑 `server.py --help` 冒烟；随后清掉冒烟产生的 `data\` 与 `__pycache__\`，再做一次禁止目录检查。
- 用 `ZipFile.CreateFromDirectory` 产出 `dist/auto-purchase-<版本>.zip`（zip 内含 `auto-purchase-<版本>\` 一层目录）。
- `-SkipCompile`（别名 `-SkipArchive`）只跑到冒烟为止，不出 zip。
- 输出测试、冒烟与产物结果。

## 4. API 变更

| 端点 | 变更 | 兼容性 |
|---|---|---|
| `GET /api/health` | 匿名；只返回 `ok`、`version`、`server_time`；version 来自 `core.__version__` | 旧脚本若依赖 `user`/`logged_in`，改用带 Cookie 的 `/api/session` |
| `POST /api/task` | 新增 `target_server_ms`、`fire_seconds`；`target_ms` 继续按服务器 epoch 兼容；`deliver=express` 拒绝 | 增量；旧字段保留 |
| `POST /api/task/stop` | 需要 Cookie；语义按 FR-1 | 行为修复 |
| 所有 `/api/*` | 除 health 外需要 `ap_session` Cookie；校验 Host/Origin；POST 要求 JSON | 行为收紧，文档说明 |
| `GET /api/parse` | 响应移除 `raw` | 前端不依赖 `raw`；外部脚本需注意 |
| `GET /api/buyers` | 需要 Cookie；字段不变 | 鉴权收紧 |
| `GET /api/events` | 需要 Cookie；SSE 结构不变 | 鉴权收紧；EventSource 同源自动带 Cookie |

Cookie 约定：

- 名称：`ap_session`
- 值：`data/api-token` 中的随机 token
- 属性：`Path=/; HttpOnly; SameSite=Strict`
- 本地 HTTP 不设置 `Secure`；如果未来上 HTTPS 再加

## 5. 测试策略

| 层 | 现有 | 本轮新增 |
|---|---|---|
| 引擎 | `tests/engine/*` | 停止/截止、offset、预热截止、fire/max、可中断等待 |
| 协议 | `tests/protocol/*` | 联系人 tel、prepare 无 token、buyer list 单次、pay_url 白名单 |
| 传输 | `tests/protocol/test_transport.py` | 池化 timeout、GET 重试、POST 不重试、并行预热 |
| 服务 | `tests/service/test_server_slim.py` | Cookie 鉴权、Host/Origin、health 匿名、静态路径、版本号 |
| 构建 | 无 | `build.ps1` 测试失败即中止、stage 冒烟、便携 zip 产出 |

约束：

- 全部标准库 `unittest`；不联网；不读真实 `data/`。
- 时间用 `FakeClock`；并发用事件握手，不用 sleep 放大窗口。
- 新增用例必须先能在修复前稳定失败（P0），再改实现。

## 6. 回滚与兼容

- P0/P1/P2 各自独立提交；任一阶段可单独 revert。
- 新增字段向后兼容；旧 `target_ms`、`buyer`、`max_seconds` 仍可用。
- `data/api-token` 可删除后重启重新生成；旧 `state.json` 不需要迁移。
- Cookie 鉴权是唯一的行为收紧；如果必须临时兼容脚本，只能通过读取 token 文件，不增加无鉴权开关。
- 前端时间基准改动与后端字段同时上线；如果只回滚一端，手动开抢时间会重新出现偏移，因此 P0 的前后端变更应作为同一个回滚单元。

## 7. 风险与未决

- 真实 `pay_url` host 集合未验证；白名单过严可能把真实支付链接回落成订单详情页（仍可支付）；需要真实样本后调整。
- `prepare` token 是否可复用未验证；本轮保持串行，不依赖复用。
- 邮寄地址接口未验证；本轮隐藏选项。
- 健康检查响应收紧可能影响外部脚本；文档提供迁移方式。
- Windows 文件 ACL 只能尽力而为；token 文件仍位于用户目录。
- 真实成单验证不在本轮；假服务端只锁定我们依赖的契约。

## 8. 与现有 ADR 的关系

- ADR 0003（零第三方依赖）继续有效；本轮不引入任何库。
- ADR 0004（冻结前后端契约）在本轮被**部分修订**：允许新增字段、允许改前端、控制类 API 增加 Cookie 鉴权。修订理由见 ADR 0005/0006。
- ADR 0001（单订单多观演人）继续有效；本轮不改变整单原子语义。
- ADR 0002（Inno Setup 安装程序）已由 [ADR 0007](adr/0007-portable-zip-distribution.md) 取代：分发改为便携 zip，免安装语义不变；本轮只增加构建门禁与冒烟，不改运行方式。
