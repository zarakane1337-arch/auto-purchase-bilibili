# Auto-Purchase(会员购抢票)

本地 WebUI 的 bilibili 会员购自动抢票工具:对时、预热、开抢。当前设计方向为同一任务携带多个实名观演人、一次性下多票。

## Language

**观演人库 (Buyer Registry)**:
会员购账号下已实名的观演人集合,通过 `/api/ticket/buyer/list` 读取,身份证由接口打码返回。
_Avoid_: 买家池, 购买人列表, 观演人列表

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

## 部署

**安装实例 (Installation)**:
一台机器上由安装程序放置的一套程序文件,位于 `{localappdata}\Programs\auto-purchase`;升级时原地覆盖,不产生第二份。
_Avoid_: 部署, 副本, 绿色版

**数据目录 (Data Root)**:
安装实例内的 `app\data`,持有 Cookie、观演人小队与 Chrome 登录 profile;卸载时整目录删除。
_Avoid_: 配置目录, 缓存目录, 用户目录

**随附运行时 (Bundled Runtime)**:
安装包内置的 Python 3.14 embeddable 解释器,位于 `runtime\`,由 `python314._pth` 把 `..\app` 加入 `sys.path`。
_Avoid_: 内置 Python, 便携 Python, 独立环境
