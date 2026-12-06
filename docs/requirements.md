# 抢票链路正确性与本地 API 加固 · 需求

- 状态: 已确认(2026-12-06)
- 日期: 2026-12-06
- 相关: [架构说明](architecture.md)、[ADR 0005](adr/0005-time-base-server-epoch.md)、[ADR 0006](adr/0006-local-api-auth.md)、ADR 0001（单订单多观演人）、ADR 0003（零第三方依赖）、ADR 0004（冻结契约，本轮由 0005/0006 修订）
- 说明: 本文是本轮修复的需求与验收基线，不含实现代码和 spec 票据。

## 1. 背景与目标

上一轮代码审查在现有测试全绿（114 个用例）的前提下，找到了一组会影响抢票结果、资金安全或本地 API 安全的问题。本轮目标不是重写架构，而是在保留现有分层、零第三方依赖和 Windows 安装方式的前提下，分三阶段修复：

1. **P0 正确性**：取消后不再发起新下单、开抢时间基准统一、预热不拖过开抢点、一键登录不死锁、本地 API 有鉴权、联系人手机号正确进入下单请求。
2. **P1 性能与可靠性**：明确 `fire_seconds` / `max_seconds` 语义、观演人列表单次拉取、HTTP 超时与 keep-alive 修复、对时边界与停止响应、配置校验、`single_order` 文档与回归、邮寄模式暂时隐藏。
3. **P2 安全与交付**：`pay_url` 白名单、版本号统一、静态路径加固、构建门禁、日志轮转与脱敏、README/GLOSSARY 纠偏。

### 成功标准

- 每个阶段结束，新增回归用例与现有 114 个用例全部通过。
- 测试不联网、不需要真实账号、不写真实 `data/`。
- 不引入第三方依赖；Python 3.10+；现有 Windows 安装布局与 `data/state.json` 兼容。
- 每个 P0 问题都有确定性回归用例，且能在修复前稳定变红。
- 除 ADR 0006 明确要求的 Cookie 鉴权外，`/api/*` 旧字段保持可用；新增字段为增量。

## 2. 用户与场景

- **本地用户**：Windows 上双击启动，浏览器打开 `127.0.0.1:8765`，登录、解析、选观演人、开抢。
- **维护者/贡献者**：改引擎、协议或前端后，用本地测试和假服务端验证，不依赖真实场次。
- **脚本调用者**：需要从本机脚本读取 `data/api-token`，带 Cookie 调用控制类接口；只读健康检查可匿名。

## 3. 范围

### 包含

- P0：FR-1 至 FR-6。
- P1：FR-7 至 FR-12。
- P2：FR-13 至 FR-17。
- 文档：README、GLOSSARY、CHANGELOG、ADR 0005/0006、本文件与架构说明。

### 不包含

- 真实账号/真实场次的下单验证；真实成单仍是独立的发布前闸门任务。
- 支付自动化、二维码登录、多账号、多任务并发、多票档蹲票。
- 把 `bili.py` 拆包、任务结果持久化、服务层组合根重排、`passport` 死代码清理（除非后续单独立项）。
- 引入 pytest/requests 等第三方依赖；提高最低 Python 版本；迁移 `state.json` 格式。
- 继续支持 `--no-auth` 或“无 Cookie 调控制接口”。
- `single_order` 的 prepare 并行/commit 串行改造；本轮保持串行，只补文档与测试。
- 把 `pay` 移出下单锁：保留“createV2 + pay 都在 `submit_order` 内”的现状，接受成单后支付参数获取可能延迟 success 展示；不在本轮改结构。
- 邮寄地址功能；本轮隐藏该选项，等地址能力单独立项。
- 修改真实 bilibili 接口协议或绕过平台安全机制。

## 4. 术语

沿用 `GLOSSARY.md` 的任务、开抢轮次、任务观演人、胜者等术语，新增/明确：

- **服务器 epoch**：`TimeSync` 校准后的服务器绝对时间，毫秒或秒；内部时间比较只用它。
- **target_server_ms**：开抢目标的服务器 epoch 毫秒；新增 API 字段。
- **fire_seconds**：从开始下单起，单轮开抢的最长尝试时长；所有模式可配。
- **max_seconds**：蹲票模式的总时长；仅 monitor 使用。
- **api token**：启动时生成、写入 `data/api-token` 的本地随机令牌；通过 `ap_session` Cookie 使用。
- **截止跳过**：预热在 `fire - 100ms` 前必须停止等待；剩余时间不足时直接开抢。

## 5. 功能需求

### FR-1 停止后不得再发起新下单

**需求**

- `POST /api/task/stop` 后，任何尚未进入 `submit_order` 的 worker 不得再发起新请求。
- 已经在途的 `submit_order` 可以自然返回；若它成功，任务仍按成功展示订单，不把结果丢掉。
- worker 在获得 `order_lock` 后、调用 `submit_order` 前，必须重新检查停止标志和本轮 deadline。

**验收标准**

- `concurrency=2`、`single_order=true`：第一个 `submit_order` 被阻塞时调用 `stop`，放行后 `submit_order` 调用次数仍为 1，任务终态为 `stopped`。
- 同一场景下让在途请求在 `stop` 后返回 `OrderSuccess`：任务终态为 `success`，订单号/支付链接保留。
- 在途请求跨过 `fire_seconds` 后返回失败：不得再开第二轮 worker。

### FR-2 开抢时间以服务器 epoch 为唯一内部基准

**需求**

- 用户仍按**本机时间**输入和查看开抢时间；界面标注“本机时间”。
- 前端提交 `target_server_ms`：
  - 手动输入：`new Date(输入值).getTime() + 当前 offsetMs`；
  - 票档自动填入：`saleStart` 本身已经是服务器 epoch，不再加 offset。
- 前端必须记录目标值的来源（手动输入 / 票档自动填入），不能靠启发式猜测；来源切换时重置标记。
- 启动定时任务前，前端必须刷新一次 `/api/ntp`；`offsetMs` 超过 60 秒未更新时不得直接提交手动时间。刷新失败时阻止启动并提示，不得用 0 偏移猜测。
- 引擎只接受服务器 epoch；等待前转换为本地 deadline，并在补对时后重新计算。
- 倒计时和进度使用 `serverNow = Date.now() + offsetMs`，不得把服务器 `fire_at` 与本地 `Date.now()` 直接比较。
- 兼容旧 `target_ms`：继续按服务器 epoch 解释；新前端优先发送 `target_server_ms`。两者同时存在时 `target_server_ms` 优先。

**验收标准**

- 假时钟 + `TimeSync.offset=+2s` / `-2s`：手动输入“本地 10 秒后”，第一次 `submit_order` 发生在目标本地时刻 ±100ms 内。
- `offsetMs` 超过 60 秒未更新时，前端在启动前调用 `/api/ntp`；刷新失败则阻止启动并提示。
- 自动填入 `saleStart` 的场景不受 offset 转换影响，仍在 `saleStart` 触发。
- 倒计时在引擎进入 `firing` 时归零（±200ms）；进度条不出现“倒计时还有 2 秒但已开抢”。
- 目标时间早于服务器当前时间 60 秒以上时，`Engine.start` 返回明确错误；在 60 秒内的过去时间仍允许立即开抢。
- 旧 `target_ms` 请求仍可启动，行为与修复前一致。

### FR-3 预热并行、可截止、不阻塞首单

**需求**

- 预热在 `fire - lead_ms` 启动，最多并行建立 `concurrency * 3` 条连接。
- 协调器在 `fire - 100ms` 截止：不再等待未完成的预热；未完成的连接可放弃/关闭。
- 剩余时间不足 200ms 时跳过预热，直接开抢。
- `lead_ms=0` 时不预热。
- `now` 模式先发第一单，预热在后台进行，不阻塞 `submit_order`。
- 预热请求使用轻量路径（HEAD 或小接口），不拉整页 HTML。

**验收标准**

- 假 `prewarm` 每次耗时 5s、目标 2s 后：任务仍在目标 ±100ms 开抢，且日志明确记录“预热跳过/未完成”。
- `now` 模式：第一次 `submit_order` 发生在预热完成之前（用事件握手验证）。
- `lead_ms=0`：`show.prewarm` 调用次数为 0。
- 并行预热不产生超过 `concurrency * 3` 条同时连接。

### FR-4 一键登录可重复启动、取消状态正确

**需求**

- 登录线程存活时再次调用 `BrowserLogin.start()`，返回当前状态，不阻塞。
- `cancel()` 后状态为 `idle`；登录线程不得把状态改回 `error`。
- 取消后可再次启动。

**验收标准**

- 用假线程设置 `is_alive() == True`，`start()` 在 100ms 内返回。
- `cancel()` 后 `status()["state"] == "idle"`，线程退出后仍为 `idle`。
- `cancel()` 后再次 `start()` 能进入 `launching/waiting`。

### FR-5 本地 API 鉴权与跨站防护

**需求**

- 启动时生成 `secrets.token_urlsafe(32)`，写入 `data/api-token`；文件不存在时创建，存在时复用。
- 首次打开页面（GET `/` 或任意静态 HTML）时通过 `Set-Cookie` 下发 `ap_session`：`SameSite=Strict`、`Path=/`、`HttpOnly`；HTTP 本地环境不设置 `Secure`。
- 除 `GET /api/health` 外，所有 `/api/*` 请求必须携带匹配的 `ap_session` Cookie；否则返回 403 JSON。
- `GET /api/health` 可匿名，但只返回 `ok`、`version`、`server_time`，不返回 `user`、`logged_in` 等账号信息。
- 校验 `Host`：只允许 `127.0.0.1:<port>`、`localhost:<port>`、`[::1]:<port>` 以及显式配置的 host；不匹配返回 403。
- 校验 `Origin`：存在时必须属于允许的本地 origin；不存在时（curl/脚本）允许，但仍需 Cookie。
- POST 必须使用 `application/json`；否则返回 415。
- 静态资源不需要鉴权；`static` 路径使用 `os.path.commonpath` 校验，禁止同前缀目录绕过。
- 不提供 `--no-auth`；脚本从 `data/api-token` 读取 token 后带 Cookie。

**验收标准**

- 无 Cookie 调 `POST /api/task/stop` → 403，任务状态不变。
- 正确 Cookie + 正确 Host/Origin → 正常。
- 错误 `Host` 或跨站 `Origin` → 403。
- `Content-Type: text/plain` 的 POST → 415。
- `GET /api/health` 无 Cookie 返回 200，响应不含 `user`/`logged_in`。
- `data/api-token` 存在且权限为当前用户可读写；启动日志只打印路径或短前缀，不打印完整 token。
- `web2/` 等同前缀目录的文件无法通过 `../web2/...` 访问。

### FR-6 联系人手机号与 prepare token

**需求**

- `createV2` 顶层 `tel` 使用联系人手机号（`deliver_info.tel`），没有时才回落到第一位观演人。
- `resolve_contact` 返回前归一化手机号：去掉空格和横线；打码值仍拒绝。
- `prepare` 返回成功但没有 token 时，不调用 `createV2`，返回 `OrderFailure("retry", ...)`。

**验收标准**

- 第一位观演人 `tel` 为空、`addr_tel=138-0013-8000`：`deliver_info.tel` 与顶层 `tel` 都是 `13800138000`。
- 打码手机号仍被拒绝，错误文案保持不变。
- 假服务端让 prepare 返回 `{"errno":0,"data":{}}`：`createV2` 请求数为 0，`OrderFailure.category == "retry"`。

### FR-7 fire_seconds 与 max_seconds 语义

**需求**

- `fire_seconds`：所有模式可配，表示“开始下单后的最长尝试时长”；默认 timed=300、now=120、monitor=60。
- `max_seconds`：仅 monitor 使用，表示“从任务开始起的总蹲票时长”；默认 1800。
- UI：
  - “开抢阶段最长 秒”映射 `fire_seconds`，三种模式都显示；
  - “蹲票总时长 秒”映射 `max_seconds`，仅 monitor 显示。
- 旧请求只传 `max_seconds` 时：timed/now 继续忽略它（保持兼容）；monitor 继续把它作为总时长。
- 新增 `fire_seconds` 字段为增量；旧字段 `max_seconds` 保留。

**验收标准**

- `now` 模式 `fire_seconds=1`：约 1s 后停止尝试，任务落 `failed` 或 `stopped`，不会持续 120s。
- `timed` 模式 `max_seconds=10`、`fire_seconds=2`：开抢阶段约 2s 结束，10s 不生效。
- `monitor` 模式 `max_seconds=10`（下限，测试可用假时钟）：总蹲票约 10s 后结束；单轮仍受 `fire_seconds` 限制。
- UI 文案与参数映射一致；切换模式时输入值按模式默认值重置。

### FR-8 观演人列表只拉一次，错误不吞

**需求**

- `resolve_buyers` 在一次调用中只请求一次 `buyer/list`，把结果传给每个 `resolve_buyer`。
- `buyer_list` 的 `BiliError` 不得被吞成空列表；应向上抛出，保留 `auth`/`retry` 等类别和文案。
- 只有“确实找不到身份信息”时才报实名不完整。

**验收标准**

- 3 位观演人：假服务端 `buyer/list` 请求数为 1。
- `buyer/list` 返回 `-101`：任务失败信息包含登录失效/接口错误，而不是“实名信息不完整”。
- 单个观演人找不到时仍按现有规则报错/警告。

### FR-9 HTTP 超时与 keep-alive 可靠性

**需求**

- per-request timeout 必须在池化连接上生效；请求结束后恢复连接默认 timeout。
- 池中空闲连接被服务端关闭时，GET 请求可安全重试一次；POST 不自动重试。
- 重试只针对连接级错误（`RemoteDisconnected`、`BrokenPipeError`、`ConnectionResetError`），不针对业务错误码。

**验收标准**

- 池化连接上，服务端延迟 1s、请求 timeout=0.2s：请求在 0.5s 内抛错。
- 超时后下一次正常请求可以成功，连接池不残留坏连接。
- 服务端在第一次 GET 后关闭连接：第二次 GET 自动重试并成功，服务端收到 2 次请求。
- POST 遇到连接关闭：只发 1 次，不在传输层自动重试。

### FR-10 对时边界与停止响应

**需求**

- `TimeSync.sync` 总耗时上限 8s；超时后用已有 offset 返回，不无限阻塞任务启动。
- `offset` 新鲜（`age <= 60s`）时，任务启动可复用，不必强制 6 轮；需要更准时可再补。
- 等待期间的补对时如果改变 offset，必须同时重算本地开抢 deadline，不能只更新请求时间戳。
- 粗睡、退避、蹲票轮询必须可被 `stop_flag` 打断；停止后 200ms 内不再睡满剩余时间。

**验收标准**

- 假探针全部慢 5s：`sync` 在 8s 内返回。
- 假时钟等待 60s，期间 offset 变化：第一次 `submit_order` 仍落在新的目标本地时刻 ±100ms。
- 8s 粗睡期间调用 `stop`：任务在 200ms 内进入 `stopped`，不再等待完整 8s。
- 10s 风控退避期间调用 `stop`：任务在 200ms 内进入 `stopped`。

### FR-11 配置校验与邮寄模式

**需求**

- `retry_ms` 最小 50ms；`0` 被 clamp 到 50，并记录一次 warn。
- `lead_ms` 允许 0；为 0 时按 FR-3 跳过预热。
- `fire_seconds` 最小 1；`max_seconds`（monitor）最小 10；`concurrency` 1–5。
- `screen_id` 与所选 `sku.screen_id` 不一致时，在启动前返回明确错误。
- 观演人数超过 `sku.limit` 时给出 warn/UI 提示，但不硬失败（限购语义以服务端为准）。
- 邮寄模式：UI 隐藏/禁用；`deliver=express` 请求返回“邮寄模式暂未开放”的明确错误，不再发空地址下单。

**验收标准**

- `retry_ms=0` 的任务配置变为 50；日志有 warn。
- `lead_ms=0` 不调用 `show.prewarm`。
- 不匹配的 screen/sku 在 `Engine.start` 前被拒绝。
- 超限购只出现提示，不阻止启动。
- UI 无“纸质票（邮寄）”可选项；直接调 API 传 `express` 返回明确错误。

### FR-12 single_order 与并发语义

**需求**

- 保持 `single_order=true` 时整个 `submit_order` 串行的现状；不改造 prepare/commit 结构。
- 文档明确：`concurrency` 在 `single_order=true` 时不会并行下单，只影响 worker 数量和锁竞争。
- 锁内必须检查停止标志与 deadline（与 FR-1 一致）。

**验收标准**

- README/参数说明与 UI 提示不再暗示“多线程同时 createV2”。
- `single_order=true`、`concurrency=2` 的停止用例通过。
- 锁内 deadline 检查有用例：等待锁跨过 deadline 后不再提交。

### FR-13 pay_url 白名单

**需求**

- `OrderSuccess.pay_url` 只接受 `https://` 且 host 为 `bilibili.com` 或其子域名；不满足时回落到订单详情页链接。
- 前端渲染前再次校验；不满足时只显示文本，不生成可点击 `href`。
- 订单详情页兜底链接继续使用 `https://show.bilibili.com/platform/orderDetail.html?orderId=...`。

**验收标准**

- 假服务端返回 `pay_url="javascript:alert(1)"`：`OrderSuccess.pay_url` 是订单详情页链接。
- 返回 `https://evil.example/`：同样回落。
- 返回 `https://pay.bilibili.com/...`：保留。
- 前端代码不再把未校验的 `pay_url` 直接放进 `href`。

### FR-14 版本号与静态路径回归

**需求**

- `/api/health` 的 `version` 来自 `core.__version__`，不再硬编码。
- 静态路径实现按 FR-5 的 `commonpath` 规则；本节负责补回归用例，防止后续退回 `startswith`。
- 404/403 行为保持 JSON 错误格式。

**验收标准**

- 修改 `core.__version__` 后，health 返回新版本。
- 请求 `../web2/...` / `..%2fweb2%2f...` 不能读到 `web2` 下文件。
- 正常 `index.html`、`app.js`、`style.css` 仍可访问。

### FR-15 构建门禁

**需求**

- `build.ps1` 在 staging/打包前运行 `python -m unittest discover -s tests -t .`；失败即终止。
- staging 后用随附运行时做一次导入/`server.py --help` 冒烟；失败即终止；冒烟产生的 `data\` 与 `__pycache__\` 在打包前清理。
- `-SkipCompile` 仍执行测试与冒烟（只是不再产出 zip）。
- 产物是便携 zip `dist\auto-purchase-<版本>.zip`，解压即用，不依赖安装程序。
- 构建日志明确输出测试、冒烟与产物结果。

**验收标准**

- 故意让一个测试失败：构建在打包前退出，退出码非 0。
- stage 缺少 `core/` 或 `web/` 时冒烟失败并终止。
- 正常构建产出 `dist\auto-purchase-<版本>.zip`，包内没有 `data\`、`tests\`、`__pycache__\`，解压后 `runtime\python.exe server.py --help` 退出码为 0。

### FR-16 日志轮转、脱敏与 payload 收敛

**需求**

- `data/app.log` 在运行中按大小轮转（建议 2MB，保留一个 `.1`），不再只在启动时检查。
- 联系人手机号在日志中打码（如 `138****8000`）；完整 token 不进入日志。
- `/api/parse` 响应移除 `raw` 字段（内部可保留）；不把原始接口对象发给浏览器。
- 保留现有错误文案与日志级别语义。

**验收标准**

- 日志中出现联系人手机号时是打码形式。
- 运行中写入超过阈值后生成 `app.log.1`。
- `/api/parse` 返回的 screen/sku 对象不含 `raw`。
- 现有日志关键行（任务启动、下单参数、成功/失败）仍存在。

### FR-17 文档纠偏

**需求**

- README：
  - 时间基准改为“用户输入本机时间，内部用服务器时间校准”；
  - HTTP 接口表补齐 `/api/diagnose`、`/api/probe`；
  - `concurrency` 与 `single_order` 的真实关系；
  - `fire_seconds` / `max_seconds` 的语义；
  - 邮寄模式暂未开放；
  - 本地 API 需要 `ap_session` Cookie；脚本读取 `data/api-token`。
- GLOSSARY：观演人身份证已用 `nomask=1` 返回完整值，不再是“打码返回”。
- CHANGELOG：按 P0/P1/P2 记录行为修复、API 增量和安全变更。
- ADR 0005/0006：记录时间基准与鉴权决策；说明对 ADR 0004 的修订。

**验收标准**

- README 中不再出现“本机时区”与“服务器时间”自相矛盾。
- 新字段、Cookie 鉴权、邮寄限制都有文档。
- CHANGELOG 有本轮条目，且与实现一致。

## 6. 非功能需求

- **NFR-1 零第三方依赖**：运行时与测试都只用标准库（ADR 0003）。
- **NFR-2 Python 3.10+**：不引入 3.11+ 专属语法/标准库。
- **NFR-3 Windows 与数据兼容**：安装布局、`run.bat`、`data/state.json`、`browser-profile` 不迁移；新增 `data/api-token`。
- **NFR-4 本地优先**：默认只绑 `127.0.0.1`；鉴权默认开启；不提供无鉴权开关。
- **NFR-5 测试确定性**：不联网、不读真实 Cookie、不写真实 `data/`；时间相关用假时钟，并发用事件握手而非 sleep 放大。
- **NFR-6 关键路径指标**：
  - 假时钟下开抢时刻偏差 ≤100ms；
  - 预热不得把首单推迟到目标之后；
  - N 位观演人只发 1 次 `buyer/list`；
  - 停止（不含在途请求）200ms 内生效；
  - 对时启动总耗时 ≤8s。
- **NFR-7 API 兼容**：旧 `target_ms`、`buyer`、`max_seconds` 仍可用；新字段为增量。明确的行为变化包括：控制类 API 需要 Cookie、匿名 health 响应收窄、`deliver=express` 暂不可用、`retry_ms` 下限 clamp、`pay_url` 不允许时回落；这些都在本文件中列明。
- **NFR-8 可观测性**：预热跳过、鉴权失败、token 路径、配置 clamp 都有日志；不打印完整 token/完整手机号。

## 7. 数据、权限与隐私

| 数据 | 位置 | 处理 |
|---|---|---|
| Cookie / 登录态 | `data/state.json` | 保持明文与现状；不提交 Git；不打印完整值 |
| API token | `data/api-token` | 新增；当前用户可读写；不打印完整值；不通过 API 返回 |
| 账号/观演人 | 内存 + `state.json` 的 roster（仅 ID） | 控制类 API 需 Cookie；`/api/buyers` 仍返回下单所需字段 |
| 日志 | `data/app.log` | 手机号打码；轮转；不含 token |
| 浏览器 profile | `data/browser-profile` | 不迁移；卸载删除策略不变 |

## 8. 里程碑与交付

每个阶段独立提交、可单独回滚；每阶段结束跑全量测试并更新 CHANGELOG。

| 阶段 | 内容 | 完成条件 |
|---|---|---|
| P0 | FR-1 ~ FR-6 | 6 条 P0 回归用例 + 全量测试绿 |
| P1 | FR-7 ~ FR-12 | 性能/可靠性用例 + 全量测试绿 |
| P2 | FR-13 ~ FR-17 | 安全/构建/文档用例 + 全量测试绿 + 便携 zip 可构建 |

## 9. 风险与依赖

- **真实接口行为未知**：`prepare` token 是否可复用、真实 `pay_url` host 集合、邮寄地址字段都未验证；本轮用假服务端锁定我们依赖的契约，不保证平台行为。
- **时间基准依赖 offset 新鲜度**：如果用户长时间不刷新或不触发对时，手动输入的转换会有误差；引擎启动时会重新对时并重算。
- **Cookie 鉴权会改变脚本调用方式**：现有无 Cookie 的 curl 会收到 403；文档必须给出读取 token 的方式。
- **健康检查响应收紧**：匿名 `/api/health` 不再返回账号信息；依赖旧响应的脚本需改用带 Cookie 的 `/api/session`。
- **并行预热**可能增加瞬时连接数；上限仍为 `concurrency * 3`，并有截止时间。
- **UI 参数调整**：`fire_seconds` 新增输入、`max_seconds` 仅 monitor 显示，需要同步更新 README 和前端提示。
- **构建门禁**会让构建变慢（测试约 21s）；这是有意的发布前成本。

## 10. 待确认与假设

以下为推进文档采用的默认值，需在评审时确认：

- 预热截止：`fire - 100ms`；剩余不足 200ms 跳过。
- 对时总预算：8s；offset 新鲜阈值：60s。
- `retry_ms` 最小 50ms。
- `fire_seconds` 默认 timed=300 / now=120 / monitor=60；`max_seconds` 默认 1800（monitor）。
- `max_seconds` 从任务开始计时（保持现状）。
- 匿名 `/api/health` 只返回 `ok`、`version`、`server_time`。
- `pay_url` host 允许 `bilibili.com` 及其子域名，仅 `https`。
- token 文件权限依赖当前用户目录 ACL，不额外加密。
- 邮寄模式本轮隐藏；地址能力另行立项。

## 11. 追踪关系

| 需求 | 主要代码位置 | 计划测试 |
|---|---|---|
| FR-1 | `core/engine.py` `_fire` | `tests/engine/test_single_order_race.py`、新增停止/截止用例 |
| FR-2 | `web/app.js`、`core/engine.py` | `tests/engine/test_engine_timing.py`、新增 offset 用例 |
| FR-3 | `core/engine.py`、`core/httpc.py` | 新增预热截止用例 |
| FR-4 | `core/browser_login.py` | 新增登录锁用例 |
| FR-5 | `server.py` | 新增 HTTP 鉴权/静态路径用例 |
| FR-6 | `core/bili.py` | `tests/protocol/test_bili_submit.py`、新增联系人/ token 用例 |
| FR-7 | `core/engine.py`、`web/app.js`、`web/index.html` | 新增 fire/max 用例 |
| FR-8 | `core/bili.py` | 新增 buyer list 计数/错误传播用例 |
| FR-9 | `core/httpc.py` | `tests/protocol/test_transport.py` 扩展 |
| FR-10 | `core/httpc.py`、`core/engine.py` | 新增对时/停止用例 |
| FR-11 | `core/engine.py`、`web/app.js` | 新增配置校验用例 |
| FR-12 | `core/engine.py`、README | 停止/截止用例 + 文档检查 |
| FR-13 | `core/bili.py`、`web/app.js` | 新增 pay_url 用例 |
| FR-14 | `server.py` | 新增版本/静态路径用例 |
| FR-15 | `build.ps1` | 构建冒烟 |
| FR-16 | `server.py`、`core/util.py`、`web/app.js` | 新增日志/parse 用例 |
| FR-17 | README、GLOSSARY、CHANGELOG、ADR | 文档复核 |
