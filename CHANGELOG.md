# 更新日志

本项目所有值得记录的变更。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

> **关于版本号**：`0.x` 为开发阶段里程碑，未单独打 tag；`1.0.0` 为首个正式发行版；`1.0.3` 为当前构建版本（`core/__init__.py` 与 `/api/health` 均返回 `1.0.3`）。

---

## [Unreleased]

暂无已记录的后续变更。

---

## [1.0.3] - 2026-12-27

稳定性与性能优化发行版，基于已推送的 `299800c`、`c9f224b` 提交构建。

### 变更

- 优化启动流程、关键抢票路径和资源生命周期，降低非关键初始化对可用性的影响。
- 增强 HTTP 请求连接复用、网络恢复与响应处理，改善瞬时网络异常下的恢复能力。
- 收敛任务停止与线程收尾语义，避免退出阶段遗留后台工作。
- 补充性能基线、启动耗时、关键路径、网络恢复、受控停止及发行包验收测试与文档。
- CI 增加 Python 单元测试门禁；便携发行包继续使用 Python 3.14.2 embeddable（amd64），无需目标机预装 Python。

### 验证

- Windows / Python 3.14.2：`python -B -m unittest discover -s tests -t .`，**288/288 项通过**（2026-12-27）。
- 已执行发行包构建、`server.py --help` 冒烟、ZIP 布局与 SHA-256 校验；详见 [v1.0.3 发布说明](docs/releases/v1.0.3.md)。
- 未验证真实账号登录、平台线上接口可用性或实际订单结果；本项目仍仅供学习参考。

---

## [1.0.2] - 2026-12-24

登录态、任务生命周期与本地持久化稳定性维护版本。便携发行包使用 Python 3.14.2 embeddable（amd64），版本发布由维护者确认。

### 修复

- **手动登录失败丢失原账号**：新 Cookie 先独立验证，只有验证及持久化成功才同时更新 Cookie 与账号信息。无效凭证或网络异常不会清空原有登录态。
- **浏览器登录取消竞态**：登录校验期间不修改持久化数据；取消或重新发起登录后，迟到的旧校验结果不能覆盖当前账号。已经完成的登录不会被错误显示为已取消。
- **任务与账号变更互斥**：任务运行（包括线程收尾）期间拒绝换号与退出登录；登录未完成或账号操作正在进行时拒绝启动任务，避免把旧页面配置用于已切换的账号。
- **本地存储一致性**：候选状态先写入同目录临时文件并原子替换，保存成功后才更新内存；写入失败保留上次成功的状态，登录与退出操作同时提交相关字段。
- **Windows 测试与构建门禁**：静态路径断言统一规范化实际路径及大小写，消除合法路径被误判的情况；补齐 `tests/infra/__init__.py`，让基础设施测试进入现有默认 unittest 发现与构建门禁。

### 验证

- Windows / Python 3.14.2：`python -B -m unittest discover -s tests -t .`，**271/271 项通过**（2026-12-24）。
- 新增登录校验失败、取消后迟到结果、账号操作互斥、持久化异常及多字段更新等离线回归用例。
- 在不包含真实 `data/` 的隔离源码副本执行全量测试和 `python -B server.py --help` 启动参数冒烟；通过 `git diff --check`。
- 发布包包含构建门禁全量测试、运行时 SHA-256 校验、打包前冒烟与独立解压验收。未验证真实账号登录或平台实际购票，不代表平台线上接口可用性或实际订单结果。

---

## [1.0.1] - 2026-12-17

审查修复后的维护发行版。继续坚持零第三方依赖与便携 zip 分发，保持“解压即用、目标机无需预装 Python”。面向用户的完整说明见 [docs/releases/v1.0.1.md](docs/releases/v1.0.1.md)。

### 新增

- **请求节奏抖动**：普通重试、蹲票轮询与连接预热提前量加入可配置的 `jitter`（默认 `0.3`，表示 ±30%；范围 `0`–`0.9`，`0` 为关闭）；开抢时刻在 ±100ms 精度契约内叠加极小抖动（±`50ms × jitter`，默认不超过 ±15ms）；风控指数退避仍保持确定的 1→2→4→8→10 秒。配置解析在 `core/engine.py`，随机源可注入以便测试复现
- **`clickPosition` 坐标随机化**：下单时的点击坐标改为从 `x=640–1920`、`y=360–1080` 随机取值，`origin` / `now` 相对时间偏移保持不变，避免固定坐标成为静态特征；`BiliClient` 支持注入随机源
- **标准库请求头画像与响应解码**：`CHROME_VERSION` 作为单一来源派生 `User-Agent` 与 `sec-ch-ua`，补齐 `sec-ch-ua-*`、`sec-fetch-*` 与 `Accept-Encoding: gzip, deflate`；支持 gzip、zlib/raw-deflate 响应解压，无法识别或损坏的响应体回退为原始字节
- **回归测试与决策记录**：补充节奏抖动、点击坐标、请求头画像与下单前浏览顺序测试，新增/更新 SPEC-013～017、ADR 0008/0009 与请求层拟真需求文档

### 变更

- 重试间隔默认值统一为 **250ms**（引擎、前端输入框与 README 一致）；最小间隔仍为 50ms，抖动后的实际普通重试等待也不低于 50ms
- **风控失败归类补全**：错误码/文案分类加入「接口繁忙」「超限」等风控特征，统一进入指数退避，不再按普通固定间隔连续重试
- **版本号**：应用版本升至 `1.0.1`，`/api/health` 仍由 `core.__version__` 单一来源返回

### 修复

- 修正审查中发现的请求节奏、固定点击坐标与压缩响应处理短板；瞬时限流类错误（接口繁忙/超限）现在按风控退避处理，避免越撞越久
- 保留 1.0.0 的停止语义、服务器 epoch 时基、单订单并发保护、本地 API 鉴权、支付链接白名单与日志脱敏等修复

### 验证

- 全量 `python -m unittest discover -s tests -t .`：**249 个用例通过**（2026-12-17 实测）
- `build.ps1` 发布门禁：全量测试通过后才进入 staging，并使用随包 `runtime\python.exe` 执行 `server.py --help` 冒烟，冒烟痕迹在归档前清理
- 发行包为 `dist/auto-purchase-1.0.1.zip`，随附 Python 3.14.2 embeddable（amd64），不含 `data/`、`tests/`、`__pycache__/`

### 已知限制

- 维持零第三方依赖，不使用 `curl_cffi` 或浏览器 TLS/HTTP2 指纹拟真；标准库无法伪装 Chrome JA3/JA4 或使用 HTTP/2，这是明确接受的边界（ADR 0009）
- 不保证真实接口不被风控或一定成单；`createV2` 成单真实性仍以平台返回为准

---

## [1.0.0] 发布补充 - 2026-12-06

> 本段改动随 `1.0.0` 对外发布，用户侧说明见 [docs/releases/v1.0.0.md](docs/releases/v1.0.0.md)。

### 分发：移除 Inno Setup，改为便携 zip（2026-12-06）

#### 变更

- **产物改为 `dist\auto-purchase-<版本>.zip`**：解压即用，内嵌 Python 3.14 embeddable 运行时，目标机无需预装 Python；不安装、不写注册表、不建开始菜单、不注册卸载项。升级 = 解压新版覆盖同名文件（保留 `data\` 即保留登录态），卸载 = 删除目录
- 构建布局扁平化：`run.bat`、`server.py`、`core\`、`web\`、`docs\`、`LICENSE.txt`、`runtime\` 同在实例根；`python*._pth` 追加 `..`（原为 `..\app`）
- `build.ps1` 去掉 `Find-Iscc`、`winget` 安装、ISCC 版本校验与调用、语言文件检查；改用 `ZipFile.CreateFromDirectory` 产出 zip；冒烟后清掉 `data\` 与 `__pycache__\` 再打包
- `-SkipCompile` 语义改为「门禁 + stage + 冒烟后返回，不出 zip」，新增别名 `-SkipArchive`
- `run.bat` 去掉安装布局分支（`..\runtime`）与安装向导专用的最小化自举；缺运行时时的提示改为「便携包请确认解压完整」
- `packaging/LICENSE.txt` 移到根目录 `LICENSE.txt`，随包分发两份（实例根与 `docs\`）
- `.gitattributes` 去掉 `.iss` / `.isl` 的 CRLF 固定项

#### 移除

- `packaging/`（`auto-purchase.iss`、`ChineseSimplified.isl`）与整条 Inno Setup 构建链
- `docs/adr/0002-inno-setup-embeddable-python.md` 标为已废弃，新增 `docs/adr/0007-portable-zip-distribution.md` 记录本次取舍

#### 顺带修复

- 冒烟会在 stage 里留下 `core\__pycache__\` 与空的 `data\`；以前靠 `.iss` 白名单挡住，现在打包前显式清理并复查禁止目录
- `tests/service/test_build_gate.py` 增加断言：`build.ps1` 不得再出现 `ISCC` / `Inno Setup` / `winget` / `.iss` / `.isl`

### 抢票链路正确性与本地 API 加固（2026-12-06）

#### P0 正确性

- **停止后不再发起新下单**：`stop_flag` 在 worker 拿锁后复查；粗睡、退避、蹲票轮询改为可被停止打断的等待，停止 200ms 内生效
- **开抢时间统一为服务器 epoch**：前端提交 `target_server_ms`（手动输入加 offset，票档 `saleStart` 原样），旧 `target_ms` 兼容；倒计时/进度与引擎使用同一时基
- **预热不拖过开抢点**：并行预热、开抢前 100ms 截止，剩余不足 200ms 跳过；立刻开抢模式后台预热，不阻塞首单
- **一键登录可重复启动/取消**：登录锁与每轮独立停止状态，取消不会把已登录账号还原成半截状态
- **本地 API 鉴权**：`data/api-token` + `ap_session` Cookie（HttpOnly、SameSite=Strict）、Host/Origin 白名单、POST 必须 `application/json`、静态路径 `commonpath`；`GET /api/health` 匿名且只返回 `ok/version/server_time`
- **下单参数正确性**：联系人手机号归一化并进入顶层 `tel`；`buyer/list` 单次拉取；`prepare` 无 token 返回可重试失败，不再多发一次下单

#### P1 性能与可靠性

- `fire_seconds` 所有模式可配；`max_seconds` 仅蹲票模式作为总时长；低于下限自动 clamp 并记录 warn
- `retry_ms` 最小 50ms；场次/票档不一致启动前拒绝；超限购只警告；`deliver=express` 返回“邮寄模式暂未开放”并从 UI 移除
- HTTP per-request timeout 真正下传到池化 socket 并在归还前恢复；GET 遇到连接级错误安全重试一次，POST 不重试
- `TimeSync.sync` 总预算 8s，失败保留旧 offset；60 秒内的 offset 启动时复用；等待期间补对时后重算开抢 deadline
- `single_order=true` 的串行语义与 `single_order=false` 风险写进 README，并有并发回归用例

#### P2 安全与交付

- **支付链接白名单**：`pay_url` 只接受 `https://` + `bilibili.com` 子域，否则回落订单详情页；前端 `safeHref` 二次校验，非法链接只显示文本
- **版本号单一来源**：`/api/health` 的 `version` 直接读 `core.__version__`
- **构建门禁**：`build.ps1` 在 staging/编译前跑全量 unittest；stage 后检查关键文件并用随附运行时执行 `server.py --help` 冒烟；`-SkipCompile` 同样执行门禁
- **日志轮转与脱敏**：`data/app.log` 运行中按 2 MB 轮转为 `app.log.1`；联系人手机号打码；`/api/parse` 响应剥离 `raw`
- README / GLOSSARY / CHANGELOG / ADR 0005/0006 与架构说明同步

#### 已知限制

- 真实 `pay_url` host 集合未采样；非 `bilibili.com` 域名的支付链接会回落到订单详情页（仍可在订单页支付）
- 邮寄模式本轮隐藏，直接调 API 传 `deliver=express` 会被拒绝
- `createV2` 未做真实成单自动化验证；真实接口行为以平台为准
- 任务结果不持久化；`bili.py` 未拆分；`passport` 死代码保留
- 日志只做本地轮转，不做加密、远程上传或 ACL 调整

### 新增

- **单订单多观演人**：一次任务可勾选 1–6 位任务观演人，`buyer_info` 数组化、`count` 自动等于人数，每人 1 张；整单原子（拿齐语义），失败按整单重试
- `GET/POST /api/roster`：任务观演人小队持久化，只存观演人 ID，不落身份证明文
- 前端观演人多选：复选框列表 +「已选 N/6」+ 满 6 禁用 + 限购/邮寄提示；移除「购买数量」输入
- `docs/adr/0001-single-order-multi-buyer.md`：记录「单订单原子」与「多单并抢」的取舍
- `GLOSSARY.md`：观演人库 / 任务观演人 / 单订单多观演人 / 拿齐语义 / 胜者
- **Inno Setup 安装包**：`build.ps1` + `packaging/auto-purchase.iss`，随附 Python 3.14 embeddable 运行时，每用户安装到 `{localappdata}\Programs\auto-purchase`，全程免管理员权限
- `packaging/LICENSE.txt`：安装向导的许可协议页（七节中文免责声明，必须点「我接受」才能继续）
- `docs/adr/0002-inno-setup-embeddable-python.md` 与 `GLOSSARY.md`「部署」三条：记录打包路线与取舍
- `data/app.log`：stdout/stderr 全量镜像落盘（含启动横幅与端口占用等失败信息），超过 2 MB 轮转为 `app.log.1`

### 变更

- **引擎可测试性重构（接口与界面不变；日志与个别提示语微调，并含一处并发竞态修复）**：引擎的「现在」与「身份」改为可注入（时钟、任务 ID；生产默认仍是系统时钟与 `uuid4` 前 12 位，秒边界等待仍是粗睡→细睡→自旋）；会员购协议知识（字段拼装、时间偏移、风控字段、错误码语义）全部回迁 `core/bili.py`，下单改为类型化结果 `OrderSuccess` / `OrderFailure`（带 `category`：风控 / 售罄 / 需人工 / 其他），引擎只按类别决定继续还是立刻停；任务观演人归一化、联系人回落、风控类别判定各自收敛为单一实现（`bili.normalize_task_buyers`、`bili.resolve_contact`、`bili.classify_error`），服务层与引擎里的重复拷贝删除；`BiliClient` 构造里从未使用的 `bus` 参数连同全部调用点删除；顺带修复单订单模式的竞态——成单判定与「胜者」置位原先跨在下单锁外，限购>1 时第二个 worker 可能再下一单（多扣一次款），现移入锁内并有确定性回归用例；新增 `tests/` 测试网（引擎行为 / 时序 / 协议线格式 / 服务层契约 / 事件总线，114 个用例，`python -m unittest discover -s tests -t .`，零第三方依赖、不联网、不写 `data/`）
- `run.bat` 改为三级探测：`..\runtime\python.exe`（安装布局）→ `runtime\python.exe`（运行时同级布局）→ 系统 `python` / `py -3`（开发模式），并校验 Python >= 3.10，退出时停留以便看报错
- `.gitattributes` 固定 `.bat` / `.cmd` / `.ps1` / `.iss` / `.isl` 为 CRLF（LF 的批处理会被 cmd 判为「命令语法不正确」）
- `/api/task` 接受 `buyers` 数组（旧的单数 `buyer` 仍兼容，两者并存以 `buyers` 为准）
- 邮寄模式收货人：`addr_name`/`addr_tel` 优先，空则回落第一位任务观演人
- `README.md` 同步更新：功能表、使用流程、参数表、HTTP 接口、FAQ

### 修复

- **单订单模式并发重复下单窗口**：成单判定与 winner 置位原先落在 `order_lock` 释放之后，前一个 worker 已拿到订单但还没置位时，后一个 worker 会再下一单（限购 > 1 时会下出两张票、扣两次款）；现在判定与置位都留在锁内，`tests/engine/test_single_order_race.py` 用「读成单结果时故意变慢」把该窗口放大到必现
- **createV2 `209001` 根因修复**：下单请求必须带 `newRisk=true`、`requestSource=neul-next`、`clickPosition`、`deviceId`，`timestamp` 取当前时间 +5s，并额外提交顶层 `buyer`（观演人 id）与 `tel`（观演人手机号）作为联系人；缺这些字段时服务端一律回 `209001 本项目需要联系人信息`，与 `deliver_info` 无关
- `buyer_info` / `deliver_info` 恢复为 **JSON 字符串**提交（传对象会触发 `80110374 service error` 绑定错误，这也是之前试改后报 service error 的原因）
- `buyer/list` 改为 `channel=3&nomask=1`：直接返回完整身份证号与手机号，不再只拿打码值；观演人按 id 选中后自动补全姓名 / 手机号 / 证件号
- 联系人姓名 / 手机号缺失或打码时，自动回落第一位观演人（nomask 数据），不再强制手填
- 电子票 `deliver_info` 传空串导致 createV2 报「本项目需要联系人信息，请填写姓名及手机号」：现在联系人姓名/手机号随单提交（`addr_name`/`addr_tel` 优先，回落第一位观演人）；缺失时启动阶段直接报错，不再空转重试
- 前端新增「联系人姓名 / 联系人手机号」，勾选观演人时自动回填（列表里带手机号才回填），邮寄模式兼作收货人
- 联系人改为强校验：姓名必填、手机号需 11 位、打码号码（含 `*`）直接拒绝并提示填真实号码
- 日志增加「下单参数」（count / deliver_info / buyer_info）与前 3 次失败的服务端原始返回，便于对照接口报错
- 下单请求编码可切换：`BILI_ENCODE=jsonobj|json|form`（默认 `json`），启动日志打印「请求编码 …」，用于对照服务端到底吃哪种 body
- 下单接口编码试改：曾把 prepare / createV2 / pay 改为表单提交，实测被 WAF 拦成 `-412`（JSON 请求能进业务层），已回退为 JSON；`httpc.post` 保留 `form` 开关备用
- 修复观演人自动回填：列表里的手机号/身份证带 `*` 打码，不再写入输入框，避免把打码值当真实号码提交；身份证框改为提示「手填需完整 18 位」
- `-412` 风控冷却：prepare/create 命中 412 时退避 2s，不再按 retry 间隔连撞
- 修复静默重试：prepare 失败、createV2 请求异常、worker 线程未捕获异常现在都会落日志（此前只累加计数，表现为「打印完下单参数就没动静」）；prepare 返回非 JSON 时带上 HTTP 状态与响应片段

### 计划中

- 观演人库批量写入（`buyer/add`，新接口）—— 下个版本
- `createV2` 真实成单验证（当前仅验证到 `prepare` 拿 token）
- 支付链接自动获取（现在依赖手动点开）
- 二维码扫码登录（纯标准库生成 QR 图）
- 蹲票模式的多票档轮询（现在一次只蹲一个 SKU）

---

## [1.0.0] - 2026-10-29

首个正式版本。功能冻结，文档完备，可直接分发。

> 面向用户的完整发布说明（含 2026-12-06 的抢票链路正确性收敛与本地 API 加固）：[docs/releases/v1.0.0.md](docs/releases/v1.0.0.md)。
> 下列条目只保留 2026-10-29 这个里程碑当时的内容，后续改动见上方 [未发布] 段。

### 变更

- 版本号统一为 `1.0.0`：`core/__init__.py` 的 `__version__` 与 `server.py` 的 `/api/health` 响应一致
- `README.md` 重写为完整文档（功能、环境、登录、流程、模式、参数、原理、下单链路、HTTP 接口、文件结构、FAQ、注意事项）
- 新增 `.gitignore`，优先挡住 `data/`（含明文 Cookie 与浏览器配置）

### 已知限制

- `createV2` 会真实生成订单，未做自动化成单验证，只验证到 `prepare` 返回 token
- 手填明文身份证与打码值（如 `441************010`）的匹配只覆盖等长 18 位场景
- 代码审查列出的 8 类坏味道（重复的错误码解包、重复的致命类别元组、`(project_id, screen_id, sku_id, count)` 数据泥团等）尚未重构

---

## [0.5.1] - 2026-10-29

### 新增

- `README.md` 初版：快速开始、Cookie 获取、三种模式表、参数表、性能原理、下单链路、错误码、文件结构
- 清理开发期临时脚本与 pip 残留目录

---

## [0.5.0] - 2026-10-29

两轴代码审查（Standards / Spec）后的 8 处修复。

### 修复

- **蹲票模式吃满整个窗口**：`_fire` 原本共用 `max_seconds`，一轮就打 1800 秒回不到轮询。新增独立 `fire_seconds`，默认 定时 `300` / 立刻 `120` / 蹲票 `60`
- **任务结束后又被改回 monitoring**：`_finish` 落盘后 `_run_monitor` 仍继续写状态。`_fire(..., finish_on_fail=False)` + 按 `stop_flag` 与 `task.status` 判断是否继续
- **并发可能下出两张票**：`winner.set()` 拦不住已在途的 `createV2`。新增 `single_order`（默认开）+ `order_lock`，锁内复查 `winner`/`fatal`，抢到即放弃在途请求
- **`errno=0` 但无订单号也判成功**（日志会打印「订单号 None」）：改为当失败重试并输出原始返回
- **`engine.start` 不校验 `screen_id`**：补校验，缺失时提示「请选择场次」
- **`timestamp` 用本机时钟**：新增 `_ts_ms()`，`prepare` / `createV2` / `pay` 三处改用对时校准后的服务器时间
- **手填实名匹配不上打码值**：新增 `_id_match(plain, masked)`（长度一致 + `*` 位放行 + 其余位必须相同），`resolve_buyer` 两处比较改用它
- **`run.bat` 只写死 `python`**：改为 `where python` → `py -3` 回退 → 都没有则打印安装提示

### 变更

- `README.md` 参数表补充「单轮开抢 秒」「单订单锁」两行

---

## [0.4.0] - 2026-10-29

真实账号联调 + 两个 Windows 平台 bug。

### 新增

- 端口被占用时打印已有实例地址并退出，不再静默失败
- 启动时自动打开浏览器（可用 `--no-browser` 关闭）

### 修复

- **`run.bat` 双击报错**：文件用 LF 换行，`cmd.exe` 只认 CRLF，把 `title bilibili 会员购 · 自动抢票` 从空格处撕开，后半截被当成命令执行 → `'会员购' is not recognized`。改为 UTF-8 无 BOM + CRLF（与编码无关，纯粹是换行符）
- **Windows 上双实例抢同一端口**：`allow_reuse_address = True` 让第二个进程也能绑上 8765，表现为「有时打得开有时打不开」。改为 `allow_reuse_address = os.name != "nt"`

### 变更

- 实名自动填充改为「选观演人 ID」：服务端返回的 `personal_id` 本来就是打码的，官方页面也是这个做法，不需要明文身份证

### 验证

- 真实账号 `buyer/list` 返回 4 个观演人
- `prepare` 真实成功拿到 token，证明 auth + `bili_jct` CSRF + payload 结构都被服务端接受

---

## [0.3.0] - 2026-10-29

一键浏览器登录。

### 新增

- `core/ws.py`：手写 RFC6455 WebSocket 客户端（帧掩码、126/127 长度分支、分片重组、自动回 pong、按 id 配对响应），零第三方依赖
- `core/browser_login.py`：通过 Chrome DevTools 协议抓 Cookie
  - 独立 `--user-data-dir`（`data/browser-profile`），不碰用户日常浏览器数据
  - `--remote-debugging-port=0`，从 `DevToolsActivePort` 读实际端口
  - 每秒 `Storage.getCookies`，出现 `SESSDATA` + `bili_jct` 即抓取、校验、存盘、关窗口
  - 校验失败自动还原原登录态，不会把已登好的账号搞掉
  - 10 分钟超时，支持随时取消
- 三条接口：`POST /api/login/browser`、`GET /api/login/browser/status`、`POST /api/login/browser/cancel`
- 前端登录区改造：一键登录按钮 + 进度指示，手动粘贴收进 `<details>` 折叠区

### 变更

- 放弃二维码登录方案：纯标准库无法生成 QR 图，不交付半成品

---

## [0.2.0] - 2026-10-29

接口结构对齐与解析层重写。这一版修掉的三个 bug 都会导致功能完全不可用。

### 修复

- **票档解析读错位置**：原实现读顶层 `sku_list`（真实返回是空数组），改为走 `screen_list[].ticket_list[]`
- **中文实名直接崩**：`http.client` 把 str body 按 latin-1 编码，中文姓名触发 `UnicodeEncodeError: 'latin-1' codec can't encode ...`，但外层把它当「接口繁忙」重试了 220 次。改为统一 `body.encode("utf-8")` + `Content-Type: application/json; charset=utf-8`
- **致命错误不终止**：`create_order` 抛 `BiliError` 后无条件 `sleep + continue`。改为先 `classify_error`，auth / buyer / limit / closed 立即 `fatal.set()` 并记录「下单终止」
- **`prepare` 静默吞异常**：`except Exception` 不留痕迹。改为累加 attempts 并在前 3 次打 warn
- **未登录误判**：`errno=2`（请先登录）未被归类，落入可重试分支。`classify_error` 的 auth 码表补上 `2`

### 变更

- `normalize_project` / `normalize_sku` 按真实字段重写，兼容 `saleStart`(int) 与 `sale_start`(str) 双份时间字段
- 新增 `money(cents)` 金额格式化
- 选中票档后自动把该票档的 `saleStart` 填入「开抢时间」，用户手动改过则不再覆盖
- 场次下拉显示「日期 · N 档 · 售卖状态」，票档显示价格 / 余票 / 限购 / 售卖状态

### 验证

- 真实项目 `1007085`：解析出 5 个场次、5 个票档
- 定时开抢全链路：对时偏移 `-1190 ms`、RTT `62 ms`、预热 `6/6`、开抢时刻偏差 **0 ms**
- API 回归 8 项全通过

---

## [0.1.0] - 2026-10-29

项目骨架与主链路打通。

### 新增

- **零第三方依赖架构**：`pip install` 在本机全部失败（`OSError: [Errno 13] Permission denied`），改为只用 Python 标准库，同时规避版本兼容问题与用户安装成本
- `core/util.py`：时区（UTC+8）、时间解析与格式化、脱敏、`EventBus` 事件总线
- `core/store.py`：JSON 持久化，`os.replace` 原子写
- `core/httpc.py`：`HostClient` keep-alive 连接池、`prewarm()` 连接预热、`TimeSync` 基于 HTTP `Date` 头的整秒边界对时
- `core/bili.py`：`extract_project_id`（支持 `detail.html?id=`、mall 链接、纯数字）、`normalize_project`、`classify_error`、`BiliClient` 全链路封装
- `core/engine.py`：`Task` / `Engine`，三种模式分派，`_sleep_until` 分级精确等待（粗睡 → 细睡 → 纯自旋），`_fire` 多线程并发下单
- `server.py`：`ThreadingHTTPServer` 手写路由 + SSE 实时日志推送，支持 `--port` / `--host` / `--no-browser`
- `web/`：原生 HTML/CSS/JS 单页，深色主题，B 站粉 `#fb7299`，五段式布局（账号 / 场次票档 / 实名观演人 / 抢票模式 / 运行状态）
- `run.bat`：Windows 双击启动
- Cookie 粘贴登录：调 `/x/web-interface/nav` 校验，Cookie 存本地

### 说明

- 放弃 Playwright / requests：抢票瓶颈是延迟，自建连接池 + 对时 + 预热比通用 HTTP 库更可控
- 放弃二维码登录：纯标准库无法生成 QR 图片
