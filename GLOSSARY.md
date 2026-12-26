# Auto-Purchase(会员购抢票)

本地 WebUI 的 bilibili 会员购自动抢票工具:对时、预热、开抢。当前设计方向为同一任务携带多个实名观演人、一次性下多票。

## Language

**观演人库 (Buyer Registry)**:
会员购账号下已实名的观演人集合,通过 `/api/ticket/buyer/list` 读取;接口以 `nomask=1` 返回完整证件号,只在页面展示与本地下单时使用。
_Avoid_: 买家池, 购买人列表, 观演人列表

**观演人身份证 (nomask=1)**:
`buyer/list` 实际固定带 `channel=3&nomask=1`,服务端返回完整 18 位身份证号与 11 位手机号;这些值只在本机内存与下单请求里使用,页面展示 `personal_id_masked`,`data/state.json` 的任务小队只存观演人 ID。
_Avoid_: 打码接口, 脱敏身份证

**任务观演人 (Task Buyers)**:
挂在一次抢购任务上的观演人集合,有序,每个观演人对应一张票。
_Avoid_: 多买家, 购买人, 参战名单

**单订单多观演人 (Single-Order Multi-Buyer)**:
一次 createV2 下单携带 N 个任务观演人(count=N),整单原子,不存在部分成功。
_Avoid_: 批量下单, 多单并发, 一把梭

**拿齐语义 (All-or-Nothing)**:
任务成功 = 全部任务观演人同单出票;失败则整单重试,不保留部分结果。
_Avoid_: 部分成功, 能中几张算几张

**胜者 (Winner)**:
任务内第一份成功提交的订单;胜者出现即停止该任务其余 worker(现有 winner Event 语义)。
_Avoid_: 中签, 中标, 头马

**任务 (Task)**:
一次抢购的执行单元,由用户选定票档、任务观演人与模式后启动;同一时刻最多一个任务在运行。
_Avoid_: 订单, job, 任务单

**开抢轮次 (Round)**:
一段连续尝试下单的时间窗口;蹲票模式在两轮之间回到库存轮询,单轮未中不结束任务。
_Avoid_: 重试, 波次

## 时间与 API

**target_server_ms**:
前端提交给引擎的开抢目标,服务器 epoch 毫秒。手动输入 = 本机时间 + `offsetMs`;票档自动填入的 `saleStart` 原样提交。旧 `target_ms` 仍按服务器 epoch 兼容,两者并存时以 `target_server_ms` 为准。
_Avoid_: 本机时间戳, 本地 deadline

**fire_seconds / max_seconds**:
`fire_seconds` 是开始下单后的最大尝试窗口(所有模式,默认 300/120/60 秒);`max_seconds` 只用于蹲票模式的总时长(默认 1800 秒)。定时与立刻模式不使用 `max_seconds`。
_Avoid_: 总超时, 抢票时长

**API token (ap_session)**:
`data/api-token` 里的本地秘密;首次打开页面时服务端把它下发为 `ap_session` Cookie(HttpOnly、SameSite=Strict)。除 `GET /api/health` 外,所有 `/api/*` 都要求该 Cookie。
_Avoid_: 密码, 登录 token

## 可测试性

**接缝 (Seam)**:
不改调用方就能替换实现的一处边界。本项目只有三处:引擎之外的客户端、客户端之外的传输层(指向假服务端)、引擎之内的时钟与任务 ID。
_Avoid_: 依赖注入容器, mock 点, 桩位置

**假客户端 (Fake Client)**:
引擎测试里替代 BiliClient 的替身,只实现引擎实际点到的那部分调用面,按脚本返回类型化结果并记录调用;不联网、不碰协议线格式。
_Avoid_: mock 对象, stub 客户端, 模拟器

**类型化下单结果 (Typed Order Result)**:
submit_order 的返回值,只有两种:OrderSuccess(带订单号与支付链接)与 OrderFailure(带失败类别)。引擎只认这两个类型,不认识协议字段与错误码。
_Avoid_: 返回码, 结果字典, response

**失败类别 (Failure Category)**:
一次失败下单对引擎的意义:风控 / 售罄 / 需人工 / 权限 / 观演人 / 限购 / 已结束 / 可重试。类别在客户端内由错误码与文案判定,引擎只按类别决定继续还是停。
_Avoid_: 错误码, 错误类型, 异常种类

## 分发

**便携实例 (Portable Copy)**:
一次 zip 解压产生的一套程序文件,位置任意(例如 `D:\tools\auto-purchase-1.0.1\`);升级 = 解压新版覆盖同名文件,卸载 = 删除目录。没有安装程序、注册表项或卸载入口。
_Avoid_: 安装实例, 部署, 绿色版

**数据目录 (Data Root)**:
便携实例根下的 `data`,持有 Cookie、观演人小队与 Chrome 登录 profile;首次运行自动创建,删除实例目录时一并删除。
_Avoid_: 配置目录, 缓存目录, 用户目录

**随附运行时 (Bundled Runtime)**:
便携实例内 `runtime\` 下的 Python 3.14 embeddable 解释器,`python314._pth` 把 `..`(实例根)加入 `sys.path`,因此 `run.bat`、`server.py` 与 `core\` 都在实例根平级。
_Avoid_: 内置 Python, 便携 Python, 独立环境

## v1.0.3 发布与验证

**性能基线 (Performance Baseline)**:
对启动耗时、关键路径延迟、资源使用和受控停止行为建立的可重复测量基线；用于比较版本变化，不代表真实平台接口性能。
_Avoid_: 线上性能承诺, 抢票成功率

**网络恢复 (Network Recovery)**:
传输层在连接中断、超时或可重试响应后，按既定退避与连接复用策略恢复请求的行为；不等同于绕过平台限制。
_Avoid_: 无限重试, 风控绕过

**发行包验收 (Package Acceptance)**:
对便携 ZIP 执行布局、启动 health、静态页面、未授权安全失败、停止入口和进程退出检查的本地门禁。
_Avoid_: 真实购票验收, 平台线上验收

**v1.0.3 发行包**:
`dist/auto-purchase-1.0.3.zip`，基于 `V1.0.3` 标签构建，随附 Python 3.14.2 embeddable 运行时；校验值见 `dist/auto-purchase-1.0.3.zip.sha256`。
_Avoid_: 安装程序, 含用户 data 的备份
